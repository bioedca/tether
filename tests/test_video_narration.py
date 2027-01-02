# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The narration tool of the demo videos makes its files, and sends only merged text (#1580).

No test contacts the voice service and no test has a key: ``post`` is replaced, or a local server
answers. The default branch is a small repository in the temporary folder.
"""

from __future__ import annotations

import base64
import importlib.util
import json
import re
import shutil
import subprocess
import sys
import threading
import tomllib
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location(
    "narrate", _REPO / "scripts" / "video" / "narrate.py"
)
assert _spec is not None and _spec.loader is not None
narrate = importlib.util.module_from_spec(_spec)
sys.modules["narrate"] = narrate
_spec.loader.exec_module(narrate)

SAMPLE = _REPO / narrate.SOURCES / "sample" / "script.md"
TITLES = [name for name, _ in narrate.read_script(SAMPLE.read_text(encoding="utf-8"))[1]]
IDS = ["open-project", "next-molecule", "accept-molecule"]
CUE = re.compile(r"(\d\d):([0-5]\d):([0-5]\d)\.(\d{3}) --> (\d\d):([0-5]\d):([0-5]\d)\.(\d{3})")


def git(folder: Path, *command: str) -> None:
    """Run git in a folder, with no setting of the machine."""
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    safe = ["-c", "commit.gpgsign=false", "-c", "core.autocrlf=false"]
    subprocess.run(["git", "-C", str(folder), *identity, *safe, *command], check=True)


@pytest.fixture
def copy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Make a small copy of the repository whose default branch has the sample video."""
    root = tmp_path / "copy"
    video = root / narrate.SOURCES / "sample"
    video.mkdir(parents=True)
    (root / "scripts" / "video").mkdir(parents=True)
    shutil.copy(SAMPLE, video)
    shutil.copy(SAMPLE.with_name("steps.toml"), video)
    for path in (narrate.DICTIONARY, narrate.SETTINGS):
        shutil.copy(_REPO / path, root / path)
    (root / "page.md").write_text("Tether shows [`smFRET`](x.md)\n**traces**.\n", encoding="utf-8")
    git(tmp_path, "init", "-q", "-b", "main", str(root))
    git(root, "add", ".")
    git(root, "commit", "-q", "-m", "sample")
    git(tmp_path, "clone", "-q", "--bare", str(root), str(tmp_path / "github"))
    monkeypatch.setattr(narrate, "ROOT", root)
    monkeypatch.setattr(narrate, "REPOSITORY", str(tmp_path / "github"))
    monkeypatch.delenv(narrate.KEY, raising=False)
    return root


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, dict]]:
    """Answer as the service does, at 0.1 s for each character, and keep each request."""
    requests: list[tuple[str, dict]] = []

    def post(path: str, body: dict) -> dict:
        requests.append((path, body))
        if "pronunciation" in path:
            return {"id": "dictionary", "version_id": "version"}
        # The service can give the times of the spoken words, not of the written term.
        characters = list(body["text"].replace("smFRET", "S M fret"))
        ends = [round((i + 1) / 10, 3) for i in range(len(characters))]
        times = {"characters": characters, "character_end_times_seconds": ends}
        return {"audio_base64": base64.b64encode(b"sound").decode(), "alignment": times}

    monkeypatch.setattr(narrate, "post", post)
    return requests


def read_cues(path: Path) -> list[tuple[float, float, str]]:
    """Read a WebVTT file strictly, and return its cues."""
    data = path.read_bytes().decode("utf-8")
    assert data.startswith("WEBVTT\n\n") and data.endswith("\n") and "\r" not in data
    cues = []
    for block in data.removesuffix("\n").split("\n\n")[1:]:
        if block.startswith("NOTE "):
            continue
        timing, *lines = block.split("\n")
        found = CUE.fullmatch(timing)
        assert found and lines and all(lines), block
        assert "-->" not in "".join(lines) and "<" not in "".join(lines)
        h, m, s, ms, *end = map(int, found.groups())
        start_s = h * 3600 + m * 60 + s + ms / 1000
        end_s = end[0] * 3600 + end[1] * 60 + end[2] + end[3] / 1000
        assert start_s < end_s, block
        assert not cues or cues[-1][1] <= start_s, "two cues overlap"
        cues.append((start_s, end_s, "\n".join(lines)))
    assert cues
    return cues


