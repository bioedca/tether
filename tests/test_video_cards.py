# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The cards, the step titles and the zooms of the demo videos (#1579).

No test renders a video: a render needs Node.js and a browser. The tests read the page that
``scripts/video/render_video.py`` gives to Hyperframes.
"""

from __future__ import annotations

import importlib.util
import itertools
import json
import re
import shutil
from pathlib import Path

import pytest
from fontTools import ttLib

ROOT = Path(__file__).resolve().parents[1]
VIDEO = ROOT / "scripts" / "video"
CSS = (VIDEO / "hyperframes" / "cards.css").read_text(encoding="utf-8")

_spec = importlib.util.spec_from_file_location("render_video", VIDEO / "render_video.py")
render_video = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(render_video)
VideoError = render_video.VideoError


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    """A folder with the two records of the test video, and with no recording."""
    record = json.loads((VIDEO / "trial" / "record.json").read_text(encoding="utf-8"))
    for scheme in render_video.SCHEMES:
        (tmp_path / f"record-{scheme}.json").write_text(json.dumps({**record, "scheme": scheme}))
    return tmp_path


def _read(folder: Path):
    sample = render_video.SOURCES / "sample" / "video.json"
    return render_video.read_sources(sample, VIDEO / "trial" / "steps.toml", folder)


def _edit(folder: Path, scheme: str, change) -> None:
    path = folder / f"record-{scheme}.json"
    record = json.loads(path.read_text())
    change(record)
    path.write_text(json.dumps(record))


@pytest.mark.parametrize("scheme", render_video.SCHEMES)
def test_the_page_has_each_part_and_loads_no_file_of_a_different_host(folder, scheme):
    texts, takes, records = _read(folder)
    markup = render_video.page(texts, takes[scheme], records[scheme])
    for part in (
        *("Curate and correct", "Look at one molecule", "Synthetic demo data"),
        *("Tether 0.0.0 (test video)", "lockup.svg", 'class="beam"'),
        *("<b>1</b>Select a movie</p>", 'class="ring"', ">Movie</div>", ">Apparent E</span>"),
        *("Estimate the correction factors", "10.5281/zenodo.23306397", "CC BY 4.0"),
        f'<body class="{scheme}">',
    ):
        assert part in markup
    files = re.findall(r'(?:src|href)="([^"]*)"|url\("([^"]*)"\)', markup + CSS)
    assert {a or b for a, b in files} == {
        *("cards.css", "recording.mp4", "lockup.svg"),
        *("RedHatDisplay-Medium.ttf", "RedHatDisplay-Bold.ttf"),
    }


def test_the_steps_follow_the_title_card_and_the_time_between_them_is_cut_out(folder):
    _, takes, _ = _read(folder)
    starts = render_video.find_starts(takes["light"])
    assert starts == [
        {"id": "movie", "start": 2.0, "end": 6.0},
        {"id": "traces", "start": 6.0, "end": 9.0},
        {"id": "status", "start": 9.0, "end": 13.0},
    ]
    assert [take["from"] for take in takes["light"]] == [0.0, 5.0, 8.0]


def _opacity(markup: str, selector: str, time: float, total: float) -> float:
    """Return the opacity of an element at a time, as a browser gets it from the keyframes."""
    name = re.search(rf"^{selector}\{{animation:(m\d+) ", markup, re.M)[1]
    frames = re.search(rf"@keyframes {name}\{{(.*)\}}$", markup, re.M)[1]
    stops = [(float(t), float(o)) for t, o in re.findall(r"([\d.]+)%\{opacity:(\d)\}", frames)]
    place = 100 * time / total
    for (left, before), (right, after) in itertools.pairwise(stops):
        if left <= place <= right and left < right:
            return before + (after - before) * (place - left) / (right - left)
    raise AssertionError(f"no keyframe at {time} s")


def test_no_frame_between_a_card_and_the_recording_is_empty(folder):
    texts, takes, records = _read(folder)
    markup = render_video.page(texts, takes["light"], records["light"])
    total = 13.0 + render_video.CLOSING_SECONDS
    for change, before, after in ((2.0, "#title", "#stage"), (13.0, "#stage", "#closing")):
        for frame in range(-10, 10):
            time = change + frame / render_video.FPS
            shown = [_opacity(markup, name, time, total) for name in (before, after)]
            assert shown == pytest.approx([1, 0] if frame < 0 else [0, 1], abs=1e-3)


def test_a_zoom_of_exactly_two_seconds_is_accepted(folder):
    _edit(folder, "light", lambda record: record["steps"][0]["zoom"].update(start=0.1, end=2.1))
    _edit(folder, "dark", lambda record: record["steps"][0]["zoom"].update(start=1.1, end=3.0999))
    _read(folder)


def test_two_recordings_with_different_steps_are_refused(folder):
    _edit(
        folder,
        "dark",
        lambda record: record["steps"][1].update(
            end=7.0, terms=[{"text": "Apparent E", "start": 5.0, "end": 7.0}]
        ),
    )
    with pytest.raises(VideoError, match="same length"):
        _read(folder)
    _edit(folder, "dark", lambda record: record["steps"].pop())
    with pytest.raises(VideoError, match="not the steps of the step list"):
        _read(folder)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda step: step["zoom"].update(end=1.5), "too short"),
        (lambda step: step["zoom"].update(end=9.0), "not a time between"),
        (lambda step: step.pop("zoom"), "only one"),
        (lambda step: step.update(terms=[{"text": "FRET", "start": 0, "end": 4}]), "terms"),
    ],
)
def test_a_record_that_does_not_match_its_step_is_refused(folder, change, message):
    _edit(folder, "light", lambda record: change(record["steps"][0]))
    with pytest.raises(VideoError, match=message):
        _read(folder)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"title": "A" * 61}, "at most 60"),
        ({"title": "Estimate γ"}, "does not have γ"),
        ({"citation": " "}, "a text is missing"),
        ({"data_lines": []}, "one to three lines"),
    ],
)
def test_a_card_text_that_does_not_fit_is_refused(change, message):
    sample = json.loads((render_video.SOURCES / "sample" / "video.json").read_text("utf-8"))
    with pytest.raises(VideoError, match=message):
        render_video.read_card_texts({**sample, **change})


def test_the_fonts_have_each_permitted_character():
    for name in ("Medium", "Bold"):
        path = ROOT / "docs" / "assets" / "fonts" / f"RedHatDisplay-{name}.ttf"
        with ttLib.TTFont(path) as font:
            assert {ord(c) for c in render_video.CHARACTERS} <= set(font.getBestCmap())


@pytest.mark.parametrize(
    "box",
    [
        *([0, 0, 40, 20], [1784, 836, 40, 20], [900, 400, 90, 30]),
        *([0, 830, 1824, 26], [0, 0, 1824, 856], [300, 40, 300, 800]),
    ],
)
def test_a_zoom_keeps_the_control_the_ring_and_the_label_in_the_picture(box):
    view = render_video.zoom_view(box, [1824, 856])
    zoom, dx, dy = view["camera"]
    assert 1 <= zoom <= render_video.LARGEST_ZOOM
    for place, offset, size in ((box[0], dx, 1824), (box[1], dy, 856)):
        assert size - zoom * size <= offset <= 0  # no place outside the recording shows
        assert zoom * place + offset >= -0.01
    assert zoom * (box[0] + box[2]) + dx <= 1824.01
    assert zoom * (box[1] + box[3]) + dy <= 856.01
    left, top, width, height = view["ring"]
    assert min(left, top) >= 0 and left + width <= 1824 and top + height <= 856
    assert view["label"][1] >= 0 and 0 <= view["label"][2] <= 856 - 56


def test_a_box_outside_the_recording_is_refused():
    with pytest.raises(VideoError, match="not inside"):
        render_video.zoom_view([1800, 0, 90, 20], [1824, 856])


def _colors(scheme: str) -> dict[str, str]:
    block = re.search(rf"^\.{scheme} \{{(.*?)\}}", CSS, re.M | re.S).group(1)
    return dict(re.findall(r"--([a-z-]+): (#[0-9a-f]{6});", block))


def _luminance(color: str) -> float:
    parts = [int(color[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    linear = [p / 12.92 if p <= 0.04045 else ((p + 0.055) / 1.055) ** 2.4 for p in parts]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


@pytest.mark.parametrize("scheme", render_video.SCHEMES)
def test_the_colors_are_those_of_the_design_and_each_text_has_a_contrast_of_7(scheme):
    colors = _colors(scheme)
    design = (ROOT / "docs" / "maintainers" / "site-design.md").read_text(encoding="utf-8")
    rows = {"page": "Page", "tile": "Tile", "text": "Text", "muted": "Muted text", "line": "Line"}
    rows |= {"strong": "Strong", "strong-text": "Text on strong"}
    assert set(colors) == set(rows)
    for token, row in rows.items():
        cells = re.search(rf"^\| {row} \|(.*)\|$", design, re.M).group(1).split("|")
        assert colors[token] in cells[render_video.SCHEMES.index(scheme)], token
    pairs = [("text", "page"), ("muted", "page"), ("text", "tile"), ("strong-text", "strong")]
    for text, ground in pairs:
        low, high = sorted((_luminance(colors[text]), _luminance(colors[ground])))
        assert (high + 0.05) / (low + 0.05) >= 7, (text, ground)


def test_the_bottom_of_the_picture_stays_free():
    """The captions and the controls of the player show in the lowest 120 pixels or more."""
    assert render_video.STAGE_TOP + render_video.STAGE_HEIGHT == 1080 - 120
    assert ".card { position: absolute; inset: 0 160px 220px;" in CSS


def test_one_exact_version_of_hyperframes_is_pinned_and_renders_quietly(monkeypatch, tmp_path):
    package = json.loads((VIDEO / "hyperframes" / "package.json").read_text())
    lock = json.loads((VIDEO / "hyperframes" / "package-lock.json").read_text())
    pinned = package["dependencies"]["hyperframes"]
    assert re.fullmatch(r"\d+\.\d+\.\d+", pinned)
    assert lock["packages"]["node_modules/hyperframes"]["version"] == pinned

    calls = []
    monkeypatch.setattr(render_video, "hyperframes", lambda: Path("hyperframes.mjs"))
    monkeypatch.setenv("HYPERFRAMES_BROWSER_PATH", "browser")
    monkeypatch.setattr(render_video.subprocess, "run", lambda *a, **k: calls.append((a[0], k)))
    (tmp_path / "recording-light.mp4").write_bytes(b"")
    render_video.render("<html></html>", "light", tmp_path)
    ((command, options),) = calls
    assert command[:3] == ["node", "hyperframes.mjs", "render"]
    assert Path(options["env"]["HOME"]).is_relative_to(render_video.PROJECT)
    assert command[command.index("--frames-cache-dir") + 1] == "off"
    assert options["check"] and options["env"]["HYPERFRAMES_NO_TELEMETRY"] == "1"
    assert options["env"]["HYPERFRAMES_NO_UPDATE_CHECK"] == "1"
    assert [path.name for path in tmp_path.iterdir()] == ["recording-light.mp4"]


def test_a_different_version_of_hyperframes_is_refused(monkeypatch, tmp_path):
    shutil.copy(VIDEO / "hyperframes" / "package.json", tmp_path)
    monkeypatch.setattr(render_video, "PROJECT", tmp_path)
    with pytest.raises(VideoError, match="not installed"):
        render_video.hyperframes()
    package = tmp_path / "node_modules" / "hyperframes"
    package.mkdir(parents=True)
    (package / "package.json").write_text('{"version": "0.0.1"}')
    with pytest.raises(VideoError, match="is 0.0.1, not"):
        render_video.hyperframes()


def test_a_render_without_the_downloaded_browser_is_refused(monkeypatch, tmp_path):
    monkeypatch.delenv("HYPERFRAMES_BROWSER_PATH", raising=False)
    monkeypatch.setattr(render_video, "CACHE", tmp_path)
    with pytest.raises(VideoError, match="0 browsers"):
        render_video.browser()
