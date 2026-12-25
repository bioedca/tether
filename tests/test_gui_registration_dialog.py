# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The blocking dialog of a low-confidence registration (PRD §7.1, #351), headless.

A synthetic movie whose native fit is over a tight gate drives the three outcomes through the
extraction page and the Calibration menu's actions. The last tests hold the headless side: the
service command, ``tether extract`` and ``tether batch`` never ask.
"""

from __future__ import annotations

import dataclasses
import pickle
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("numpy")
pytest.importorskip("scipy")
pytest.importorskip("skimage")
pytest.importorskip("h5py")
tifffile = pytest.importorskip("tifffile")

import numpy as np  # noqa: E402

from _gui_harness import needs_qt  # noqa: E402
from tether.gui import registration_dialog as rd  # noqa: E402
from tether.gui.registration_dialog import OverGateChoice  # noqa: E402
from tether.imaging.calibrate import (  # noqa: E402
    LOW_CONFIDENCE_TAG,
    RegistrationMap,
    read_calibration,
)
from tether.imaging.extract import read_molecules  # noqa: E402
from tether.project import extract as core  # noqa: E402
from tether.services import ExtractRequest  # noqa: E402
from tether.services import run as run_service  # noqa: E402
from tether.services.extract import OverGateRefused  # noqa: E402

_SHAPE = (64, 96)  # 48-px halves, donor on the left
_DONOR = np.array([[12.0, 12.0], [24.0, 40.0], [16.0, 52.0]])
#: +2 px in x inside its half, and +3 px for one spot: the residual is about 0.34 px.
_ACCEPTOR = np.array([[62.0, 12.0], [74.0, 40.0], [67.0, 52.0]])
_GATE = 0.2
_REFUSED = OverGateRefused(0.75, 0.5, 65)


@pytest.fixture
def movie(tmp_path: Path) -> Path:
    rows, cols = np.mgrid[0 : _SHAPE[0], 0 : _SHAPE[1]]
    frame = np.full(_SHAPE, 80.0)
    for x, y in np.vstack([_DONOR, _ACCEPTOR]):
        frame += 400.0 * np.exp(-((rows - y) ** 2 + (cols - x) ** 2) / (2.0 * 1.5**2))
    data = np.ascontiguousarray(np.broadcast_to(frame, (12, *_SHAPE)), dtype=">u2")
    path = tmp_path / "movie.tif"
    tifffile.imwrite(path, data, photometric="minisblack", byteorder=">")
    return path


def _tags(project: Path) -> list[str]:
    tags = read_molecules(project)["tags"]
    return [t.decode() if isinstance(t, bytes) else str(t) for t in tags]


def _extracted(movie: Path, output: Path) -> RegistrationMap:
    """The movie's own map, from an extraction under the default gate."""
    return read_calibration(output, core.extract_movie(movie, output).calibration_id)


def _stub_tmap(monkeypatch, path: Path, fitted: RegistrationMap) -> Path:
    """A ``.tmap`` whose decode gives ``fitted`` (the MCOS format is not authored)."""
    imported = dataclasses.replace(
        fitted,
        source="imported",
        rms_residual=float("nan"),  # as an imported map is stored (ADR-0019)
        provenance={},
    )
    monkeypatch.setattr(core, "read_tmap", lambda _path: None)
    monkeypatch.setattr(core, "registration_map_from_tmap", lambda *_a, **_k: imported)
    path.write_bytes(b"stub .tmap; its decode is replaced")
    return path


# --- the texts and the next request (no Qt) -------------------------------------------------


def test_the_texts_give_the_residual_the_gate_and_the_pairs() -> None:
    assert rd.residual_text(_REFUSED) == (
        "RMS residual: 0.750 px. Gate: 0.5 px. Control-point pairs: 65."
    )
    assert str(_REFUSED) == (
        "registration over the gate: RMS 0.750 px, larger than the 0.5 px gate, on 65 "
        "control-point pair(s)"
    )
    aborted = rd.aborted_text("/data/movie.tif", _REFUSED)
    assert aborted.startswith("Not extracted: you aborted movie.tif.")
    assert "RMS 0.750 px" in aborted and "0.5 px gate" in aborted
    assert set(rd.BUTTON_TEXTS) == set(rd.CHOICE_TEXTS) == set(OverGateChoice)
    # What the accepted molecules get is the tag the core writes.
    assert LOW_CONFIDENCE_TAG in rd.CHOICE_TEXTS[OverGateChoice.ACCEPT]


