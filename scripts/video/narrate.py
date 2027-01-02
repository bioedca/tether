#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Make the narration, the captions, the chapters and the transcript of a demo video (#1580).

Three commands. ``docs/maintainers/demo-videos.md`` gives the procedure and the rules.

- ``speak VIDEO --sounds DIR`` sends each step of the merged script to ElevenLabs and saves its
  sound. A step whose text, voice and pronunciation did not change is not sent again.
- ``sample --page PAGE --text TEXT --voice ID --sounds DIR`` sends one passage of a merged page.
- ``captions VIDEO --sounds DIR`` writes the three text files from the sounds and from the
  ``starts.json`` of the render. It sends nothing. Without ``--sounds`` it estimates the times:
  this is the offline mode.

Only ``speak`` and ``sample`` read the key, from the environment variable ``ELEVENLABS_API_KEY``.
No message and no file of this tool holds it. Standard library only, so that any Python from 3.11
runs it on the recording machine.
"""

from __future__ import annotations

import argparse
import base64
import difflib
import hashlib
import json
import os
import re
import subprocess
import sys
import textwrap
import tomllib
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REPOSITORY = "https://github.com/bioedca/tether.git"
SERVICE = "https://api.elevenlabs.io"
SOURCES = "docs/videos/sources"
DICTIONARY = f"{SOURCES}/pronunciation.toml"
SETTINGS = "scripts/video/narration.toml"
KEY = "ELEVENLABS_API_KEY"

TITLE_CARD_S = 2.0  # the first step starts when the title card ends (#1579)
PAUSE_S = 0.5  # a step is this much longer than its sound, or has its own `seconds` (#1581)
SECONDS = 4.0  # the default of `seconds`
CHARACTERS_PER_S = 14.0  # 140 words in a minute, the estimate of #1583
LINE = 42  # the characters in one caption line; a caption has two lines at most


class NarrationError(Exception):
    """A reason to stop, in words for the person who runs the tool."""


@dataclass(frozen=True)
class Step:
    """One step of a video: what the step list gives, and its spoken text."""

    id: str
    title: str
    seconds: float
    paragraphs: tuple[str, ...]

    @property
    def text(self) -> str:
        """The spoken text in one line, as the service gets it and as the captions show it."""
        return " ".join(self.paragraphs)


# --- The sources -------------------------------------------------------------------------------


def read_script(script: str) -> tuple[str, list[tuple[str, tuple[str, ...]]]]:
    """Return the title of a script, and the title and the paragraphs of each part."""
    head, *parts = re.split(r"^## ", script.replace("\r\n", "\n"), flags=re.MULTILINE)
    title = re.search(r"^# (.+)$", head, flags=re.MULTILINE)
    if not title or not parts:
        raise NarrationError("The script needs one '# ' title and one '## ' heading for each step.")
    steps = []
    for part in parts:
        name, _, body = part.partition("\n")
        paragraphs = tuple(" ".join(p.split()) for p in re.split(r"\n\s*\n", body) if p.strip())
        if not paragraphs:
            raise NarrationError(f"The step {name.strip()!r} has no text.")
        for paragraph in paragraphs:
            if mark := re.search(r"[*_`<>\[\]|#]|^(?:[-+]|\d+\.) ", paragraph):
                raise NarrationError(
                    f"The step {name.strip()!r} has the mark {mark[0]!r}. The voice reads each "
                    "character, so write plain sentences."
                )
        steps.append((name.strip(), paragraphs))
    return title[1].strip(), steps


def load_video(video: str) -> tuple[str, list[Step]]:
    """Read the script and the step list of a video, and join them."""
    folder = ROOT / SOURCES / video
    title, parts = read_script((folder / "script.md").read_text(encoding="utf-8"))
    listed = tomllib.loads((folder / "steps.toml").read_text(encoding="utf-8"))["step"]
    if [step["title"] for step in listed] != [name for name, _ in parts]:
        raise NarrationError(
            "The '## ' headings of script.md are not the titles of steps.toml, in the same order."
        )
    ids = [step["id"] for step in listed]
    if len(set(ids)) != len(ids) or not all(re.fullmatch(r"[a-z0-9-]+", i) for i in ids):
        raise NarrationError("Each step id is unique, with a-z, 0-9 and hyphens only.")
    return title, [
        Step(step["id"], name, step.get("seconds", SECONDS), paragraphs)
        for step, (name, paragraphs) in zip(listed, parts, strict=True)
    ]


def merged(path: str) -> str | None:
    """Return a file of the default branch on GitHub, or None when it is not there."""

    def git(*command: str) -> subprocess.CompletedProcess[bytes]:
        return subprocess.run(["git", "-C", str(ROOT), *command], capture_output=True)

    fetch = git("fetch", "--quiet", "--no-tags", REPOSITORY, "main")
    if fetch.returncode:
        raise NarrationError(f"git cannot read the default branch: {fetch.stderr.decode()}")
    commit = git("rev-parse", "FETCH_HEAD").stdout.decode().strip()
    if git("cat-file", "-e", f"{commit}:{path}").returncode:
        return None
    return git("show", f"{commit}:{path}").stdout.decode("utf-8").replace("\r\n", "\n")


def require_merged(path: str) -> None:
    """Stop when a file of this copy is different from the default branch."""
    if (ROOT / path).read_text(encoding="utf-8") != merged(path):
        raise NarrationError(
            f"{path} is different from the default branch. Only merged text goes to the voice "
            "service. Merge the change first, or update this copy. Nothing was sent."
        )


# --- The voice service -------------------------------------------------------------------------


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuse a redirect, because urllib would send the key to the new address too."""

    def redirect_request(self, *args: object, **kwargs: object) -> None:
        return None


