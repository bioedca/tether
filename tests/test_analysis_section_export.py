# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""**Export figure…** of the Analyze section (#377, FR-PLOT).

Headless ``pytest-qt`` tests (``QT_QPA_PLATFORM=offscreen``). They check:

* the page writes the PDF, SVG, PNG and provenance file of the figure that it shows, with a
  record of the stale-fit choice of each series;
* the size and the theme of the window, and the draws before the export, change no byte of the
  files, and the export leaves the preview as it was;
* the button is off with its reason while no figure is drawn;
* the dialog proposes a name, one question covers every file that would be replaced, and **No**
  keeps them;
* **Also save the data (CSV)** is off when the dialog opens, and with it the tables of the plot are
  written beside the figure (#1313);
* a failed export is said in the notice, and **Open folder** opens the folder of the last export.
"""

from __future__ import annotations

import importlib.util
import json

import numpy as np
import pytest

from tether.services.exports import export_plot, figure_files
from tether.services.plots import ALL_MOLECULES, PlotSeries, compose_plot

_HAS_QT = all(importlib.util.find_spec(m) is not None for m in ("pyqtgraph", "PySide6"))
pytestmark = [
    pytest.mark.gui,
    pytest.mark.skipif(not _HAS_QT, reason="pyqtgraph/PySide6 not installed"),
]

MODEL = "vbconhmm"
STATE_NUMBER = "population_state_number"
DWELL = "population_dwell_times"
WHEN = "2026-01-01T00:00:00+00:00"


@pytest.fixture
def store(tmp_path):
    """Four molecules with a two-state model; the fits of molecules 1 and 3 are stale."""
    from _analysis_store import build_store_with_model

    n, t = 4, 40
    states = np.array([[(j // (4 + i)) % 2 for j in range(t)] for i in range(n)])
    project, _keys = build_store_with_model(
        tmp_path,
        states,
        np.array([0.25, 0.75]),
        stale=[False, True, False, True],
        model_name=MODEL,
    )
    return project.path


@pytest.fixture
def section(qtbot):
    from tether.gui.analysis_section import AnalysisSection

    page = AnalysisSection()
    qtbot.addWidget(page.widget)
    yield page
    page.close()


@pytest.fixture
def dialogs(monkeypatch):
    """Work the real export dialog through its controls, and answer the question; keep the texts.

    ``path`` is typed as the destination, or the dialog is cancelled without one, and ``data``
    clicks **Also save the data (CSV)**. ``boxes`` holds the state of that box at each opening.
    """
    from types import SimpleNamespace

    from pyqtgraph.Qt import QtCore, QtWidgets

    buttons = QtWidgets.QMessageBox.StandardButton
    seen = SimpleNamespace(
        path="", data=False, answer=buttons.No, proposed=[], boxes=[], asked=[], buttons=buttons
    )

    def work() -> None:
        dialog = QtWidgets.QApplication.activeModalWidget()
        try:
            field = dialog.findChild(QtWidgets.QLineEdit)
            box = dialog.findChild(QtWidgets.QCheckBox)
            seen.proposed.append(field.text())
            seen.boxes.append((box.text(), box.isChecked()))
            if seen.path:
                field.setText(str(seen.path))
                if seen.data:
                    box.click()
                ok = QtWidgets.QDialogButtonBox.StandardButton.Ok
                dialog.findChild(QtWidgets.QDialogButtonBox).button(ok).click()
        finally:
            if dialog.isVisible():  # not accepted: cancel it, so that a failure never hangs
                dialog.reject()

    def export(section) -> None:
        QtCore.QTimer.singleShot(0, work)
        section.export_button.click()

    def question(_parent, _title, text, *_buttons):
        seen.asked.append(text)
        return seen.answer

    seen.export = export
    monkeypatch.setattr(QtWidgets.QMessageBox, "question", question)
    return seen


def _bytes(stem) -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in figure_files(stem)}


def test_the_page_exports_the_figure_it_shows_whatever_the_window_looks_like(
    qtbot, section, store, tmp_path
) -> None:
    from tether.gui import theme

    section.set_project(store)
    section.set_plot(STATE_NUMBER)
    section.set_include_stale(0, True)
    before = theme.mode()
    try:
        theme.set_mode("dark")
        section.widget.resize(1100, 500)
        with qtbot.waitExposed(section.widget):
            section.widget.show()
        section.canvas.draw()
        section.canvas.draw()
        size = tuple(section.figure.get_size_inches())
        texts = len(section.figure.texts)
        result = section.export_figure(tmp_path / "shown", created_utc=WHEN)
    finally:
        theme.set_mode(before)
    assert result is not None, section.notice_text
    # The preview keeps its size, and the export draws no footer on it.
    assert tuple(section.figure.get_size_inches()) == size != (6.4, 4.8)
    assert len(section.figure.texts) == texts
    again = section.export_figure(tmp_path / "again", created_utc=WHEN)
    assert again is not None, section.notice_text

    # The same composition drawn and exported with no window.
    series = [PlotSeries(ALL_MOLECULES, None, include_stale=True)]
    outcome = compose_plot(store, STATE_NUMBER, series, model_name=MODEL)
    export_plot(store, outcome, tmp_path / "plain", created_utc=WHEN)
    for ending in (".pdf", ".svg", ".png"):
        shown = (tmp_path / f"shown{ending}").read_bytes()
        assert shown == (tmp_path / f"plain{ending}").read_bytes(), ending
        assert shown == (tmp_path / f"again{ending}").read_bytes(), ending

    parameters = json.loads(result.provenance_path.read_text(encoding="utf-8"))["parameters"]
    (record,) = parameters["series"]
    assert (record["label"], record["include_stale"]) == (ALL_MOLECULES, True)
    assert section.notice_text == (
        "Exported the figure to shown.pdf, shown.svg, shown.png, with shown.provenance.json."
    ).replace("shown", "again")


def test_the_button_is_off_with_its_reason_while_no_figure_is_drawn(qtbot, store) -> None:
    from tether.gui.analysis_section import EXPORT_FIGURE_TIP
    from tether.gui.requirements import NO_PROJECT_TEXT
    from tether.gui.shell import TetherShell

    shell = TetherShell()
    qtbot.addWidget(shell.window)
    try:
        page = shell.analysis_section
        button = page.export_button
        assert not button.isEnabled() and NO_PROJECT_TEXT in button.toolTip()
        assert shell.load_project(store) is not None, shell.status_message
        assert button.isEnabled() and button.toolTip() == EXPORT_FIGURE_TIP
        page.remove_series(0)
        assert not button.isEnabled()
        # A long reason takes several lines in the tooltip (#2320).
        assert page.empty_text in button.toolTip().replace("\n", " ")
        assert page.empty_text in button.accessibleDescription()
        assert page.export_figure(store.with_name("none")) is None
        assert page.notice_text == f"No figure was exported: {page.empty_text}"
        assert not list(store.parent.glob("none*"))
    finally:
        shell.close()


def test_one_question_covers_every_file_that_is_replaced(section, store, tmp_path, dialogs) -> None:
    section.set_project(store)
    dialogs.export(section)  # the dialog is cancelled
    assert dialogs.proposed == [str(store.with_name(f"{store.stem}-fret-efficiency-histogram"))]
    assert section.notice_text == ""

    figures = tmp_path / "figures"
    figures.mkdir()
    dialogs.path = figures / "fig.pdf"  # an ending that a person types is taken off
    dialogs.export(section)
    assert dialogs.asked == [] and all(p.is_file() for p in figure_files(figures / "fig"))

    (figures / "fig.svg").unlink()
    (figures / "fig.pdf").write_bytes(b"earlier")
    before = {p.name: p.read_bytes() for p in figures.glob("fig*")}
    dialogs.export(section)
    # The next figure of the project is proposed in the folder of the last one.
    assert dialogs.proposed[-1] == str(figures / f"{store.stem}-fret-efficiency-histogram")
    assert dialogs.asked == [f"Replace fig.pdf, fig.png, fig.provenance.json in {figures}?"]
    assert section.notice_text == "No figure was exported: the files there were kept."
    assert {p.name: p.read_bytes() for p in figures.glob("fig*")} == before

    dialogs.answer = dialogs.buttons.Yes
    dialogs.export(section)
    assert _bytes(figures / "fig")["fig.pdf"].startswith(b"%PDF")


@pytest.mark.parametrize("data", [False, True], ids=["off", "on"])
def test_the_data_box_adds_the_tables_of_the_plot(section, store, tmp_path, dialogs, data) -> None:
    section.set_project(store)
    section.set_plot(DWELL)  # a plot with several tables
    figures = tmp_path / "figures"
    figures.mkdir()
    dialogs.path, dialogs.data = figures / "fig", data
    dialogs.export(section)
    assert dialogs.boxes == [("Also save the data (CSV)", False)]
    usual = {p.name for p in figure_files(figures / "fig")}
    tables = {"fig.csv", "fig.fit.csv", "fig.model.csv"} if data else set()
    assert {p.name for p in figures.glob("fig*")} == usual | tables, section.notice_text

    parameters = json.loads((figures / "fig.provenance.json").read_text(encoding="utf-8"))[
        "parameters"
    ]
    assert set(parameters.get("data_tables", {}).values()) == tables
    said = " Its data: fig.csv, fig.model.csv, fig.fit.csv." if data else ""
    assert section.notice_text == (
        f"Exported the figure to fig.pdf, fig.svg, fig.png, with fig.provenance.json.{said}"
    )
    if data:
        # The same files as an export of the same composition from a script.
        outcome = compose_plot(store, DWELL, [PlotSeries(ALL_MOLECULES, None)], model_name=MODEL)
        plain = export_plot(store, outcome, tmp_path / "fig", data_csv=True)
        for path in plain.data_paths.values():
            lines, theirs = (
                [x for x in p.read_text(encoding="utf-8").splitlines() if "created_utc" not in x]
                for p in (figures / path.name, path)
            )
            assert lines == theirs, path.name

    dialogs.path = ""
    dialogs.export(section)  # the choice is not kept
    assert dialogs.boxes[-1] == ("Also save the data (CSV)", False)


def test_the_question_names_the_tables_that_the_data_box_replaces(
    section, store, tmp_path, dialogs
) -> None:
    """Also a table that is not Tether's; a table that the plot does not have is left (#1313)."""
    section.set_project(store)
    (tmp_path / "fig.csv").write_text("mine", encoding="utf-8")
    (tmp_path / "fig.notes.csv").write_text("mine", encoding="utf-8")
    dialogs.path, dialogs.data = tmp_path / "fig", True
    dialogs.export(section)
    assert dialogs.asked == [f"Replace fig.csv in {tmp_path}?"]
    assert (tmp_path / "fig.csv").read_text(encoding="utf-8") == "mine"
    assert not (tmp_path / "fig.pdf").exists()

    dialogs.answer = dialogs.buttons.Yes
    dialogs.export(section)
    assert (tmp_path / "fig.csv").read_text(encoding="utf-8").startswith("# tether_version: ")
    assert (tmp_path / "fig.notes.csv").read_text(encoding="utf-8") == "mine"

    dialogs.data = False  # the table of the figure before stays, and the question says so
    dialogs.export(section)
    assert "fig.csv" not in dialogs.asked[-1].splitlines()[0]
    assert dialogs.asked[-1].splitlines()[2].startswith("Not replaced: fig.csv. ")


def test_the_dialog_says_what_it_saves_and_browse_fills_the_destination(
    qtbot, tmp_path, monkeypatch
) -> None:
    from pyqtgraph.Qt import QtWidgets

    from tether.gui.analysis_section import FigureExportDialog

    dialog = FigureExportDialog(tmp_path / "fig")
    qtbot.addWidget(dialog.dialog)
    assert dialog.ok_button.isEnabled() and not dialog.data_box.isChecked()
    assert dialog.files_text == "Saves PDF, SVG and PNG files, and a provenance file."
    dialog.data_box.click()
    assert dialog.files_text == (
        "Saves PDF, SVG and PNG files, a provenance file, and the data as CSV files."
    )

    for nameless in (" ", f"{tmp_path}/"):
        dialog.destination.setText(nameless)
        assert not dialog.ok_button.isEnabled() and dialog.path() is None
        assert dialog.files_text == "Give a name for the files."
    dialog.destination.setText(str(tmp_path))  # a folder, so the files would go beside it
    assert not dialog.ok_button.isEnabled()
    assert dialog.files_text == "This is a folder. Add a name for the files."
    dialog.destination.setText(str(tmp_path / "absent" / "fig"))
    assert not dialog.ok_button.isEnabled()
    assert dialog.files_text == "This folder does not exist."
    dialog.destination.setText("other.pdf")  # a name alone goes to the folder proposed
    assert dialog.ok_button.isEnabled() and dialog.path() == tmp_path / "other.pdf"

    calls = []

    def save(_parent, _title, start, name_filter, **options):
        calls.append((start, name_filter, options))
        return (str(tmp_path / "chosen") if len(calls) == 1 else ""), ""

    monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", save)
    dialog.browse_button.click()
    dialog.browse_button.click()  # cancelled: the destination stays
    assert dialog.destination.text() == str(tmp_path / "chosen")
    start, name_filter, options = calls[0]
    assert start == str(tmp_path / "other.pdf")
    # With an ending in the filter, the macOS panel adds it and asks its own question first.
    assert name_filter.rpartition("(")[2] == "*)"
    assert options == {"options": QtWidgets.QFileDialog.Option.DontConfirmOverwrite}


def test_a_failed_export_says_why_and_open_folder_opens_the_last_one(
    section, store, tmp_path, monkeypatch
) -> None:
    from tether.gui import about

    opened: list[str] = []
    monkeypatch.setattr(about, "open_external", lambda url: opened.append(url) or True)
    section.set_project(store)
    assert section.export_figure(tmp_path / "absent" / "fig") is None
    assert section.notice_text.startswith("The figure was not exported: ")
    assert section.open_folder_button.isHidden()

    assert section.export_figure(tmp_path / "fig") is not None
    assert not section.open_folder_button.isHidden()
    section.open_folder_button.click()
    assert [url.rstrip("/").rsplit("/", 1)[-1] for url in opened] == [tmp_path.name]

    section.set_project(None)  # the folder was of the closed project
    assert section.open_folder_button.isHidden()