def test_the_answered_request_changes_only_what_the_choice_says() -> None:
    request = ExtractRequest(
        movie="m.tif",
        output="o.tether",
        channel_layout="top-bottom",
        channel_layout_donor="bottom",
        rms_gate=0.2,
        condition="WT",
        refuse_over_gate=True,
    )
    accepted = rd.answered_request(request, OverGateChoice.ACCEPT)
    assert accepted == dataclasses.replace(request, refuse_over_gate=False)
    imported = rd.answered_request(request, OverGateChoice.IMPORT_TMAP, "a.tmap")
    # A .tmap sets the split itself, and an extraction refuses it beside a layout.
    assert imported == ExtractRequest(
        movie="m.tif",
        output="o.tether",
        rms_gate=0.2,
        condition="WT",
        tmap="a.tmap",
        refuse_over_gate=True,
    )
    with_map = dataclasses.replace(
        rd.without_layout(request), map_path="b.npz", map_optics="60x", confirm_optics=True
    )
    # The .tmap replaces a map file: passing both is refused.
    assert rd.answered_request(with_map, OverGateChoice.IMPORT_TMAP, "a.tmap") == imported
    assert rd.answered_request(request, OverGateChoice.ABORT) is None
    with pytest.raises(ValueError, match="needs its path"):
        rd.answered_request(request, OverGateChoice.IMPORT_TMAP)


def test_the_extraction_guide_quotes_every_text_of_the_dialog() -> None:
    guide = Path(__file__).resolve().parents[1] / "docs" / "how-to" / "extract-traces.md"
    page = " ".join(guide.read_text(encoding="utf-8").split())
    texts = [
        rd.TITLE,
        rd.OVER_GATE_MEANING,
        *rd.CHOICE_TEXTS.values(),
        *(f"**{text.replace('&', '')}**" for text in rd.BUTTON_TEXTS.values()),
    ]
    assert [text for text in texts if text not in page] == []


# --- the dialog -----------------------------------------------------------------------------


@pytest.fixture
def ask(qapp, qtbot):
    """Open a dialog and return it with the list its answers go to."""
    made: list[rd.OverGateDialog] = []

    def _ask(**kwargs) -> tuple[rd.OverGateDialog, list]:
        answers: list = []
        dialog = rd.OverGateDialog(
            _REFUSED, "/data/movie.tif", on_choice=lambda *a: answers.append(a), **kwargs
        )
        made.append(dialog)
        dialog.open()
        return dialog, answers

    yield _ask
    for dialog in made:
        dialog.dismiss()


@pytest.mark.gui
@needs_qt
def test_the_dialog_blocks_and_offers_exactly_three_choices_import_first(ask) -> None:
    from pyqtgraph.Qt import QtWidgets

    dialog, answers = ask()
    widget = dialog.dialog
    assert widget.isVisible() and widget.isModal()
    assert widget.windowTitle() == rd.TITLE
    buttons = widget.findChildren(QtWidgets.QPushButton)
    assert {b.text() for b in buttons} == set(rd.BUTTON_TEXTS.values()) and len(buttons) == 3
    assert dialog.mapping_button is None
    # PRD §7.1: the default focus is on importing a .tmap.
    chosen = dialog.buttons[OverGateChoice.IMPORT_TMAP]
    assert widget.focusWidget() is chosen
    assert [b for b in buttons if b.isDefault()] == [chosen]
    assert dialog.numbers_label.text() == rd.residual_text(_REFUSED)
    shown = "\n".join(label.text() for label in widget.findChildren(QtWidgets.QLabel))
    for text in ("movie.tif", rd.OVER_GATE_MEANING, *rd.CHOICE_TEXTS.values()):
        assert text in shown
    assert answers == []


