# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The guided first run (``docs/tutorial.md``, #176) still matches what Tether does.

The tutorial tells a learner what each step prints so they can check themselves. Those
lines are quoted from the program, so nothing but a test keeps them true. This module
runs the page's steps on the committed sample movie and asserts that every quoted line is
both on the page and what the program actually produces:

* the sample movie still regenerates byte for byte from ``scripts/make_tutorial_movie.py``,
  and stays under the 200 KB budget the page's size line quotes;
* the shell previews and extracts the movie on its extraction page and opens the project,
  with the counts and the lines the page quotes (#603) (``gui``; headless);
* in the same shell it browses, goes from a trace to its movie spot and back, rejects,
  accepts, draws the population histogram and exports the molecule table with the
  status-bar lines the page quotes;
* in a shown window, the first key of step 5 acts with no click before it (#2531);
* no step asks for a terminal, and ``tether extract``, to which step 3 links, finds the same
  molecules;
* **File → Export** writes the molecule table with the count the page shows (#621).

Step 7 (idealize) needs the tMAVEN sidecar for the fit itself, so the store-backed
idealizer the shell wires is replaced by a stub that returns a path; the **I** key, the
background worker and both status-bar lines the page quotes are the shell's own (#749).
Default tier only: no ``large``, ``sidecar`` or ``deep`` marker.
"""

from __future__ import annotations

import csv
import importlib.util
import re
import shutil
import threading
from pathlib import Path

import pytest

pytest.importorskip("numpy")
pytest.importorskip("scipy")
pytest.importorskip("skimage")
pytest.importorskip("h5py")
pytest.importorskip("tifffile")

from tether.cli import main  # noqa: E402

_ROOT = Path(__file__).resolve().parents[1]
PAGE = _ROOT / "docs" / "tutorial.md"
MOVIE = _ROOT / "docs" / "tutorial" / "data" / "tutorial_movie.tif"
SCRIPT = _ROOT / "scripts" / "make_tutorial_movie.py"

_HAS_QT = all(importlib.util.find_spec(m) is not None for m in ("pyqtgraph", "PySide6"))
_needs_qt = pytest.mark.skipif(not _HAS_QT, reason="pyqtgraph/PySide6 not installed")

#: Step 3 (#603): the movie's line, the end of the preview and the result panel's three lines.
SUMMARY_LINE = "tutorial_movie.tif: 24 frames, 80 × 40 px, 16-bit, frame time not given"
PREVIEW_LINE = "Preview of tutorial_movie.tif completed"
RESULT_START = (
    "Extracted 3 molecule(s) into tutorial.tether. Condition Tutorial; frame time not given, "
    "so the time axis is in frames"
)
REGISTRATION_LINE = (
    "Registration: a native fit from the movie's own spots, with a residual of 0.000 px, "
    "within the 0.5 px gate. The two halves line up."
)
#: The donor-side check (#646): three molecules are too few for it to judge.
DONOR_SIDE_LINE = (
    "Donor side, inconclusive: not enough bleach events to check the donor side "
    "(0 found, 15 needed)."
)
#: The same extraction from the command line, for a reader who follows step 3's link.
EXTRACT_LINE = "Extracted 3 molecule(s) -> tutorial.tether"
#: The colocalization rule (#920): every tutorial donor spot has its acceptor spot.
COLOC_LINE = "  colocalization: partner-in-both kept 3 (donor-anchored would keep 3)"
SIDE_CHECK_LINE = (
    "  donor side: not enough bleach events to check the donor side (0 found, 15 needed)."
)
OPEN_LINE = "Opened tutorial.tether — 3 molecule(s)"
BROWSE_LINE = "Molecule mol-1 (2/3)"
#: Step 5's movie panel (#604): Enter on ``mol-1`` centres its spot in the sample movie.
JUMP_LINE = "Jumped to mol-1 in movie tutorial_movie.tif"
ACCEPTED_IDS = (
    "463104a0a9ee0dca67d4eb2981655e11d79ac500d70fbb3cdc5c388de7a77392",
    "7336bcd251ba30a5eed2781067a1c4c3025f7d854f1ecf7c109b0859eadf4057",
)
#: Step 6's lines: each decision is followed by the molecule shown next (#631).
#: A decision names the molecule as the list does; the key stays in the message log (#1934).
REJECT_LINE = "Rejected mol-0; Molecule mol-1 (2/3)"
ACCEPT_LINES = (
    "Accepted mol-1; Molecule mol-2 (3/3)",
    "Accepted mol-2; end of the list reached",
)
#: Step 4: what the status bar says once the project is open; the tutorial trains no ranker.
RANKER_START = "Ranker: No model loaded: tutorial.tether has no labeled molecules"
HISTOGRAM_LINE = "FRET-efficiency histogram — All molecules: 2 molecule(s)"
#: Step 9's line: the molecule table of the two accepted molecules (#621).
EXPORT_LINE = "Exported 2 molecule(s) -> tutorial.csv"
#: Frames in each molecule's trace: the histogram's 48 frames are two molecules of 24.
N_FRAMES = 24
IDEALIZING_LINE = "Idealizing project (consensus VB-HMM)…"
IDEALIZED_LINE = (
    "Idealized the project with consensus VB-HMM: 2 states, 2 molecules fitted (model vbconhmm)"
)


def _project_fit():
    from tether.gui.idealize_project import ProjectFit

    return ProjectFit()


def _page() -> str:
    return PAGE.read_text(encoding="utf-8")


def _load_script():
    spec = importlib.util.spec_from_file_location("make_tutorial_movie", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _extract(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys) -> str:
    """Make step 3's project with ``tether extract``, from inside the tutorial folder."""
    shutil.copyfile(MOVIE, tmp_path / "tutorial_movie.tif")
    monkeypatch.chdir(tmp_path)
    assert main(["extract", "tutorial_movie.tif", "-o", "tutorial.tether"]) == 0
    return capsys.readouterr().out


def test_sample_movie_regenerates_byte_identical(capsys) -> None:
    assert _load_script().main(["--check"]) == 0, capsys.readouterr().err


def test_sample_movie_size_is_quoted_and_under_budget() -> None:
    size = MOVIE.stat().st_size
    assert size < 200_000
    assert f"The file is {size:,} bytes." in _page()


def test_page_builds_the_project_from_the_movie() -> None:
    """No project is downloaded: the first mention of one is the step that writes it."""
    page = _page()
    extract = page.index("\n## 3. Extract the molecules\n")
    assert page.index("tutorial/data/tutorial_movie.tif") < extract
    assert page.index("tutorial.tether") > extract


def test_step_2_gives_the_menu_action_first_and_then_the_download() -> None:
    """The installed copy needs no network; the download is for a source checkout (#665)."""
    from tether.gui import sample_data

    step = _step(_page(), 2)
    action = step.index("1. Choose **Help → Open sample data**.")
    assert action < step.index("\n### ") < step.index("(tutorial/data/tutorial_movie.tif)")
    assert "Click **Copy and open**." in step
    assert f"`{sample_data.SAMPLE_FOLDER}` in your documents" in " ".join(step.split())
    assert "Click **Choose…** beside **Movie**" in step
    assert "SHA" not in step  # the application checks the movie; the reader does not


def test_no_step_needs_a_terminal() -> None:
    """The page has no command to type and no shell fence: it is done in the application (#603)."""
    page = _page()
    steps = page[page.index("\n## 1. ") : page.index("\n## You are done")]
    assert set(re.findall(r"^```(\w*)$", steps, re.M)) == {"text", ""}
    assert not re.findall(r"`(?:tether|tether-gui|cd|python)(?: [^`]*)?`", steps)
    # Step 3 says once where the command line is, for a reader who wants it.
    assert _step(page, 3).count("(cli.md") == 1


def test_the_command_line_finds_the_same_molecules(tmp_path, monkeypatch, capsys) -> None:
    out = _extract(tmp_path, monkeypatch, capsys)
    assert out.splitlines() == [EXTRACT_LINE, COLOC_LINE, SIDE_CHECK_LINE]
    assert (tmp_path / "tutorial.tether").is_file()


def _step(page: str, number: int) -> str:
    """The text of the page's step ``number``, from its heading to the next one."""
    start = page.index(f"\n## {number}. ")
    return page[start : page.index("\n## ", start + 1)]


def _keep_the_viewers_from_drawing(monkeypatch) -> None:
    """Build each movie viewer with a canvas that draws nothing, for a test that shows the window.

    With the offscreen platform under Xvfb, the Linux leg of CI, the first draw of a shown
    canvas ends in ``GL_INVALID_VALUE``. The viewer is still in the window and takes its focus.
    """
    from tether.gui.movie_panel import NapariMoviePanel

    build = NapariMoviePanel.__init__

    def build_and_stop(self, *args, **kwargs) -> None:
        build(self, *args, **kwargs)
        self.stop_drawing()

    monkeypatch.setattr(NapariMoviePanel, "__init__", build_and_stop)


def _dismiss_as_the_page_says(qtbot, shell, *, warned: bool) -> None:
    """Click **Dismiss** for a missing movie panel, the one warning of step 4 (#1312, #2503)."""
    from pyqtgraph.Qt import QtCore

    # The window is never shown headless, so "shown" is read as "not hidden".
    button = shell.messages.dismiss_button
    assert button.isHidden() is not warned
    if warned:
        qtbot.mouseClick(button, QtCore.Qt.MouseButton.LeftButton)
        assert shell.messages.sticky is None
        assert button.isHidden()


def _extract_in_the_application(qtbot, shell, folder: Path, monkeypatch) -> None:
    """Do step 3 on the extraction page: its buttons are clicked, its two file dialogs answered."""
    from pyqtgraph.Qt import QtCore, QtWidgets

    import tether.gui.shell as shell_module

    step = _step(_page(), 3)
    shell.set_section("prepare")
    section = shell.extraction
    no_panel = shell_module._movie_panel_unavailable()
    if no_panel:
        # A napari viewer ends the process on macOS offscreen, so the page is told that it has
        # none, as on a computer without OpenGL. The counts and the lines do not need it.
        def no_viewer():
            raise RuntimeError(no_panel)

        monkeypatch.setattr(section, "_panel_factory", no_viewer)
    left = QtCore.Qt.MouseButton.LeftButton

    # Choose the movie.
    monkeypatch.setattr(
        QtWidgets.QFileDialog,
        "getOpenFileName",
        lambda *_args, **_kwargs: (str(folder / "tutorial_movie.tif"), ""),
    )
    choose = [
        b for b in section.widget.findChildren(QtWidgets.QPushButton) if b.text() == "Choose…"
    ]
    qtbot.mouseClick(choose[0], left)
    qtbot.waitUntil(lambda: "frames" in section.summary_label.text(), timeout=30_000)
    assert section.summary_label.text() == SUMMARY_LINE
    assert f"`{SUMMARY_LINE}`" in step
    section.condition_combo.setCurrentText("Tutorial")
    assert "In **Condition**, type `Tutorial`." in step

    # Preview the extraction.
    qtbot.mouseClick(section.preview_button, left)
    qtbot.waitUntil(lambda: not section.busy, timeout=60_000)
    assert shell.window.statusBar().currentMessage() == PREVIEW_LINE
    table = section.stage_table
    assert {table.item(row, 1).text() for row in range(table.rowCount())} == {"ok"}
    counts = [(name, count) for name, count, _meaning in section.result_lines]
    assert counts == [
        ("Donor spots", "3"),
        ("Acceptor spots", "3"),
        ("Control-point pairs", "3"),
        ("Molecules, partner-in-both (in use)", "3"),
        ("Molecules, donor-anchored (not in use)", "3"),
    ]
    for name, count in counts[:3]:
        assert f"- **{name}**: {count}." in step, name
    assert "- **Molecules**: 3 on both lines." in step

    # Write the project.
    monkeypatch.setattr(
        QtWidgets.QFileDialog,
        "getSaveFileName",
        lambda *_args, **_kwargs: (str(folder / "tutorial.tether"), ""),
    )
    qtbot.mouseClick(section.extract_button, left)
    qtbot.waitUntil(lambda: not section.busy, timeout=60_000)
    assert section.result_label.text().startswith(RESULT_START)
    assert section.registration_label.text() == REGISTRATION_LINE
    assert section.donor_side_label.text().startswith(DONOR_SIDE_LINE)
    assert "Next check: " in section.donor_side_label.text()
    assert "**Next check**" in step
    for line in (PREVIEW_LINE, RESULT_START, REGISTRATION_LINE, DONOR_SIDE_LINE):
        assert f"```text\n{line}\n```" in step, line
    assert (folder / "tutorial.tether").is_file()
    assert shell.messages.sticky is None  # no frame time is a normal result (#2503)


def test_step_4_tells_what_to_do_with_the_warnings() -> None:
    """Step 4 names the **Dismiss** action and the reason of a missing movie panel (#1312)."""
    step = _step(_page(), 4)
    assert "`movie panel unavailable:`" in step
    assert "**Dismiss**" in step
    assert "**View → Messages**" in step
    assert "step 5" in step


def test_step_5_shows_the_movie_panel_and_the_way_back() -> None:
    """Step 5 takes the learner from a trace to its spot and from a spot to its trace (#604)."""
    step = _step(_page(), 5)
    assert "**Movie** panel" in step
    assert "Press **Enter**." in step
    assert "click inside the ring of another green dot" in step
    assert "skip the movie part of step 5" in _step(_page(), 4)


def test_step_5_starts_with_a_key_and_asks_for_no_click_before_it() -> None:
    """The keys act as soon as the project is open, so no click comes first (#2531)."""
    step = _step(_page(), 5)
    before_the_first_key = step[: step.index("Press ")]
    assert not re.search(r"\bclick", before_the_first_key, re.IGNORECASE)
    assert re.findall(r"^1\. (.*)$", step, re.M)[0].startswith("Press the **Right arrow**")


@pytest.mark.gui
@_needs_qt
@pytest.mark.parametrize("dismissed", [True, False], ids=["after Dismiss", "without Dismiss"])
def test_the_first_key_of_step_5_goes_to_the_next_molecule(
    qtbot, tmp_path, monkeypatch, dismissed
) -> None:
    """In a shown window, **Open in Curate** and then **Right arrow** go to ``mol-1`` (#2531).

    The key goes to the control that has the focus, as it does for a reader. The window is
    asked for that control, because on macOS offscreen the application has none.
    """
    from pyqtgraph.Qt import QtCore

    from tether.gui.app import create_shell
    from tether.gui.messages import Level

    shutil.copyfile(MOVIE, tmp_path / "tutorial_movie.tif")
    monkeypatch.chdir(tmp_path)
    _keep_the_viewers_from_drawing(monkeypatch)
    left = QtCore.Qt.MouseButton.LeftButton

    _app, shell = create_shell([])
    qtbot.addWidget(shell.window)
    try:
        with qtbot.waitExposed(shell.window):
            shell.show()
        _extract_in_the_application(qtbot, shell, tmp_path, monkeypatch)
        qtbot.mouseClick(shell.extraction.open_button, left)
        assert shell.section == "curate"
        assert shell.molecule_list.currentRow() == 0
        # The ranker's line comes from a worker, so it is there before the key gives its own.
        status = shell.window.statusBar()
        qtbot.waitUntil(lambda: status.currentMessage().startswith(RANKER_START), timeout=30_000)

        if shell.messages.sticky is None:  # the window has a movie panel
            shell.messages.post("a warning that this test holds", Level.WARNING)
        button = shell.messages.dismiss_button
        assert button.isVisible()
        if dismissed:
            focused = shell.window.focusWidget()
            qtbot.mouseClick(button, left)
            assert button.isHidden()
            assert shell.window.focusWidget() is focused  # not the section bar (#2504)
        assert (shell.messages.sticky is None) is dismissed

        qtbot.keyClick(shell.window.focusWidget(), QtCore.Qt.Key.Key_Right)
        assert shell.molecule_list.currentRow() == 1
        assert status.currentMessage() == BROWSE_LINE
    finally:
        shell.close()


@pytest.mark.gui
@_needs_qt
def test_unavailable_movie_panel_warning_is_dismissed_before_step_5(
    qtbot, tmp_path, monkeypatch, capsys
) -> None:
    """Without a movie panel, the opening line gives the reason and is held until dismissed.

    The shell takes this branch only where no OpenGL context exists (macOS offscreen), so the
    reason is forced here and every platform runs it (#1312).
    """
    from pyqtgraph.Qt import QtCore

    import tether.gui.shell as shell_module
    from tether.gui.app import create_shell

    _extract(tmp_path, monkeypatch, capsys)
    reason = "no OpenGL context in this test"
    monkeypatch.setattr(shell_module, "_movie_panel_unavailable", lambda: reason)

    _app, shell = create_shell(["tutorial.tether"])
    qtbot.addWidget(shell.window)
    status = shell.window.statusBar()
    try:
        lst = shell.molecule_list
        warned = f"{OPEN_LINE}; movie panel unavailable: {reason}"
        assert status.currentMessage() == warned

        # Step 5's line replaces the warning, which stays held until Dismiss (#1925).
        qtbot.keyClick(lst, QtCore.Qt.Key.Key_Right)
        assert status.currentMessage() == BROWSE_LINE
        assert shell.messages.sticky.text == warned
        qtbot.keyClick(lst, QtCore.Qt.Key.Key_Left)

        _dismiss_as_the_page_says(qtbot, shell, warned=True)
        qtbot.keyClick(lst, QtCore.Qt.Key.Key_Right)
        assert status.currentMessage() == BROWSE_LINE
    finally:
        shell.close()


@pytest.mark.gui
@_needs_qt
def test_shell_steps_print_the_lines_the_page_quotes(qtbot, tmp_path, monkeypatch) -> None:
    import numpy as np
    from pyqtgraph.Qt import QtCore

    import tether.gui.shell as shell_module
    from tether.gui.app import create_shell

    shutil.copyfile(MOVIE, tmp_path / "tutorial_movie.tif")
    monkeypatch.chdir(tmp_path)
    page = _page()

    # Step 7's fit runs in the tMAVEN sidecar, which this tier does not have. Everything
    # around it is real: the shell builds its idealizer through the seam it uses for a
    # project, the dialog starts the service command, and only the sidecar's probe and
    # runner are stubs. The runner holds the first fit open until the test has read the
    # first line, and its ELBO is largest at two states, as the real fit's is.
    from tether.idealize import IdealizationResult, StateModel, read_smd
    from tether.idealize.supervisor import ProbeResult
    from tether.services import idealize as service

    release = threading.Event()
    asked: list[list[str]] = []

    def stub_runner(smd_path, *, nstates, model_type="vbconhmm", **_kwargs):
        assert release.wait(10), "the test never released the stub fit"
        smd = read_smd(smd_path)
        asked.append(list(smd.molecule_keys))
        means = np.linspace(0.25, 0.75, nstates)
        model = StateModel(
            model_type=model_type,
            nstates=nstates,
            means=means,
            variances=np.full(nstates, 0.01),
            tmatrix=np.eye(nstates),
            norm_tmatrix=np.eye(nstates),
            elbo=-abs(nstates - 2.0),
            dtype="FRET",
            idealized=np.full((smd.n_molecules, smd.n_frames), means[-1]),
            ran=np.arange(smd.n_molecules, dtype="int64"),
        )
        return IdealizationResult(
            model=model,
            state_paths={},
            dwells=[],
            model_path=Path(smd_path),
            status={"ok": True},
            molecule_keys=smd.molecule_keys,
        )

    monkeypatch.setattr(service, "sidecar_problem", lambda *_args: None)
    monkeypatch.setattr(service, "_probe", lambda _supervision: ProbeResult(True, "stub"))
    monkeypatch.setattr(service, "_runner", stub_runner)

    # Step 1: the application starts with no project.
    _app, shell = create_shell([])
    qtbot.addWidget(shell.window)
    status = shell.window.statusBar()
    try:
        _extract_in_the_application(qtbot, shell, tmp_path, monkeypatch)

        # Step 4: open the project.
        open_button = shell.extraction.open_button
        assert open_button.text().replace("&", "") == "Open in Curate"
        assert "click **Open in Curate**" in _step(page, 4)
        qtbot.mouseClick(open_button, QtCore.Qt.MouseButton.LeftButton)
        assert shell.section == "curate"
        # The page quotes what a display shows. Without OpenGL (macOS offscreen in CI) the
        # shell builds no movie panel and says why at the end of the same line (#356).
        no_panel = shell_module._movie_panel_unavailable()
        tail = f"; movie panel unavailable: {no_panel}" if no_panel else ""
        assert OPEN_LINE + tail in [message.text for message in shell.messages.history]
        # The ranker's line replaces the opening line, as the page says.
        qtbot.waitUntil(lambda: status.currentMessage().startswith(RANKER_START), timeout=30_000)
        assert "the ranker has no model" in _step(page, 4)
        # The missing frame time is no warning (#2503); a missing movie panel is one.
        _dismiss_as_the_page_says(qtbot, shell, warned=bool(no_panel))
        # Each row names the molecule, then its state (#630), as the page says.
        lst = shell.molecule_list
        assert [lst.item(i).text() for i in range(lst.count())] == [
            f"mol-{i} · Undecided" for i in range(3)
        ]
        assert "The **Decision** column shows the state of each molecule, `Undecided`" in page
        assert lst.currentRow() == 0

        def press(key: QtCore.Qt.Key) -> str:
            qtbot.keyClick(lst, key)
            return status.currentMessage()

        # Step 5's quoted line.
        assert press(QtCore.Qt.Key.Key_Right) == BROWSE_LINE
        # Step 5's movie part (#604): Enter jumps to mol-1's spot, and a click inside the
        # ring of another donor spot selects that molecule. Where the shell built no movie
        # panel, step 4 tells the learner to skip it.
        if not no_panel:
            assert press(QtCore.Qt.Key.Key_Return) == JUMP_LINE
            navigator = shell.roundtrip
            assert navigator is not None
            x, y = navigator.index.site(2).donor_xy
            assert navigator.handle_spot_click((float(y), float(x))) == 2
            assert lst.currentRow() == 2
            assert status.currentMessage() == "Molecule mol-2 (3/3)"
            press(QtCore.Qt.Key.Key_Left)
        # Then back to mol-0, as step 6 says.
        press(QtCore.Qt.Key.Key_Left)
        assert lst.currentRow() == 0

        # Step 6, in the page's order: reject mol-0, then accept mol-1 and mol-2. Each
        # decision shows the next molecule by itself (#631), so no arrow key is pressed.
        assert press(QtCore.Qt.Key.Key_Backspace) == REJECT_LINE
        assert press(QtCore.Qt.Key.Key_Space) == ACCEPT_LINES[0]
        assert press(QtCore.Qt.Key.Key_Space) == ACCEPT_LINES[1]
        assert lst.currentRow() == 2

        # Step 7: I opens the dialog; its defaults fit the two accepted molecules.
        qtbot.keyClick(lst, QtCore.Qt.Key.Key_I)
        dialog = shell.idealize_dialog
        assert dialog is not None and dialog.dialog.isVisible()
        assert dialog.dialog.windowTitle() == "Idealize project"
        assert "**Idealize project**" in page
        assert dialog.choice() == _project_fit()
        assert "Accepted molecules (2)" in page
        dialog.ok_button.click()
        assert status.currentMessage() == IDEALIZING_LINE
        release.set()
        qtbot.waitUntil(lambda: not shell.is_idealizing, timeout=10_000)
        assert status.currentMessage() == IDEALIZED_LINE
        assert asked == [list(ACCEPTED_IDS)] * 4  # one fit for each state count, 1 to 4
        assert len(shell.trace_dock.idealized_path) == N_FRAMES  # drawn on the dock

        # Step 8: the population histogram leaves the rejected molecule out. The page's
        # steps: open Analyze, keep the first plot, and add All molecules (#374).
        shell.set_section("analyze")
        section = shell.analysis_section
        assert section.plot_combo.currentText() == "FRET-efficiency histogram"
        assert section.add_button.text() == "Add selection"
        section.add_menu.aboutToShow.emit()
        everything = section.add_menu.actions()[0]
        assert everything.text() == "All molecules"
        everything.trigger()
        assert status.currentMessage() == HISTOGRAM_LINE
        assert section.figure is not None
        assert section.outcome.results[0][1].n_samples == 48

        # Step 9: File -> Export -> Molecule table (CSV)…, in the open project (#621).
        assert "**File → Export → Molecule table (CSV)…**" in page
        table = next(a for a in shell.export_menu.actions() if a.text() == "Molecule &table (CSV)…")
        table.trigger()
        dialog = shell.export_dialog
        assert dialog is not None and dialog.dialog.isVisible()
        assert Path(dialog.destination.text()) == tmp_path / "tutorial.csv"
        assert dialog.include_rejected.text() == "Include rejected molecules"
        assert "Clear **Include rejected molecules**" in page
        dialog.include_rejected.setChecked(False)
        assert dialog.ok_button.text() == "Export"
        dialog.ok_button.click()
        qtbot.waitUntil(lambda: not shell.is_idealizing, timeout=10_000)
        assert status.currentMessage() == EXPORT_LINE
    finally:
        shell.close()

    for line in (BROWSE_LINE, HISTOGRAM_LINE, REJECT_LINE, *ACCEPT_LINES, EXPORT_LINE):
        assert f"```text\n{line}\n```" in page, line
    assert f"```text\n{JUMP_LINE}\n```" in _step(page, 5)
    for line in (IDEALIZING_LINE, IDEALIZED_LINE):
        assert f"```text\n{line}\n```" in page, line

    # Step 9 ends in the application: no Python prompt is left on the page (#621).
    assert ">>>" not in page
    with (tmp_path / "tutorial.csv").open(newline="", encoding="utf-8") as handle:
        labels = [row["curation_label"] for row in csv.DictReader(handle)]
    assert labels == ["accept", "accept"]
    assert (tmp_path / "tutorial.csv.provenance.json").is_file()