def post(path: str, body: dict) -> dict:
    """Send one request to the service and return its answer."""
    key = os.environ.get(KEY, "")
    if not re.fullmatch(r"[A-Za-z0-9_-]+", key):
        raise NarrationError(f"The environment variable {KEY} is empty or is not a key.")
    request = urllib.request.Request(
        SERVICE + path,
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "xi-api-key": key},
    )
    try:
        with urllib.request.build_opener(_NoRedirect).open(request, timeout=300) as answer:
            return json.load(answer)
    except urllib.error.HTTPError as error:
        reason = error.read(2000).decode("utf-8", "replace").replace(key, "[key]")
        raise NarrationError(f"The service answered {error.code}: {reason}") from None
    except OSError as error:
        raise NarrationError(f"The service did not answer: {error}") from None


def digest(value: object) -> str:
    """Return a short name for a value, to see if it changed."""
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()[:16]


def read_record(folder: Path, name: str) -> dict:
    """Return a JSON record of an earlier run, or nothing when no run finished it."""
    try:
        return json.loads((folder / f"{name}.json").read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def dictionary_locator(terms: dict[str, str], sounds: Path) -> dict[str, str]:
    """Upload the pronunciation dictionary, or find the upload of the same terms again."""
    name = f"dictionary-{digest(terms)}"
    locator = read_record(sounds, name)
    if not locator:
        rules = [{"type": "alias", "string_to_replace": t, "alias": a} for t, a in terms.items()]
        body = {"name": f"tether-{digest(terms)}", "rules": rules}
        made = post("/v1/pronunciation-dictionaries/add-from-rules", body)
        locator = {"pronunciation_dictionary_id": made["id"], "version_id": made["version_id"]}
        (sounds / f"{name}.json").write_text(json.dumps(locator), encoding="utf-8")
    return locator


def make_sounds(texts: dict[str, str], voice: str, folder: Path, sounds: Path, dry: bool) -> None:
    """Make ``folder/<name>.mp3`` and its times for each text that has no current sound."""
    if sounds.resolve().is_relative_to(ROOT):
        raise NarrationError("The folder for the sounds must be outside the repository.")
    settings = tomllib.loads((ROOT / SETTINGS).read_text(encoding="utf-8"))
    terms = tomllib.loads((ROOT / DICTIONARY).read_text(encoding="utf-8"))["terms"]
    voice = voice or settings["voice"]
    if not dry and not re.fullmatch(r"[A-Za-z0-9]+", voice):
        raise NarrationError(f"{SETTINGS} names no voice. Give its id with --voice.")
    todo = {}
    for name, text in texts.items():
        body = {
            "text": text,
            "model_id": settings["model"],
            "voice_settings": settings["voice_settings"],
        }
        spoken = {
            t: a for t, a in terms.items() if re.search(rf"(?<!\w){re.escape(t)}(?!\w)", text)
        }
        made = read_record(folder, name)
        # Only a dry run can have no voice. It then counts with the voice that made the sound.
        speaker = voice or made.get("voice", "")
        made_from = digest([body, speaker, settings["output_format"], spoken])
        if made.get("made_from") != made_from or not (folder / f"{name}.mp3").exists():
            todo[name] = (body, made_from)
    count = sum(len(body["text"]) for body, _ in todo.values())
    print(f"{len(todo)} of {len(texts)} texts to send, {count} characters of speech.")
    if count > settings["max_characters"]:
        raise NarrationError(f"That is over max_characters of {SETTINGS}. Nothing was sent.")
    if dry or not todo:
        return
    folder.mkdir(parents=True, exist_ok=True)
    locator = dictionary_locator(terms, sounds)
    for name, (body, made_from) in todo.items():
        answer = post(
            f"/v1/text-to-speech/{voice}/with-timestamps?output_format={settings['output_format']}",
            body | {"pronunciation_dictionary_locators": [locator]},
        )
        times = answer.get("alignment") or answer.get("normalized_alignment")
        if not times or not times["characters"]:
            raise NarrationError(f"The service gave no times for {name!r}.")
        (folder / f"{name}.mp3").write_bytes(base64.b64decode(answer["audio_base64"]))
        record = {"made_from": made_from, "voice": voice, "text": body["text"], "times": times}
        (folder / f"{name}.json").write_text(json.dumps(record), encoding="utf-8")
        print(f"{name}: {times['character_end_times_seconds'][-1]:.2f} s")


def speak(video: str, voice: str, sounds: Path, dry: bool) -> None:
    """Make the sound of each step of a merged script, and the list of their lengths."""
    for path in (f"{SOURCES}/{video}/script.md", DICTIONARY):
        require_merged(path)
    _, steps = load_video(video)
    folder = sounds / video
    make_sounds({step.id: step.text for step in steps}, voice, folder, sounds, dry)
    if not dry:
        lengths = [
            {"id": s.id, "file": f"{s.id}.mp3", "seconds": step_sound(s, folder)[1]} for s in steps
        ]
        (folder / "sounds.json").write_text(json.dumps({"steps": lengths}, indent=1) + "\n")


def sample(page: str, text: str, voice: str, sounds: Path, dry: bool) -> None:
    """Make the sound of one passage of a merged page."""
    source = re.sub(r"[*`]", "", re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", merged(page) or ""))
    text = " ".join(text.split())
    if not text or text not in " ".join(source.split()):
        raise NarrationError(f"{page} of the default branch does not have this text.")
    if merged(DICTIONARY) is None:
        # #1580 permits this one time: its test request sends the terms before their first merge.
        print("The pronunciation dictionary is not merged yet: this is the test request of #1580.")
    else:
        require_merged(DICTIONARY)
    make_sounds({f"sample-{voice}": text}, voice, sounds / "samples", sounds, dry)


# --- The three text files ----------------------------------------------------------------------


def step_sound(step: Step, folder: Path | None) -> tuple[dict, float]:
    """Return the times of the characters of a step, and its length in seconds."""
    if folder is None:
        ends = [(i + 1) / CHARACTERS_PER_S for i in range(len(step.text))]
        return {"characters": list(step.text), "character_end_times_seconds": ends}, ends[-1]
    made = read_record(folder, step.id)
    if made.get("text") != step.text:
        raise NarrationError(f"The step {step.id!r} has no sound of its current text. Run speak.")
    return made["times"], made["times"]["character_end_times_seconds"][-1]


def split_captions(text: str) -> list[list[str]]:
    """Divide a text into captions of one or two lines. A caption never holds two sentences."""
    captions = []
    for sentence in re.split(r"(?<=[.!?])\s+", text):

        def wrap(width: int, sentence: str = sentence) -> list[str]:
            return textwrap.wrap(sentence, width, break_long_words=False, break_on_hyphens=False)

        # The smallest width with the same number of lines leaves no short last line.
        lines = wrap(LINE)
        lines = next(wrap(w) for w in range(1, LINE + 1) if len(wrap(w)) <= len(lines))
        captions += [lines[i : i + 2] for i in range(0, len(lines), 2)]
    return captions


def caption_times(captions: list[list[str]], text: str, times: dict, length: float) -> list[float]:
    """Return the time at which each caption starts, and then the end of the step.

    The service can give the times of other characters than the text has, because the dictionary
    replaces a term. So a caption starts at the end of the nearest character before it that both
    texts have.
    """
    ends = times["character_end_times_seconds"]
    same = difflib.SequenceMatcher(None, text, times["characters"], autojunk=False)
    known = {m.a + k: ends[m.b + k] for m in same.get_matching_blocks() for k in range(m.size)}
    starts, position = [0.0], 0
    for lines in captions[:-1]:
        position += len(" ".join(lines)) + 1
        starts.append(known[max((i for i in known if i < position), default=0)] if known else 0.0)
    starts.append(length)
    if any(b <= a for a, b in zip(starts, starts[1:], strict=False)):
        raise NarrationError(f"The service gave times that do not follow the text: {text[:60]!r}")
    return starts


def webvtt(cues: list[tuple[float, float, str]], note: str = "") -> str:
    """Return a WebVTT file."""

    def clock(seconds: float) -> str:
        whole, thousandths = divmod(round(seconds * 1000), 1000)
        return f"{whole // 3600:02}:{whole // 60 % 60:02}:{whole % 60:02}.{thousandths:03}"

    blocks = ["WEBVTT", *([f"NOTE {note}"] if note else [])]
    for start, end, text in cues:
        text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        blocks.append(f"{clock(start)} --> {clock(end)}\n{text}")
    return "\n\n".join(blocks) + "\n"


def write_texts(video: str, sounds: Path | None, out: Path) -> None:
    """Write ``captions.vtt``, ``chapters.vtt`` and ``transcript.md`` of a video."""
    title, steps = load_video(video)
    folder, given = sounds and sounds / video, {}
    if folder:
        starts = json.loads((folder / "starts.json").read_text(encoding="utf-8"))["steps"]
        given = {step["id"]: step for step in starts}
        if list(given) != [step.id for step in steps]:
            raise NarrationError("starts.json does not have the steps of the step list.")
    captions, chapters, clock = [], [], TITLE_CARD_S
    for step in steps:
        times, length = step_sound(step, folder)
        start = given[step.id]["start"] if given else clock
        end = given[step.id]["end"] if given else start + max(step.seconds, length + PAUSE_S)
        if start < clock - 0.001 or end < start + length:
            raise NarrationError(f"The step {step.id!r} is shorter than its sound, or too early.")
        parts = split_captions(step.text)
        at = caption_times(parts, step.text, times, length)
        captions += [
            (start + a, start + b, "\n".join(lines))
            for a, b, lines in zip(at, at[1:], parts, strict=False)
        ]
        chapters.append((start, end, step.title))
        clock = end
    note = "" if folder else "The times are estimates. Do not publish this file."
    out.mkdir(parents=True, exist_ok=True)
    (out / "captions.vtt").write_text(webvtt(captions, note), encoding="utf-8", newline="\n")
    (out / "chapters.vtt").write_text(webvtt(chapters, note), encoding="utf-8", newline="\n")
    body = [f"## {step.title}\n\n" + "\n\n".join(step.paragraphs) for step in steps]
    transcript = "\n\n".join([f"# {title}", *body]) + "\n"
    (out / "transcript.md").write_text(transcript, encoding="utf-8", newline="\n")


def main(argv: list[str] | None = None) -> int:
    """Run one command. Return 1 after a message when something is wrong."""
    parser = argparse.ArgumentParser(description=__doc__.partition("\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("speak", "sample", "captions"):
        command = commands.add_parser(name)
        if name != "sample":
            command.add_argument("video", help="the short name of the video")
        command.add_argument("--sounds", type=Path, required=name != "captions")
        if name == "captions":
            command.add_argument("--out", type=Path, help="default: docs/videos/<video>")
            continue
        command.add_argument("--voice", default="", required=name == "sample")
        command.add_argument("--dry-run", action="store_true", help="count, and send nothing")
        if name == "sample":
            command.add_argument("--page", required=True, help="a merged file, such as README.md")
            command.add_argument("--text", required=True, help="a passage of that page")
    args = parser.parse_args(argv)
    try:
        if args.command == "speak":
            speak(args.video, args.voice, args.sounds, args.dry_run)
        elif args.command == "sample":
            sample(args.page, args.text, args.voice, args.sounds, args.dry_run)
        else:
            out = args.out or ROOT / "docs/videos" / args.video
            write_texts(args.video, args.sounds, out)
    except (NarrationError, OSError, tomllib.TOMLDecodeError) as error:
        print(f"narrate: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