@pytest.mark.gui
@needs_qt
def test_the_dialog_of_a_map_says_what_each_answer_does_to_the_map(ask) -> None:
    """The mapping page asks the same question about a map, not about a movie (#917)."""
    from pyqtgraph.Qt import QtWidgets

    words = rd.map_words("setup.npz")
    dialog, answers = ask(words=words)
    shown = "\n".join(label.text() for label in dialog.dialog.findChildren(QtWidgets.QLabel))
    assert "setup.npz" in shown and "movie.tif" not in shown
    assert rd.residual_text(_REFUSED) in shown
    for choice, text in rd.CHOICE_TEXTS.items():
        assert words.choices[choice] in shown and text not in shown
    dialog.buttons[OverGateChoice.ACCEPT].click()
    assert answers == [(OverGateChoice.ACCEPT, None)]


@pytest.mark.gui
@needs_qt
@pytest.mark.parametrize("way", ["button", "escape", "close"])
def test_abort_escape_and_the_close_button_all_abort(ask, qtbot, way) -> None:
    from pyqtgraph.Qt import QtCore

    dialog, answers = ask()
    if way == "button":
        dialog.buttons[OverGateChoice.ABORT].click()
    elif way == "escape":
        qtbot.keyClick(dialog.dialog, QtCore.Qt.Key.Key_Escape)
    else:
        dialog.dialog.close()
    assert answers == [(OverGateChoice.ABORT, None)]


@pytest.mark.gui
@needs_qt
def test_import_asks_for_the_file_and_a_cancelled_file_dialog_comes_back(
    ask, qtbot, monkeypatch
) -> None:
    from pyqtgraph.Qt import QtCore, QtWidgets

    picked = [""]
    monkeypatch.setattr(
        QtWidgets.QFileDialog, "getOpenFileName", staticmethod(lambda *_a: (picked[0], ""))
    )
    dialog, answers = ask()
    dialog.buttons[OverGateChoice.IMPORT_TMAP].click()
    assert answers == [] and dialog.dialog.isVisible()
    picked[0] = "/maps/beads.tmap"
    qtbot.keyClick(dialog.dialog, QtCore.Qt.Key.Key_Return)  # Enter is the default choice
    assert answers == [(OverGateChoice.IMPORT_TMAP, "/maps/beads.tmap")]


@pytest.mark.gui
@needs_qt
def test_accept_answers_once_and_a_dismissed_dialog_not_at_all(ask) -> None:
    dialog, answers = ask()
    dialog.buttons[OverGateChoice.ACCEPT].click()
    assert answers == [(OverGateChoice.ACCEPT, None)]
    dialog, answers = ask()
    dialog.dismiss()
    assert not dialog.dialog.isVisible() and answers == []


@pytest.mark.gui
@needs_qt
def test_the_mapping_page_opens_after_the_run_is_aborted(ask) -> None:
    """The hook of #917: the action ends the run as abort does, then opens the page."""
    order: list = []
    dialog, answers = ask(open_mapping=lambda: order.append(list(answers)))
    dialog.mapping_button.click()
    assert answers == [(OverGateChoice.ABORT, None)]
    assert order == [[(OverGateChoice.ABORT, None)]]


# --- the extraction page --------------------------------------------------------------------


@pytest.fixture
def page(qapp, qtbot, movie):
    from tether.gui.extraction import ExtractionSection

    messages: list[str] = []
    section = ExtractionSection(status=messages.append, open_project=lambda p: p)
    qtbot.addWidget(section.widget)
    section.messages = messages
    section.features_box.setChecked(False)
    section.set_condition("WT")
    section.set_field("rms_gate", str(_GATE))
    section.set_movie(movie)
    yield section
    section.close()


def _asked(qtbot, section) -> rd.OverGateDialog:
    qtbot.waitUntil(lambda: section.over_gate_dialog is not None, timeout=60_000)
    return section.over_gate_dialog


def _done(qtbot, section) -> None:
    qtbot.waitUntil(lambda: not section.busy, timeout=60_000)