def test_the_offline_mode_makes_the_three_files(
    copy: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The captions hold the full text, and the chapters and the transcript hold each step."""
    monkeypatch.setattr(narrate, "post", lambda *_: pytest.fail("the offline mode sent a request"))
    monkeypatch.setattr(narrate, "REPOSITORY", str(tmp_path / "no such repository"))
    assert narrate.main(["captions", "sample"]) == 0
    out = copy / "docs" / "videos" / "sample"
    title, parts = narrate.read_script(SAMPLE.read_text(encoding="utf-8"))
    captions = read_cues(out / "captions.vtt")
    spoken = " ".join(" ".join(paragraphs) for _, paragraphs in parts)
    assert " ".join(text.replace("\n", " ") for *_, text in captions) == spoken
    for *_, text in captions:
        lines = text.split("\n")
        assert len(lines) <= 2 and max(map(len, lines)) <= narrate.LINE
    chapters = read_cues(out / "chapters.vtt")
    assert [text for *_, text in chapters] == TITLES
    assert chapters[0][0] == narrate.TITLE_CARD_S
    transcript = (out / "transcript.md").read_text(encoding="utf-8")
    assert transcript.startswith(f"# {title}\n\n## {TITLES[0]}\n\n")
    assert all(paragraph in transcript for _, paragraphs in parts for paragraph in paragraphs)
    assert "Nobody speaks" not in transcript
    assert "estimates" in (out / "captions.vtt").read_text(encoding="utf-8")


def test_the_captions_take_their_times_from_the_sound(
    copy: Path, tmp_path: Path, sent: list[tuple[str, dict]]
) -> None:
    """A caption starts at its first word, also after a term that the dictionary replaces."""
    sounds = tmp_path / "sounds"
    assert narrate.main(["speak", "sample", "--sounds", str(sounds), "--voice", "abc"]) == 0
    lengths = json.loads((sounds / "sample" / "sounds.json").read_text(encoding="utf-8"))["steps"]
    assert [step["id"] for step in lengths] == IDS
    assert all((sounds / "sample" / step["file"]).read_bytes() == b"sound" for step in lengths)
    starts, clock = [], 2.0
    for step in lengths:
        starts.append({"id": step["id"], "start": clock, "end": clock + step["seconds"] + 1})
        clock = starts[-1]["end"]
    (sounds / "sample" / "starts.json").write_text(json.dumps({"steps": starts}))
    assert narrate.main(["captions", "sample", "--sounds", str(sounds)]) == 0
    out = copy / "docs" / "videos" / "sample"
    captions = read_cues(out / "captions.vtt")
    for step, (_, body) in zip(starts, sent[1:], strict=True):
        heard = body["text"].replace("smFRET", "S M fret")
        cues = [cue for cue in captions if step["start"] <= cue[0] < step["end"]]
        position = 0
        for start, _, text in cues:
            words = text.replace("\n", " ").replace("smFRET", "S M fret")
            position = heard.index(words, position)
            assert start == pytest.approx(step["start"] + position / 10, abs=0.002), text
    assert [cue[0] for cue in read_cues(out / "chapters.vtt")] == [s["start"] for s in starts]
    assert "NOTE" not in (out / "captions.vtt").read_text(encoding="utf-8")


def test_each_request_has_the_dictionary_and_an_old_sound_is_not_sent_again(
    copy: Path,
    tmp_path: Path,
    sent: list[tuple[str, dict]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """One upload serves each step. A changed term that no step has sends no speech again.

    The sample has "smFRET", and the service does not replace "FRET" inside that word.
    """
    command = ["speak", "sample", "--sounds", str(tmp_path / "sounds"), "--voice", "abc"]
    assert narrate.main([*command[:-2], "--dry-run"]) == 0, "the count needs no voice"
    assert "3 of 3 texts to send" in capsys.readouterr().out
    assert narrate.main(command[:-2]) == 1
    assert sent == []
    assert narrate.main(command) == 0
    capsys.readouterr()
    assert narrate.main([*command[:-2], "--dry-run"]) == 0
    assert "0 of 3 texts to send" in capsys.readouterr().out, "the count knows the voice used"
    upload, *speech = sent
    terms = {rule["string_to_replace"] for rule in upload[1]["rules"]}
    assert {"smFRET", "FRET", "TIRF", "riboswitch", "tMAVEN", "Deep-LASI", "Tether"} <= terms
    locator = {"pronunciation_dictionary_id": "dictionary", "version_id": "version"}
    assert [body["pronunciation_dictionary_locators"] for _, body in speech] == [[locator]] * 3
    assert all("/abc/with-timestamps" in path for path, _ in speech)
    assert all(body["model_id"] == "eleven_multilingual_v2" for _, body in speech)
    dictionary = copy / narrate.DICTIONARY
    terms_text = dictionary.read_text(encoding="utf-8")
    assert '\nFRET = "fret"\n' in terms_text
    dictionary.write_text(
        terms_text.replace('\nFRET = "fret"\n', '\nFRET = "frett"\ndwell = "dwell"\n'),
        encoding="utf-8",
    )
    git(copy, "commit", "-aqm", "term")
    git(copy, "push", "-q", narrate.REPOSITORY, "main")
    assert narrate.main(command) == 0
    assert len(sent) == 4
    # A lost sound, and a record that an interrupted run did not finish, are made again.
    sound = tmp_path / "sounds" / "sample" / f"{IDS[1]}.mp3"
    sound.unlink()
    sound.with_name(f"{IDS[2]}.json").write_text('{"made_from": ', encoding="utf-8")
    assert narrate.main(command) == 0
    assert sound.exists()
    assert [body["text"] for _, body in sent[-2:]] == [body["text"] for _, body in speech[1:]]


@pytest.mark.parametrize(
    "text",
    [
        "Use the arrow key to pick a molecule first and press the space bar to accept a trace.",
        "W" * 50,
        " ".join("a" * (1 + i * 7 % 13) for i in range(80)) + ". Short one. " + "b" * 42,
    ],
)
def test_each_text_divides_into_captions(text: str) -> None:
    """Two full lines, a word longer than a line and a long text lose no word."""
    captions = narrate.split_captions(text)
    assert " ".join(" ".join(lines) for lines in captions) == text
    for line in (line for lines in captions for line in lines):
        assert len(line) <= narrate.LINE or " " not in line
    assert all(1 <= len(lines) <= 2 for lines in captions)


@pytest.mark.parametrize("changed", ["script", "dictionary"])
def test_a_text_that_is_not_merged_is_refused(
    copy: Path,
    tmp_path: Path,
    sent: list[tuple[str, dict]],
    changed: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A commit that is not on the default branch does not count as merged."""
    path = narrate.DICTIONARY if changed == "dictionary" else f"{narrate.SOURCES}/sample/script.md"
    with (copy / path).open("a", encoding="utf-8") as file:
        file.write('new = "new"\n' if changed == "dictionary" else "One more sentence.\n")
    git(copy, "commit", "-aqm", "not merged")
    assert narrate.main(["speak", "sample", "--sounds", str(tmp_path), "--voice", "abc"]) == 1
    assert f"{path} is different from the default branch" in capsys.readouterr().err
    assert sent == []


def test_a_sample_is_a_passage_of_a_merged_page(
    copy: Path, tmp_path: Path, sent: list[tuple[str, dict]]
) -> None:
    """The voice reads a merged passage without its Markdown marks, and nothing else."""
    command = ["sample", "--page", "page.md", "--voice", "abc", "--sounds", str(tmp_path / "s")]
    assert narrate.main([*command, "--text", "Tether shows a secret."]) == 1
    assert sent == []
    assert narrate.main([*command, "--text", "Tether shows smFRET traces."]) == 0
    assert sent[-1][1]["text"] == "Tether shows smFRET traces."
    assert (tmp_path / "s" / "samples" / "sample-abc.mp3").exists()


def test_the_first_sample_can_send_a_dictionary_that_is_not_merged(
    copy: Path, tmp_path: Path, sent: list[tuple[str, dict]]
) -> None:
    """#1580 permits it for its test request. A script still needs the merged dictionary."""
    git(copy, "rm", "-q", "--cached", narrate.DICTIONARY)
    git(copy, "commit", "-qm", "before the dictionary")
    git(copy, "push", "-q", narrate.REPOSITORY, "main")
    voice = ["--voice", "abc", "--sounds", str(tmp_path / "s")]
    assert narrate.main(["speak", "sample", *voice]) == 1
    assert sent == []
    text = "Tether shows smFRET traces."
    assert narrate.main(["sample", "--page", "page.md", "--text", text, *voice]) == 0
    assert len(sent) == 2


@pytest.mark.parametrize(
    ("script", "message"),
    [
        ("# T\n\n## A\n\nPress **Open**.\n", "the mark '*'"),
        ("# T\n\n## A\n\n## B\n\nText.\n", "has no text"),
        ("# T\n\nText.\n", "one '## ' heading"),
        ("# T\n\n## Other title\n\nText.\n", "not the titles of steps.toml"),
    ],
)
def test_a_wrong_script_is_refused(
    copy: Path, script: str, message: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """The message names what is wrong in the script."""
    (copy / narrate.SOURCES / "sample" / "script.md").write_text(script, encoding="utf-8")
    assert narrate.main(["captions", "sample"]) == 1
    assert message in capsys.readouterr().err


def test_sounds_never_go_into_the_repository(copy: Path, sent: list[tuple[str, dict]]) -> None:
    """A folder inside the copy is refused before a request."""
    assert narrate.main(["speak", "sample", "--sounds", str(copy / "s"), "--voice", "abc"]) == 1
    assert sent == []


@pytest.mark.parametrize("status", [401, 302])
def test_the_key_is_in_no_message_and_goes_to_no_other_address(
    status: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The service repeats the key in an error, or sends the tool to a different address."""
    paths: list[str] = []

    class Service(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            self.rfile.read(int(self.headers["Content-Length"]))
            self.answer()

        def do_GET(self) -> None:
            self.answer()

        def answer(self) -> None:
            paths.append(self.path)
            self.send_response(status)
            self.send_header("Location", "/other")
            self.end_headers()
            self.wfile.write(b"bad key " + self.headers.get("xi-api-key", "").encode())

        def log_message(self, *_: object) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 0), Service)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setattr(narrate, "SERVICE", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setenv(narrate.KEY, "made-up-key")
    try:
        with pytest.raises(narrate.NarrationError) as error:
            narrate.post("/first", {})
    finally:
        server.shutdown()
        server.server_close()
    assert paths == ["/first"]
    assert str(status) in str(error.value) and "made-up-key" not in str(error.value)
    monkeypatch.setenv(narrate.KEY, "made-up-key\n")
    with pytest.raises(narrate.NarrationError) as error:
        narrate.post("/first", {})
    assert "made-up-key" not in str(error.value) and paths == ["/first"]


def test_the_settings_and_the_dictionary_can_be_read() -> None:
    """The model is not a beta model, and each term has words."""
    settings = tomllib.loads((_REPO / narrate.SETTINGS).read_text(encoding="utf-8"))
    assert settings["model"] == "eleven_multilingual_v2"
    terms = tomllib.loads((_REPO / narrate.DICTIONARY).read_text(encoding="utf-8"))["terms"]
    assert all(isinstance(words, str) and words for words in terms.values())