@pytest.mark.gui
@needs_qt
def test_accept_with_a_flag_keeps_and_tags_every_molecule(page, qtbot, tmp_path) -> None:
    output = tmp_path / "accepted.tether"
    assert page.extract(output) is True
    dialog = _asked(qtbot, page)
    # Nothing is written, and the page takes no other command, until the user answers.
    assert not output.exists() and page.busy and page.extract_box.isHidden()
    assert page.messages[-1] == rd.waiting_text("movie.tif")
    assert page.preview() is False
    assert page.messages[-1] == f"Preview unavailable: {rd.WAITING_TEXT}"
    dialog.buttons[OverGateChoice.ACCEPT].click()
    assert page.over_gate_dialog is None
    _done(qtbot, page)
    summary = page.last_result.summary
    assert summary.low_confidence_registration and summary.n_molecules == 3
    assert _tags(output) == [LOW_CONFIDENCE_TAG] * 3
    stored = read_calibration(output, summary.calibration_id)
    assert stored.rms_residual == summary.rms_residual > _GATE
    assert stored.low_confidence
    assert LOW_CONFIDENCE_TAG in page.tags_label.text()
    # The answer is not kept: the next movie over the gate asks again.
    assert page.extract(tmp_path / "next.tether") is True
    _asked(qtbot, page)


@pytest.mark.gui
@needs_qt
def test_abort_writes_nothing_and_says_why(page, qtbot, tmp_path, movie) -> None:
    before = sorted(tmp_path.iterdir())
    assert page.extract(tmp_path / "aborted.tether") is True
    _asked(qtbot, page).buttons[OverGateChoice.ABORT].click()
    assert not page.busy
    assert sorted(tmp_path.iterdir()) == before
    assert page.last_result is None and page.open_button.isHidden()
    assert not page.extract_box.isHidden()
    text = page.result_label.text()
    assert text == page.messages[-1]
    assert text.startswith("Not extracted: you aborted movie.tif.") and "RMS 0.3" in text


@pytest.mark.gui
@needs_qt
def test_import_extracts_the_movie_with_the_tmap_and_the_page_shows_it(
    page, qtbot, tmp_path, movie, monkeypatch
) -> None:
    from pyqtgraph.Qt import QtWidgets

    fitted = _extracted(movie, tmp_path / "source.tether")
    tmap = _stub_tmap(monkeypatch, tmp_path / "beads.tmap", fitted)
    monkeypatch.setattr(
        QtWidgets.QFileDialog, "getOpenFileName", staticmethod(lambda *_a: (str(tmap), ""))
    )
    # A layout set on the page would be refused beside the .tmap; the .tmap replaces it.
    page.set_field("channel_layout", "side-by-side")
    output = tmp_path / "imported.tether"
    assert page.extract(output) is True
    _asked(qtbot, page).buttons[OverGateChoice.IMPORT_TMAP].click()
    assert page.plan_label.text().endswith("the layout of the .tmap beads.tmap")
    _done(qtbot, page)
    assert page.last_result is not None, page.messages[-1]
    summary = page.last_result.summary
    assert summary.registration_source == "imported"
    assert _tags(output) == [""] * summary.n_molecules and summary.n_molecules == 3
    # The map's residual is stored as it is for an imported map: not measured.
    assert np.isnan(read_calibration(output, summary.calibration_id).rms_residual)
    source, options, kwargs = page.review_inputs()
    assert source == str(movie) and options.channel_layout is None
    assert kwargs == {"tmap": str(tmap), "map_path": None}


def _broken_tmap(monkeypatch, tmp_path: Path) -> None:
    """Make the file dialog of **Import a .tmap…** return a text file."""
    from pyqtgraph.Qt import QtWidgets

    broken = tmp_path / "broken.tmap"
    broken.write_text("not a map")
    monkeypatch.setattr(
        QtWidgets.QFileDialog, "getOpenFileName", staticmethod(lambda *_a: (str(broken), ""))
    )


#: The message of an imported file that is no ``.tmap``.
_BROKEN = (
    "Extraction failed: could not use the Deep-LASI .tmap broken.tmap: "
    "the file is damaged or not a Deep-LASI .tmap"
)


@pytest.mark.gui
@needs_qt
def test_importing_a_broken_tmap_names_the_file_and_no_option(
    page, qtbot, tmp_path, monkeypatch
) -> None:
    """The window has no ``--tmap``, so its message does not name one (#2198)."""
    _broken_tmap(monkeypatch, tmp_path)
    output = tmp_path / "broken.tether"
    assert page.extract(output) is True
    _asked(qtbot, page).buttons[OverGateChoice.IMPORT_TMAP].click()
    _done(qtbot, page)
    assert page.result_label.text() == page.messages[-1] == _BROKEN
    assert not output.exists()


@pytest.mark.gui
@needs_qt
def test_a_page_that_closes_dismisses_the_dialog_and_writes_nothing(page, qtbot, tmp_path) -> None:
    output = tmp_path / "closed.tether"
    assert page.extract(output) is True
    dialog = _asked(qtbot, page)
    n_messages = len(page.messages)
    page.close()
    assert page.over_gate_dialog is None and not dialog.dialog.isVisible()
    assert not page.busy and len(page.messages) == n_messages
    assert not output.exists()


@pytest.mark.gui
@needs_qt
def test_a_registration_within_the_gate_asks_nothing(page, qtbot, tmp_path, monkeypatch) -> None:
    from tether.gui import extraction

    monkeypatch.setattr(
        extraction, "OverGateDialog", lambda *_a, **_k: pytest.fail("the dialog was built")
    )
    page.set_field("rms_gate", "0.5")
    assert page.extract(tmp_path / "within.tether") is True
    _done(qtbot, page)
    assert page.last_result.summary.molecule_tags == ()


# --- the Calibration menu -------------------------------------------------------------------


@pytest.fixture
def actions(qapp, movie, tmp_path):
    """The menu's actions with a map file whose residual is over its own gate."""
    from tether.gui.calibration import ChannelMapActions
    from tether.imaging.calibrate import save_map

    fitted = _extracted(movie, tmp_path / "source.tether")
    strict = save_map(dataclasses.replace(fitted, gate_px=_GATE), tmp_path / "strict.npz")
    messages: list[str] = []
    made = ChannelMapActions(status=messages.append, open_project=lambda p: p)
    made.messages, made.fitted = messages, fitted
    assert made.choose_map(strict) is not None
    yield made
    made.close()


@pytest.mark.gui
@needs_qt
def test_the_menu_asks_about_an_over_gate_map_and_abort_writes_nothing(
    actions, qtbot, movie, tmp_path
) -> None:
    output = tmp_path / "menu.tether"
    assert actions.extract_with_map(movie, output) is True
    dialog = _asked(qtbot, actions)
    assert not output.exists() and actions.busy
    assert actions.mapping_page is None and dialog.mapping_button is not None
    assert actions.choose_map(tmp_path / "strict.npz") is None
    assert actions.messages[-1] == f"Choose channel map unavailable: {rd.WAITING_TEXT}"
    dialog.buttons[OverGateChoice.ABORT].click()
    assert not actions.busy and not output.exists() and actions.last_result is None
    assert actions.messages[-1].startswith("Not extracted: you aborted movie.tif.")


@pytest.mark.gui
@needs_qt
def test_the_menus_dialog_opens_the_mapping_page_and_extracts_nothing(
    actions, qtbot, movie, tmp_path
) -> None:
    output = tmp_path / "menu.tether"
    assert actions.extract_with_map(movie, output) is True
    _asked(qtbot, actions).mapping_button.click()
    assert actions.mapping_page is not None and actions.mapping_page.dialog.isVisible()
    assert not actions.busy and not output.exists() and actions.last_result is None


@pytest.mark.gui
@needs_qt
def test_the_menu_imports_a_tmap_for_this_movie_only(
    actions, qtbot, movie, tmp_path, monkeypatch
) -> None:
    from pyqtgraph.Qt import QtWidgets

    tmap = _stub_tmap(monkeypatch, tmp_path / "beads.tmap", actions.fitted)
    monkeypatch.setattr(
        QtWidgets.QFileDialog, "getOpenFileName", staticmethod(lambda *_a: (str(tmap), ""))
    )
    output = tmp_path / "menu.tether"
    assert actions.extract_with_map(movie, output) is True
    _asked(qtbot, actions).buttons[OverGateChoice.IMPORT_TMAP].click()
    _done(qtbot, actions)
    assert actions.last_result.summary.registration_source == "imported"
    assert "with channel map beads.tmap -> menu.tether" in actions.messages[-1]
    assert actions.map_path == tmp_path / "strict.npz"  # the session's map stays


@pytest.mark.gui
@needs_qt
def test_a_broken_tmap_from_the_menu_names_the_file_and_no_option(
    actions, qtbot, movie, tmp_path, monkeypatch
) -> None:
    _broken_tmap(monkeypatch, tmp_path)
    output = tmp_path / "menu.tether"
    assert actions.extract_with_map(movie, output) is True
    _asked(qtbot, actions).buttons[OverGateChoice.IMPORT_TMAP].click()
    _done(qtbot, actions)
    assert actions.messages[-1] == _BROKEN
    assert not output.exists()


@pytest.mark.gui
@needs_qt
def test_closing_the_window_dismisses_the_menus_dialog(actions, qtbot, movie, tmp_path) -> None:
    output = tmp_path / "menu.tether"
    assert actions.extract_with_map(movie, output) is True
    dialog = _asked(qtbot, actions)
    actions.close()
    assert actions.over_gate_dialog is None and not dialog.dialog.isVisible()
    assert not output.exists()


# --- the headless side never asks -----------------------------------------------------------


def test_the_service_refuses_before_any_trace_is_read_and_keeps_the_numbers(
    movie, tmp_path, monkeypatch
) -> None:
    monkeypatch.setattr(
        core, "extract_molecules", lambda *_a, **_k: pytest.fail("the traces were read")
    )
    output = tmp_path / "refused.tether"
    request = ExtractRequest(
        movie=str(movie), output=str(output), rms_gate=_GATE, refuse_over_gate=True
    )
    with pytest.raises(OverGateRefused, match="registration over the gate: RMS 0.3") as caught:
        run_service(request)
    refused = caught.value
    assert refused.rms_residual > refused.gate_px == _GATE and refused.n_control_points == 3
    assert not output.exists()
    # The core's error keeps the words that tether batch records, and both errors survive a
    # process boundary.
    error = refused.__cause__
    assert isinstance(error, core.OverGateError) and str(error) == core.OVER_GATE_ERROR
    for one in (refused, error):
        again = pickle.loads(pickle.dumps(one))  # noqa: S301 - our own bytes
        assert type(again) is type(one) and str(again) == str(one)
        assert again.rms_residual == one.rms_residual


def test_the_default_request_is_accept_with_flag(movie, tmp_path) -> None:
    assert ExtractRequest(movie="m", output="o").refuse_over_gate is False
    output = tmp_path / "flagged.tether"
    result = run_service(ExtractRequest(movie=str(movie), output=str(output), rms_gate=_GATE))
    assert result.summary.molecule_tags == (LOW_CONFIDENCE_TAG,)
    assert _tags(output) == [LOW_CONFIDENCE_TAG] * 3


def test_the_command_line_never_loads_the_dialog(movie, tmp_path) -> None:
    """``tether extract`` and ``tether batch`` on an over-gate movie, in a process of their own:
    the first keeps and flags it with a warning, the second follows its policy, and no module
    of ``tether.gui`` and no Qt is loaded."""
    from tether.services.profile import ExtractionProfile, write_profile

    write_profile(ExtractionProfile(rms_gate=_GATE), tmp_path / "gate.json")
    code = """
import sys
from tether.cli import main
movie, out = sys.argv[1:]
print("extract", main(["extract", movie, "-o", out + "/one.tether", "--rms-gate", "0.2"]))
for policy in ("warn", "fail"):
    folder = f"{out}/{policy}"
    argv = ["batch", movie, "-d", folder, "--policy", policy, "--no-idealize"]
    print(policy, main([*argv, "--profile", out + "/gate.json"]))
loaded = [m for m in sys.modules if m.startswith(("tether.gui", "PySide6", "pyqtgraph"))]
print("loaded", loaded)
"""
    done = subprocess.run(  # noqa: S603 - our own interpreter and code
        [sys.executable, "-c", code, str(movie), str(tmp_path)],
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    lines = done.stdout.splitlines()
    assert "extract 0" in lines and "warn 0" in lines and "fail 1" in lines, done.stderr
    assert "loaded []" in lines
    assert "warning: registration RMS" in done.stderr
    assert _tags(tmp_path / "one.tether") == [LOW_CONFIDENCE_TAG] * 3
    assert _tags(tmp_path / "warn" / "movie.tether") == [LOW_CONFIDENCE_TAG] * 3
