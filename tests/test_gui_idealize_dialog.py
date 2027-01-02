# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The "Idealize project…" dialog: **Locate…** (#2148), Enter (#2141), a refit's texts (#2348).

The tests of **Locate…** check which Python it takes, and what it says. Those of a refit
check what the dialog and the status line say about the molecules it left out. The next group
checks the three choices of a project with several conditions (#2223): what the dialog shows
before a fit of each condition, and what it says after one. The tests at the end check that the
dialog shows its texts whole, also in a larger font (#2439) and after the user changes its size
(#2524), and that each theme shows the check boxes in the list of conditions (#2520).

The interpreters here are fake files, and no process starts. ``sys.executable`` is replaced,
so that a test states which environment Tether runs in.
"""

from __future__ import annotations

import dataclasses
import importlib.util
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("h5py")

from test_gui_theme_controls import (  # noqa: E402
    DISABLED_FLOOR,
    ENABLED_FLOOR,
    _edge_contrast,
    _place,
)
from test_services_condition_fits import A, B, C, D, store  # noqa: E402, F401 - a fixture
from test_shell_idealize_project import _wait_for_the_fit, shell  # noqa: E402, F401 - a fixture
from tether.gui import screens, theme  # noqa: E402
from tether.gui.env_path import env_interpreter  # noqa: E402
from tether.gui.idealize_project import check_sidecar  # noqa: E402

_HAS_QT = all(importlib.util.find_spec(m) is not None for m in ("pyqtgraph", "PySide6"))
_needs_qt = pytest.mark.skipif(not _HAS_QT, reason="pyqtgraph/PySide6 not installed")


def _base_python(folder: Path) -> Path:
    """A fake base Python that environments can share."""
    base = env_interpreter(folder)
    base.parent.mkdir(parents=True)
    base.write_text("#!/bin/sh\n", encoding="utf-8")
    base.chmod(0o755)
    return base


def _hard_linked(folder: Path, base: Path) -> Path:
    """An environment whose Python is a hard link, as conda shares a file between two."""
    python = env_interpreter(folder)
    python.parent.mkdir(parents=True)
    os.link(base, python)
    return python


def _virtual(folder: Path, base: Path) -> Path:
    """A virtual environment whose Python is a link to *base*.

    The link is symbolic, as ``venv`` makes it. On Windows that needs a privilege, so it is a
    hard link there.
    """
    python = env_interpreter(folder)
    python.parent.mkdir(parents=True)
    if os.name == "nt":
        os.link(base, python)
    else:
        python.symlink_to(base)
    (folder / "pyvenv.cfg").write_text(f"home = {base.parent}\n", encoding="utf-8")
    return python


@pytest.mark.parametrize("make", [_hard_linked, _virtual])
def test_an_environment_that_shares_the_base_python_is_accepted(
    tmp_path, monkeypatch, make
) -> None:
    """Two environments can link to one base Python: only Tether's own is refused."""
    base = _base_python(tmp_path / "base")
    own = make(tmp_path / "tether", base)
    sidecar = make(tmp_path / "sidecar", base)
    monkeypatch.setattr(sys, "executable", str(own))
    assert os.path.samefile(sidecar, own)

    assert check_sidecar(sidecar) == (sidecar, None)
    assert check_sidecar(tmp_path / "sidecar") == (sidecar, None)
    refused, reason = check_sidecar(own)
    assert refused is None and reason.startswith("That is the Python Tether itself runs in.")


def test_tethers_own_python_is_refused_under_another_name(tmp_path, monkeypatch) -> None:
    """A second name in the environment, or a link from elsewhere, is still Tether's Python."""
    own = _base_python(tmp_path / "tether")
    monkeypatch.setattr(sys, "executable", str(own))
    beside = own.with_name(f"python3{own.suffix}")
    os.link(own, beside)
    names = [beside]
    if os.name != "nt":  # a symbolic link needs a privilege on Windows
        elsewhere = tmp_path / "python"
        elsewhere.symlink_to(own)
        names.append(elsewhere)

    for path in names:
        refused, reason = check_sidecar(path)
        assert refused is None and reason.startswith("That is the Python Tether itself runs in.")


@pytest.mark.gui
@_needs_qt
def test_the_dialog_shows_why_it_refuses_a_chosen_file(qtbot, tmp_path, monkeypatch) -> None:
    """The reason is on screen after **Locate…** refuses a file, not only set on its label."""
    from pyqtgraph.Qt import QtWidgets

    from tether.gui.idealize_project import FitFacts, IdealizeProjectDialog

    facts = FitFacts(conditions=(), accepted={None: 2}, models={}, sidecar_problem="none found")
    dialog = IdealizeProjectDialog(facts)
    qtbot.addWidget(dialog.dialog)
    with qtbot.waitExposed(dialog.dialog):
        dialog.dialog.show()
    label = dialog.dialog.findChild(QtWidgets.QLabel, "idealize-project-located")
    assert not label.isVisible()  # nothing was chosen yet

    chosen = tmp_path / "notes.txt"
    chosen.write_text("x", encoding="utf-8")
    monkeypatch.setattr(
        QtWidgets.QFileDialog, "getOpenFileName", lambda *_args, **_kwargs: (str(chosen), "")
    )
    dialog.locate_button.click()

    assert label.isVisible()
    assert label.text() == (
        "Not used: notes.txt is not a Python interpreter. Choose the python file of the sidecar "
        "environment."
    )
    assert not dialog.ok_button.isEnabled()


# --- Enter in the dialog (#2141) ------------------------------------------------------


def _open(qtbot, monkeypatch, *, accepted=2, problem=None, chosen=None):
    """Show the dialog in an active window; return it and the list of what ran."""
    from pyqtgraph.Qt import QtWidgets

    from tether.gui import idealize_project

    ran: list[str] = []
    monkeypatch.setattr(
        QtWidgets.QFileDialog,
        "getOpenFileName",
        lambda *_args, **_kwargs: (ran.append("file window"), ("", ""))[1],
    )
    monkeypatch.setattr(idealize_project, "_sidecar_problem", lambda _python: None)

    def run(fit) -> None:
        ran.append("fit")
        progress = idealize_project.FitProgress(fit)
        dialog.start_running(progress, lambda: ran.append("cancel"))

    facts = idealize_project.FitFacts(
        conditions=("A", "B"), accepted={None: accepted}, models={}, sidecar_problem=problem
    )
    dialog = idealize_project.IdealizeProjectDialog(facts, sidecar_python=chosen, on_run=run)
    qtbot.addWidget(dialog.dialog)
    with qtbot.waitActive(dialog.dialog):
        dialog.dialog.show()
        dialog.dialog.activateWindow()
    return dialog, ran


def _enter(*, held: bool = False) -> None:
    """Press Enter on the widget that has the focus; ``held`` sends a repeat of the key."""
    from pyqtgraph.Qt import QtCore, QtGui, QtWidgets

    press = QtGui.QKeyEvent(
        QtCore.QEvent.Type.KeyPress,
        int(QtCore.Qt.Key.Key_Return),
        QtCore.Qt.KeyboardModifier.NoModifier,
        "\r",
        held,
    )
    QtWidgets.QApplication.sendEvent(QtWidgets.QApplication.focusWidget(), press)


@pytest.mark.gui
@_needs_qt
@pytest.mark.parametrize("chosen", [None, Path("sidecar") / "python"])
@pytest.mark.parametrize("kind", [None, "QCheckBox", "QSpinBox"])
def test_enter_starts_the_fit_once(qtbot, monkeypatch, chosen, kind) -> None:
    """From the focus it opens with, and from a field; with **Locate…** in view and without."""
    from pyqtgraph.Qt import QtWidgets

    dialog, ran = _open(qtbot, monkeypatch, chosen=chosen)
    assert dialog.ok_button.isEnabled()
    assert dialog.locate_button.isVisible() is (chosen is not None)
    if kind is not None:
        field = dialog.dialog.findChildren(getattr(QtWidgets, kind))[0]
        field.setEnabled(True)  # the state count is off while it is automatic
        field.setFocus()

    _enter()
    assert ran == ["fit"]
    assert dialog.running

    # The key held on, or pressed again, does not press **Cancel** of the fit it started.
    _enter(held=True)
    _enter()
    assert ran == ["fit"]
    assert dialog.dialog.isVisible()
    dialog.show_cancelled(())  # stops the timer of the running fit


@pytest.mark.gui
@_needs_qt
@pytest.mark.parametrize("why", [{"accepted": 0}, {"problem": "none found"}])
def test_enter_does_nothing_when_the_fit_cannot_start(qtbot, monkeypatch, why) -> None:
    dialog, ran = _open(qtbot, monkeypatch, **why)
    assert not dialog.ok_button.isEnabled()

    _enter()

    assert ran == []
    assert dialog.dialog.isVisible()


@pytest.mark.gui
@_needs_qt
def test_enter_on_a_focused_button_still_presses_it(qtbot, monkeypatch) -> None:
    dialog, ran = _open(qtbot, monkeypatch, problem="none found")
    dialog.locate_button.setFocus()

    _enter()

    assert ran == ["file window"]


# --- what a refit says about the molecules it left out (#2348) ---------------------------


def _refitted(*, rows: int, stale: int, fitted: int):
    """What the dialog and the status line say of a refit that put *fitted* of *rows* back."""
    import numpy as np

    from tether.gui.idealize_project import (
        ProjectFit,
        fit_summary,
        outcome_message,
        skipped_molecules,
    )
    from tether.project.idealize import StoredIdealization
    from tether.services.idealize import IdealizeResult, ModelRefit

    ids = [f"m{i}" for i in range(fitted)]
    paths = np.zeros((fitted, 4))
    model = StoredIdealization(
        model_name="vbconhmm",
        model_type="vbconhmm",
        nstates=2,
        means=np.array([0.3, 0.7]),
        variances=None,
        tmatrix=None,
        norm_tmatrix=None,
        elbo=None,
        idealized=paths,
        state_paths=paths.astype("int64"),
        molecule_keys=ids,
        molecule_ids=ids,
        input_hashes=ids,
        intensity_quantity="corrected",
        nstates_selected_by="fixed",
        elbo_by_nstates=None,
        app_version="0",
        created_utc="",
    )
    fit = ProjectFit(stale_only=True)
    refit = ModelRefit("vbconhmm", n_rows=rows, n_stale=stale, refit=model)
    result = IdealizeResult(Path("p.tether"), refits=(refit,))
    skipped = skipped_molecules(None, fit, result, ids)  # a refit does not read the project
    return fit_summary(fit, result, skipped), outcome_message(fit, result)


@pytest.mark.parametrize(
    ("stale", "before"),
    [(1, "1 was stale before the refit"), (2, "2 were stale before the refit")],
)
def test_a_refit_does_not_count_a_skipped_molecule_as_refitted(stale, before) -> None:
    summary, status = _refitted(rows=3, stale=stale, fitted=2)
    assert summary == (
        f"Refitted 2 molecules with consensus VB-HMM; {before}. Model vbconhmm: 2 states.\n"
        "Skipped: 1 moved by a new trace generation."
    )
    assert status == (
        "Refitted the vbconhmm model (consensus VB-HMM): 2 states, 2 molecules fitted; "
        f"{before}, 1 skipped"
    )


def test_a_refit_of_every_molecule_says_how_many_of_them_were_stale() -> None:
    summary, status = _refitted(rows=3, stale=1, fitted=3)
    assert summary == (
        "Refitted 3 molecules with consensus VB-HMM, 1 of them stale. Model vbconhmm: "
        "2 states.\nSkipped: none."
    )
    assert status.endswith("2 states, 3 molecules fitted, 1 of them stale")


# --- a fit by condition (#2223) ----------------------------------------------------------

SHARED, ONE, EACH = range(3)
KEEP, REPLACE = "keep_both", "replace"
#: The columns of the table before a run, and of the table after it.
CONDITION, ELIGIBLE, REJECTED, UNDECIDED, NAME = range(5)
STATE, FITTED, STATES, MODEL = range(1, 5)


def _project(store):  # noqa: F811 - the fixture's value
    from tether.project.core import Project

    return Project.open(store.path)


def _dialog(qtbot, store, *, mode=EACH, plan=None, problem=None):  # noqa: F811
    """The dialog of the store, with no window; return it and the fits that **Run** started."""
    from tether.gui.idealize_project import (
        IdealizeProjectDialog,
        condition_plan,
        read_fit_facts,
        read_origins,
    )

    project = _project(store)
    facts = dataclasses.replace(read_fit_facts(project), sidecar_problem=problem)
    ran: list = []
    dialog = IdealizeProjectDialog(
        facts,
        origins=read_origins(project),
        read_plan=plan or (lambda fit: condition_plan(project, fit)),
        on_run=ran.append,
    )
    qtbot.addWidget(dialog.dialog)
    _molecules(dialog).setCurrentIndex(mode)
    return dialog, ran


def _molecules(dialog):
    from pyqtgraph.Qt import QtWidgets

    return dialog.dialog.findChild(QtWidgets.QComboBox, "idealize-project-molecules")


def _cells(table) -> list[list[str]]:
    return [
        [
            item.text()
            if (item := table.item(row, column))
            else table.cellWidget(row, column).text()
            for column in range(table.columnCount())
        ]
        for row in range(table.rowCount())
    ]


def _check(dialog, row: int, on: bool) -> None:
    from pyqtgraph.Qt import QtCore

    state = QtCore.Qt.CheckState.Checked if on else QtCore.Qt.CheckState.Unchecked
    dialog.conditions_table.item(row, CONDITION).setCheckState(state)


def _type(edit, text: str) -> None:
    """Replace the name in *edit* as a user does, with keys."""
    from pyqtgraph.Qt import QtTest

    edit.selectAll()
    if text:
        QtTest.QTest.keyClicks(edit, text)
    else:
        QtTest.QTest.keyClick(edit, _key("Key_Delete"))


def _key(name: str):
    from pyqtgraph.Qt import QtCore

    return getattr(QtCore.Qt.Key, name)


def _name(dialog, row: int):
    return dialog.conditions_table.cellWidget(row, NAME)


def _answers(dialog) -> dict:
    from pyqtgraph.Qt import QtWidgets

    buttons = {b.text(): b for b in dialog.dialog.findChildren(QtWidgets.QRadioButton)}
    return {KEEP: buttons["Keep both"], REPLACE: buttons["Replace existing condition fits"]}


def _fit(store, **choices):  # noqa: F811
    """Run a fit with no window, on the project's own lock."""
    from tether.gui.idealize_project import ProjectFit, fit_project

    options = {key: choices.pop(key) for key in ("cancel", "progress") if key in choices}
    project = _project(store)
    project.acquire_lock()
    try:
        return fit_project(project, ProjectFit(**choices), **options)
    finally:
        project.release_lock()


@pytest.mark.gui
@_needs_qt
def test_a_project_with_several_conditions_has_three_choices(qtbot, store) -> None:  # noqa: F811
    from tether.gui.idealize_project import FitFacts, IdealizeProjectDialog, ProjectFit

    dialog, _ran = _dialog(qtbot, store, mode=SHARED)
    box = _molecules(dialog)
    assert [box.itemText(i) for i in range(box.count())] == [
        "All conditions, one shared model (6 accepted)",
        "One condition",
        "Fit each condition separately",
    ]
    assert dialog.choice() == ProjectFit()  # the shared model, as before
    box.setCurrentIndex(ONE)
    assert dialog.choice() == ProjectFit(condition=A, model_names=("WT_vbconhmm",))
    box.setCurrentIndex(EACH)
    assert dialog.choice() == ProjectFit(
        conditions=(A, B, C), model_names=("WT_vbconhmm", "M-1_vbconhmm", "C_vbconhmm")
    )

    facts = FitFacts(conditions=(), accepted={None: 2}, models={}, sidecar_problem=None)
    single = IdealizeProjectDialog(facts, read_plan=lambda _fit: None)
    qtbot.addWidget(single.dialog)
    assert _molecules(single).count() == 1


@pytest.mark.gui
@_needs_qt
def test_the_table_shows_the_plan_and_follows_the_curation(qtbot, store) -> None:  # noqa: F811
    from pyqtgraph.Qt import QtCore, QtWidgets

    from test_cli_idealize import _edit

    dialog, _ran = _dialog(qtbot, store)
    table = dialog.conditions_table
    assert _cells(table) == [
        ["WT", "2", "0", "1", "WT_vbconhmm"],
        ["M 1", "2", "0", "0", "M-1_vbconhmm"],
        ["C", "1", "0", "0", "C_vbconhmm"],
        ["D", "0", "1", "0", ""],
    ]
    # D has only a rejected molecule: it is off, and says why.
    assert not table.item(3, CONDITION).flags() & QtCore.Qt.ItemFlag.ItemIsEnabled
    assert table.item(3, CONDITION).checkState() == QtCore.Qt.CheckState.Unchecked
    assert _name(dialog, 3).placeholderText() == "Off: no molecule to fit"
    notes = dialog.dialog.findChild(QtWidgets.QLabel, "idealize-project-condition-notes")
    assert notes.text() == "1 molecule has no condition, so no condition fit takes it."

    # The curation goes on behind the dialog. What the user chose and typed stays.
    _check(dialog, 1, False)
    _type(_name(dialog, 0), "mine")
    _edit(store.path, curation_label=[1, 1, 1, 1, 1, 1, 1, 1])
    dialog.set_curation({None: 8}, {}, {})
    assert _cells(table)[0] == ["WT", "3", "0", "0", "mine"]
    assert _cells(table)[3] == ["D", "1", "0", "0", "D_vbconhmm"]
    assert dialog.choice().conditions == (A, C, D)
    assert dialog.choice().model_names == ("mine", "C_vbconhmm", "D_vbconhmm")
    # Another method gives other names, but not in place of the typed one.
    dialog.dialog.findChildren(QtWidgets.QComboBox)[0].setCurrentIndex(1)
    assert dialog.choice().model_names == ("mine", "C_ebhmm", "D_ebhmm")


@pytest.mark.gui
@_needs_qt
def test_run_is_off_for_names_that_cannot_be_used(qtbot, store) -> None:  # noqa: F811
    dialog, ran = _dialog(qtbot, store)
    first = _name(dialog, 0)

    _type(first, "C_vbconhmm")
    assert dialog.reason == (
        "WT and C have the same model name, C_vbconhmm. Give each one a name of its own."
    )
    assert not dialog.ok_button.isEnabled()
    _type(first, "")
    assert dialog.reason == "Give a name for the model of WT."
    assert not dialog.ok_button.isEnabled()

    # The service judges the other names, once the typing rests, or when Run is pressed.
    _type(first, "a/b")
    dialog.ok_button.click()
    assert "'a/b' is not allowed" in dialog.reason
    assert not dialog.ok_button.isEnabled() and ran == []
    _type(first, "fine")
    assert dialog.reason == "" and dialog.ok_button.isEnabled()

    for row in range(3):
        _check(dialog, row, False)
    assert dialog.reason == "Select at least one condition."
    assert not dialog.ok_button.isEnabled()


@pytest.mark.gui
@_needs_qt
def test_a_name_in_use_is_asked_about_before_the_run(qtbot, store) -> None:  # noqa: F811
    import h5py

    # A model that records no condition, as a shared fit is.
    _fit(store, nstates=2, condition=C, model_names=("vbconhmm",))
    with h5py.File(store.path, "r+") as f:
        for name in ("condition_id", "condition_label"):
            del f["idealization/vbconhmm"].attrs[name]
    _fit(store, nstates=2, condition=A, model_names=("WT_vbconhmm",))
    dialog, ran = _dialog(qtbot, store, mode=SHARED)
    answers = _answers(dialog)
    assert answers[KEEP].parent().isHidden()  # a shared fit replaces its model, as before
    assert dialog.replaces == "The fit replaces the stored vbconhmm model."

    _molecules(dialog).setCurrentIndex(EACH)
    assert not answers[KEEP].parent().isHidden()
    assert answers[KEEP].isChecked() and answers[REPLACE].isEnabled()
    assert dialog.replaces == (
        "The project already has the model WT_vbconhmm.\nThe new fit is stored as WT_vbconhmm_2."
    )
    assert dialog.choice().on_existing == KEEP
    answers[REPLACE].click()
    assert dialog.replaces == "The project already has the model WT_vbconhmm."
    assert dialog.choice().on_existing == REPLACE and dialog.ok_button.isEnabled()
    # A shared fit, and a refit, have no such choice: the question goes, and comes back.
    _molecules(dialog).setCurrentIndex(SHARED)
    assert answers[KEEP].parent().isHidden()
    assert dialog.replaces == "The fit replaces the stored vbconhmm model."
    _molecules(dialog).setCurrentIndex(EACH)
    dialog._stale_only.setChecked(True)
    assert answers[KEEP].parent().isHidden()
    dialog._stale_only.setChecked(False)
    assert not answers[KEEP].parent().isHidden() and answers[REPLACE].isChecked()

    # A fit of the whole project is never replaced. The answer goes, and another is needed.
    _type(_name(dialog, 0), "vbconhmm")
    dialog.ok_button.click()
    assert ran == [] and not dialog.ok_button.isEnabled()
    assert not answers[REPLACE].isEnabled() and not answers[REPLACE].isChecked()
    assert "vbconhmm cannot be replaced: it records no condition" in dialog.replaces
    assert dialog.reason == "Choose Keep both, or give the new model another name."
    answers[KEEP].click()
    assert dialog.reason == "" and dialog.ok_button.isEnabled()
    dialog.ok_button.click()
    assert [fit.on_existing for fit in ran] == [KEEP]


@pytest.mark.gui
@_needs_qt
def test_enter_right_after_a_name_in_use_asks_first(qtbot, store) -> None:  # noqa: F811
    """**Run** reads the plan again: a conflict that was not on screen stops it once."""
    from pyqtgraph.Qt import QtTest

    _fit(store, nstates=2, condition=A, model_names=("WT_vbconhmm",))
    dialog, ran = _dialog(qtbot, store, mode=ONE)
    dialog._conditions.one.setCurrentIndex(1)  # M 1
    with qtbot.waitActive(dialog.dialog):
        dialog.dialog.show()
        dialog.dialog.activateWindow()
    field = dialog._conditions.one_name
    field.setFocus()
    assert field.text() == "M-1_vbconhmm"
    _type(field, "WT_vbconhmm")
    QtTest.QTest.keyClick(field, _key("Key_Return"))
    assert ran == []
    assert "cannot be replaced: it is a fit of the condition WT" in dialog.replaces
    QtTest.QTest.keyClick(field, _key("Key_Return"))
    (fit,) = ran
    assert (fit.condition, fit.model_names, fit.on_existing) == (B, ("WT_vbconhmm",), KEEP)


@pytest.mark.gui
@_needs_qt
def test_a_plan_that_cannot_be_read_keeps_run_off(qtbot, store) -> None:  # noqa: F811
    def plan(_fit):
        raise OSError("the file is busy")

    dialog, _ran = _dialog(qtbot, store, plan=plan)
    assert dialog.reason == "The conditions cannot be read now: the file is busy."
    assert not dialog.ok_button.isEnabled()


@pytest.mark.gui
@_needs_qt
def test_the_new_controls_have_names_and_let_tab_through(qtbot, store) -> None:  # noqa: F811
    """The ratchet of the dialogs walks this one with no rows (#1937)."""
    from pyqtgraph.Qt import QtTest, QtWidgets

    from test_gui_accessibility_ratchet import _GAPS, _walk

    dialog, _ran = _dialog(qtbot, store)
    with qtbot.waitActive(dialog.dialog):
        dialog.dialog.show()
        dialog.dialog.activateWindow()
    place = "dialog IdealizeProjectDialog"
    found = _walk(dialog.dialog, lambda _widget: place)
    assert {gap: n for gap, n in found.items() if n > _GAPS.get(gap, 0)} == {}

    order = [dialog.conditions_table, *(_name(dialog, row) for row in range(3))]
    order[0].setFocus()
    for field in order[1:]:
        QtTest.QTest.keyClick(QtWidgets.QApplication.focusWidget(), _key("Key_Tab"))
        assert QtWidgets.QApplication.focusWidget() is field
    QtTest.QTest.keyClick(order[-1], _key("Key_Tab"))
    assert QtWidgets.QApplication.focusWidget() not in order


def test_the_progress_names_the_condition_and_the_state_count(store) -> None:  # noqa: F811
    from tether.gui.idealize_project import FitProgress, ProjectFit
    from tether.gui.tasks import ProgressReport

    fit = {"conditions": (A, C)}
    report = ProgressReport()
    progress = FitProgress(ProjectFit(**fit), report)
    seen: list = []
    store.sidecar.before = lambda _c: seen.append((progress.stage, report.count))
    result = _fit(store, progress=progress, **fit)
    assert [one.nstates for one in result.conditions] == [2, 1]
    assert seen[0] == ("Condition 1 of 2: fitting K = 1 of 4", (0, 8))
    assert seen[6] == ("Condition 2 of 2: fitting K = 3 of 4", (6, 8))
    assert progress.stage == "Condition 2 of 2: saving the model…"

    fixed = FitProgress(ProjectFit(nstates=3, **fit))
    store.sidecar.before = lambda _c: seen.append(fixed.stage)
    _fit(store, progress=fixed, nstates=3, on_existing=KEEP, **fit)
    assert seen[-1] == "Condition 2 of 2: fitting K = 3"


def test_a_fit_of_one_condition_ends_as_a_shared_fit_does(store) -> None:  # noqa: F811
    from tether.gui.idealize_project import ProjectFit, outcome_message
    from tether.gui.tasks import CancelToken, TaskCancelled
    from tether.services.base import CommandFailed

    result = _fit(store, condition=B, model_names=("mine",))
    assert store.models() == ["mine"] and store.rows("mine") == [2, 5]
    assert outcome_message(ProjectFit(condition=B), result) == (
        "Idealized one condition with consensus VB-HMM: 3 states, 2 molecules fitted (model mine)"
    )

    def fail(_condition) -> None:
        raise ValueError("no fit")

    store.sidecar.before = fail
    with pytest.raises(CommandFailed, match="no fit"):
        _fit(store, condition=A, model_names=("WT_vbconhmm",))
    token = CancelToken()
    store.sidecar.before = lambda _condition: token.cancel()
    with pytest.raises(TaskCancelled):
        _fit(store, condition=A, model_names=("WT_vbconhmm",), cancel=token)
    assert store.models() == ["mine"]


def _make_stale(store, *rows: int) -> None:  # noqa: F811
    """Move the analysis window of each of *rows*, so each model that holds it is stale."""
    from test_cli_idealize import _edit
    from tether.imaging.extract import read_molecules

    windows = read_molecules(store.path)["analysis_window"].copy()
    for row in rows:
        windows[row][0] += 1
    _edit(store.path, analysis_window=windows)


def test_a_refit_reaches_the_models_of_single_conditions(store) -> None:  # noqa: F811
    from tether.gui.idealize_project import (
        ProjectFit,
        conditions_message,
        fit_refusal,
        fit_summary,
        read_fit_facts,
        read_origins,
    )

    _fit(store, conditions=(A, B, C), nstates=2)
    _make_stale(store, 0)
    refit = ProjectFit(stale_only=True)
    project = _project(store)
    facts = dataclasses.replace(read_fit_facts(project), sidecar_problem=None)
    assert fit_refusal(refit, facts, origins=read_origins(project)) is None
    # One stale model: the summary of a refit, with the name of that model.
    one = _fit(store, stale_only=True)
    assert "Model WT_vbconhmm: 2 states." in fit_summary(refit, one, {})

    _make_stale(store, 0, 2)
    store.sidecar.fitted.clear()
    several = _fit(store, stale_only=True)
    assert store.sidecar.fitted == [(B, 2), (A, 2)]  # by model name; C was not stale
    assert conditions_message(refit, several) == "Refitted 2 models with consensus VB-HMM"
    assert [(c.label, c.model_name, c.n_molecules) for c in several.conditions] == [
        ("M 1", "M-1_vbconhmm", 2),
        ("WT", "WT_vbconhmm", 2),
    ]


def test_a_cancelled_refit_says_which_models_are_saved(store) -> None:  # noqa: F811
    from tether.gui.idealize_project import ProjectFit, conditions_message, conditions_summary
    from tether.gui.tasks import CancelToken

    _fit(store, conditions=(A, B, C), nstates=2)
    _make_stale(store, 0, 2, 3)
    token = CancelToken()
    store.sidecar.before = lambda condition: token.cancel() if condition == B else None
    result = _fit(store, stale_only=True, cancel=token)
    refit = ProjectFit(stale_only=True)
    assert conditions_message(refit, result) == (
        "Idealize project cancelled: saved C_vbconhmm; not saved M-1_vbconhmm (cancelled), "
        "WT_vbconhmm (not started)"
    )
    assert "unchanged" not in conditions_summary(refit, result)


def test_a_lost_lock_ends_a_refit_of_several_models(store) -> None:  # noqa: F811
    _fit(store, conditions=(A, B, C), nstates=2)
    _make_stale(store, 0, 2, 3)
    project = _project(store)

    def lose(condition) -> None:
        if condition == B:
            project.lock_path.unlink()

    store.sidecar.before = lose
    result = _fit(store, stale_only=True)
    assert [one.state for one in result.conditions] == ["saved", "failed", "not started"]
    assert "lock" in result.conditions[1].reason


# --- a fit of each condition in the window (#2223) ----------------------------------------


@pytest.fixture
def window(shell, store, monkeypatch):  # noqa: F811
    """The window with the store open, and its dialog at **Fit each condition separately**."""
    from tether.services import idealize as service

    monkeypatch.setattr(service, "sidecar_problem", lambda *_args: None)
    assert shell.load_project(store.path) is not None
    dialog = shell.show_idealize_dialog()
    _molecules(dialog).setCurrentIndex(EACH)
    return shell, dialog


@pytest.mark.gui
@_needs_qt
def test_a_failed_condition_is_run_again_by_itself(window, store, qtbot) -> None:  # noqa: F811
    shell, dialog = window  # noqa: F811

    def fail(condition) -> None:
        if condition == B:
            raise ValueError("no finite value in molecule 5")

    store.sidecar.before = fail
    dialog.ok_button.click()
    _wait_for_the_fit(shell, qtbot)
    table = dialog.results_table
    assert _cells(table) == [
        ["WT", "saved", "2", "2", "WT_vbconhmm"],
        ["M 1", "failed: no finite value in molecule 5", "", "", ""],
        ["C", "saved", "1", "1", "C_vbconhmm"],
    ]
    assert shell.status_message.startswith(
        "Idealize project ended with a failure: saved WT, C; "
        "not saved M 1 (failed: no finite value in molecule 5)"
    )
    assert "unchanged" not in dialog.summary
    # The States column has each saved model; the selected molecule's path is drawn.
    counts = shell.molecule_view.state_counts
    assert counts[3] is not None and counts[4] is not None and counts[5] is None
    shell.molecule_list.setCurrentRow(3)
    assert shell.trace_dock.idealized_path is not None

    store.sidecar.before = lambda _condition: None
    store.sidecar.fitted.clear()
    assert not dialog.retry_button.isHidden()
    assert dialog.analyze_button.isEnabled()
    table.selectRow(1)
    assert not dialog.analyze_button.isEnabled()  # the failed condition has no model
    dialog.retry_button.click()
    _wait_for_the_fit(shell, qtbot)
    assert {condition for condition, _k in store.sidecar.fitted} == {B}
    assert _cells(table) == [
        ["WT", "saved", "2", "2", "WT_vbconhmm"],
        ["M 1", "saved", "2", "3", "M-1_vbconhmm"],
        ["C", "saved", "1", "1", "C_vbconhmm"],
    ]
    assert dialog.retry_button.isHidden()
    assert store.models() == ["C_vbconhmm", "M-1_vbconhmm", "WT_vbconhmm"]
    assert shell.molecule_view.state_counts[5] is not None

    # Show in Analyze opens the model of the selected row.
    table.selectRow(1)
    dialog.analyze_button.click()
    assert shell.section == "analyze"
    assert shell.analysis_section.model_name == "M-1_vbconhmm"


@pytest.mark.gui
@_needs_qt
def test_a_failed_refit_is_run_again_in_the_same_table(shell, store, qtbot, monkeypatch) -> None:  # noqa: F811
    from tether.services import idealize as service

    monkeypatch.setattr(service, "sidecar_problem", lambda *_args: None)
    _fit(store, conditions=(A, B), nstates=2)
    _make_stale(store, 0, 2)
    assert shell.load_project(store.path) is not None
    dialog = shell.show_idealize_dialog()
    dialog._stale_only.setChecked(True)

    def fail(condition) -> None:
        if condition == A:
            raise ValueError("no fit")

    store.sidecar.before = fail
    dialog.ok_button.click()
    _wait_for_the_fit(shell, qtbot)
    table = dialog.results_table
    assert [row[STATE] for row in _cells(table)] == ["saved", "failed: no fit"]

    store.sidecar.before = lambda _condition: None
    store.sidecar.fitted.clear()
    dialog.retry_button.click()
    _wait_for_the_fit(shell, qtbot)
    assert store.sidecar.fitted == [(A, 2)]
    assert [row[STATE] for row in _cells(table)] == ["saved", "saved"]
    assert dialog.retry_button.isHidden()
    table.selectRow(1)
    assert dialog.analyze_button.isEnabled()


@pytest.mark.gui
@_needs_qt
@pytest.mark.parametrize(
    ("at", "message", "summary"),
    [
        (
            B,
            "Idealize project cancelled: saved WT; not saved M 1 (cancelled), C (not started)",
            "The run was cancelled: saved WT; not saved M 1 (cancelled), C (not started).",
        ),
        (
            A,
            "Idealize project cancelled: the project is unchanged; not saved WT (cancelled), "
            "M 1 (not started), C (not started)",
            "The run was cancelled: not saved WT (cancelled), M 1 (not started), C (not started)."
            "\nThe project is unchanged.",
        ),
    ],
    ids=["one-saved", "none-saved"],
)
def test_a_cancel_says_what_is_saved(window, store, qtbot, at, message, summary) -> None:  # noqa: F811
    shell, dialog = window  # noqa: F811
    store.sidecar.before = lambda condition: shell._tasks.cancel() if condition == at else None
    dialog.ok_button.click()
    _wait_for_the_fit(shell, qtbot)
    assert shell.status_message.startswith(message)
    assert dialog.summary.startswith(summary)
    assert store.models() == (["WT_vbconhmm"] if at == B else [])
    assert dialog.analyze_button.isEnabled() is (at == B)
    assert dialog.retry_button.isHidden()  # a cancelled condition did not fail


@pytest.mark.gui
@_needs_qt
def test_the_open_dialog_reads_nothing_while_a_task_has_the_project(
    window, qtbot, monkeypatch
) -> None:
    """HDF5 refuses a write while the file is open to read (#2340)."""
    shell, dialog = window  # noqa: F811
    monkeypatch.setattr(shell, "_project_in_use", lambda: True)
    _check(dialog, 0, False)
    assert "a background task is running" in dialog.reason
    assert not dialog.ok_button.isEnabled()
    monkeypatch.undo()
    shell._run_queued_readiness_refresh()
    assert dialog.choice().conditions == (B, C)


# --- no text of the dialog is cut (#2439) -------------------------------------------------


@pytest.fixture(params=[1, 1.6], ids=["usual-font", "larger-font"])
def font(request, qapp):
    """The font of the application at its usual size, and larger; it is put back at the end."""
    from pyqtgraph.Qt import QtGui

    before = qapp.font()
    changed = QtGui.QFont(before)
    changed.setPointSizeF(before.pointSizeF() * request.param)
    qapp.setFont(changed)
    yield
    qapp.setFont(before)


def _make_narrow(dialog) -> None:
    dialog.dialog.resize(0, dialog.dialog.height())  # Qt stops at the smallest width


def _assert_whole(dialog, *shown: str) -> None:
    """Each text that wraps is as high as it needs, and one starts with each of *shown*."""
    from pyqtgraph.Qt import QtWidgets

    QtWidgets.QApplication.processEvents()  # the layout can follow in the event loop
    labels = [
        label
        for label in dialog.dialog.findChildren(QtWidgets.QLabel)
        if label.isVisible() and label.wordWrap() and label.text()
    ]
    for start in shown:
        assert any(label.text().startswith(start) for label in labels), start
    heights = {
        label.text(): (label.height(), label.heightForWidth(label.width())) for label in labels
    }
    assert {text: both for text, both in heights.items() if both[0] < both[1]} == {}


def _give_a_reason(dialog, mode: int, on: bool) -> None:
    """Make the choice of *mode* one that cannot start, or one that can again."""
    if mode == SHARED:
        dialog._stale_only.setChecked(on)
    elif mode == ONE:
        dialog._conditions.one.setCurrentIndex(3 if on else 0)  # D has no accepted molecule
    else:
        for row in range(3):
            _check(dialog, row, not on)


@pytest.mark.gui
@_needs_qt
@pytest.mark.parametrize("problem", [None, "none found"], ids=["sidecar", "no-sidecar"])
@pytest.mark.parametrize("mode", [SHARED, ONE, EACH], ids=["shared", "one", "each"])
def test_no_choice_cuts_a_text(qtbot, font, store, mode, problem) -> None:  # noqa: F811
    _fit(store, nstates=2, condition=A, model_names=("WT_vbconhmm",))  # a name in use
    dialog, _ran = _dialog(qtbot, store, mode=SHARED, problem=problem)
    with qtbot.waitExposed(dialog.dialog):
        dialog.dialog.show()
    missing = () if problem is None else ("Tether cannot find the sidecar",)
    _assert_whole(dialog, "Rejected molecules", *missing)  # as it opens

    _make_narrow(dialog)
    if mode != SHARED:  # it opens with the shared model
        _molecules(dialog).setCurrentIndex(mode)
        _assert_whole(dialog, "The project already has", *missing)
    for on in (True, False):
        _give_a_reason(dialog, mode, on)
        assert bool(dialog.reason) is (on or problem is not None)
        _assert_whole(dialog, *missing)


@pytest.fixture
def no_preferences(monkeypatch, tmp_path) -> None:
    """The file of the preferences cannot be written, and the dialog says so."""
    from tether.gui import preferences

    def refuse(_python) -> None:
        raise OSError(13, "Permission denied", str(tmp_path / "preferences.json"))

    monkeypatch.setattr(preferences, "set_sidecar_python", refuse)


@pytest.mark.gui
@_needs_qt
def test_what_locate_says_is_not_cut(qtbot, font, monkeypatch, tmp_path, no_preferences) -> None:
    from pyqtgraph.Qt import QtWidgets

    dialog, _ran = _open(qtbot, monkeypatch, problem="none found")
    _make_narrow(dialog)
    chosen = tmp_path / "notes.txt"
    chosen.write_text("x", encoding="utf-8")
    monkeypatch.setattr(
        QtWidgets.QFileDialog, "getOpenFileName", lambda *_args, **_kwargs: (str(chosen), "")
    )
    dialog.locate_button.click()
    _assert_whole(dialog, "Tether cannot find the sidecar", "Not used: notes.txt")

    chosen = _base_python(tmp_path / "sidecar")
    dialog.locate_button.click()
    assert dialog.locate_button.isVisible()
    _assert_whole(dialog, f"Using {chosen} for this fit. It could not be stored")


@pytest.mark.gui
@_needs_qt
def test_what_use_the_default_says_is_not_cut(qtbot, font, monkeypatch, no_preferences) -> None:
    dialog, _ran = _open(qtbot, monkeypatch, chosen=Path("sidecar") / "python")
    _make_narrow(dialog)
    dialog.forget_button.click()
    assert dialog.locate_button.isVisible()
    _assert_whole(dialog, "The chosen Python could not be forgotten")


LONG_REASON = "no finite value in molecule 5; " * 80


def _run_one_condition(dialog, shell, store, qtbot, reason: str) -> None:  # noqa: F811
    """Fit one condition and wait for the end; the fit fails when there is a *reason*."""

    def fail(_condition) -> None:
        if reason:
            raise ValueError(reason)

    store.sidecar.before = fail
    _molecules(dialog).setCurrentIndex(ONE)
    dialog.ok_button.click()
    _wait_for_the_fit(shell, qtbot)


@pytest.mark.gui
@_needs_qt
@pytest.mark.parametrize("reason", ["", LONG_REASON], ids=["saved", "failed"])
def test_the_summary_after_a_fit_is_not_cut(font, window, store, qtbot, reason) -> None:  # noqa: F811
    shell, dialog = window  # noqa: F811

    _make_narrow(dialog)
    _run_one_condition(dialog, shell, store, qtbot, reason)
    _assert_whole(dialog, "The fit failed: no finite" if reason else "Fitted 2 molecules")


@pytest.mark.gui
@_needs_qt
def test_the_summary_is_whole_when_the_dialog_is_shown_again(qtbot, font, monkeypatch) -> None:
    """The fit ended while the dialog was closed."""
    dialog, _ran = _open(qtbot, monkeypatch)
    _make_narrow(dialog)
    dialog.ok_button.click()
    dialog.dialog.close()
    dialog.show_failed(LONG_REASON, ())
    with qtbot.waitExposed(dialog.dialog):
        dialog.dialog.show()
    _assert_whole(dialog, "The fit failed: no finite")


@pytest.mark.gui
@_needs_qt
def test_a_dialog_made_larger_does_not_get_lower(qtbot, store) -> None:  # noqa: F811
    dialog, _ran = _dialog(qtbot, store, mode=SHARED)
    with qtbot.waitExposed(dialog.dialog):
        dialog.dialog.show()
    high = dialog.dialog.height() + 300
    dialog.dialog.resize(dialog.dialog.width(), high)
    for mode in (EACH, ONE, SHARED):
        _molecules(dialog).setCurrentIndex(mode)
        for on in (True, False):
            _give_a_reason(dialog, mode, on)
            _assert_whole(dialog)
            assert dialog.dialog.height() == high


# --- no size that the user gives the dialog cuts a text (#2524) ---------------------------


def _drag(dialog, *, width: int | None = None, height: int | None = None) -> int:
    """Ask for a size, as a dragged edge does; return the height that the dialog then has."""
    from pyqtgraph.Qt import QtWidgets

    size = dialog.dialog.size()
    dialog.dialog.resize(
        size.width() if width is None else width, size.height() if height is None else height
    )
    for _ in range(3):  # the layout, and a size that follows from it, come in the event loop
        QtWidgets.QApplication.processEvents()
    return dialog.dialog.height()


@pytest.fixture(autouse=True)
def _rooms(monkeypatch) -> None:
    """Let a dialog be on the screen that ``_give_room`` gives it."""
    real = screens.screen_of
    monkeypatch.setattr(screens, "screen_of", lambda w: getattr(w, "on", None) or real(w))


def _give_room(dialog, height: int) -> None:
    """Let the screen of the dialog have *height* pixels free."""
    from pyqtgraph.Qt import QtCore

    room = QtCore.QRect(0, 0, 3000, height)
    dialog.dialog.on = SimpleNamespace(availableGeometry=lambda: room)


def _assert_no_size_cuts_a_text(dialog, *shown: str, long: bool) -> None:
    """Make the dialog narrow, low, wide and low again: no text is cut.

    With a *long* text, which takes fewer lines in the wide dialog, that one can be made lower.
    The screen here has room for the texts in every font: the test after these two has a low one.
    """
    _give_room(dialog, 3000)
    _drag(dialog, width=0)
    _assert_whole(dialog, *shown)
    narrow = _drag(dialog, height=0)
    _assert_whole(dialog, *shown)
    _drag(dialog, width=1200)
    wide = _drag(dialog, height=0)
    assert wide < narrow if long else wide <= narrow
    _assert_whole(dialog, *shown)


@pytest.mark.gui
@_needs_qt
@pytest.mark.parametrize("problem", [None, "none found"], ids=["sidecar", "no-sidecar"])
@pytest.mark.parametrize("mode", [SHARED, ONE, EACH], ids=["shared", "one", "each"])
def test_no_size_made_by_hand_cuts_a_text(qtbot, font, store, mode, problem) -> None:  # noqa: F811
    _fit(store, nstates=2, condition=A, model_names=("WT_vbconhmm",))  # a name in use
    dialog, _ran = _dialog(qtbot, store, mode=mode, problem=problem)
    with qtbot.waitExposed(dialog.dialog):
        dialog.dialog.show()
    missing = () if problem is None else ("Tether cannot find the sidecar",)
    for on in (True, False):
        _give_a_reason(dialog, mode, on)
        assert bool(dialog.reason) is (on or problem is not None)
        _assert_no_size_cuts_a_text(
            dialog, "Rejected molecules", *missing, long=problem is not None
        )


@pytest.mark.gui
@_needs_qt
@pytest.mark.parametrize("reason", ["", LONG_REASON[:310]], ids=["saved", "failed"])
def test_no_size_made_by_hand_cuts_the_summary(font, window, store, qtbot, reason) -> None:  # noqa: F811
    shell, dialog = window  # noqa: F811
    _run_one_condition(dialog, shell, store, qtbot, reason)
    start = "The fit failed: no finite" if reason else "Fitted 2 molecules"
    _assert_no_size_cuts_a_text(dialog, start, long=bool(reason))


@pytest.mark.gui
@_needs_qt
def test_a_long_summary_leaves_the_buttons_on_the_screen(font, window, store, qtbot) -> None:  # noqa: F811
    """The texts need more height than the screen has, and the dialog can be made to fit it."""
    shell, dialog = window  # noqa: F811
    _run_one_condition(dialog, shell, store, qtbot, LONG_REASON)
    _drag(dialog, width=0)
    _drag(dialog, height=0)
    window, summary, close = dialog.dialog, dialog._summary, dialog._close
    free = screens.screen_of(window).availableGeometry().height()
    assert summary.heightForWidth(summary.width()) > free
    assert window.frameGeometry().height() <= free
    assert close.mapTo(window, close.rect().bottomLeft()).y() < window.height()


@pytest.mark.gui
@_needs_qt
def test_a_dialog_moved_to_a_lower_screen_can_be_made_to_fit_it(window, store, qtbot) -> None:  # noqa: F811
    """It was as low as its long summary let it be on the first screen."""
    shell, dialog = window  # noqa: F811
    _give_room(dialog, 600)
    _run_one_condition(dialog, shell, store, qtbot, LONG_REASON)
    _drag(dialog, width=0)
    _drag(dialog, height=0)
    assert dialog.dialog.frameGeometry().height() == 600
    _give_room(dialog, 400)
    from pyqtgraph.Qt import QtGui

    handle = dialog.dialog.windowHandle()  # as when the dialog is moved to that screen
    handle.screenChanged.emit(QtGui.QGuiApplication.primaryScreen())
    _drag(dialog, height=0)
    assert dialog.dialog.frameGeometry().height() == 400


# --- the check boxes in the list of conditions (#2520) ------------------------------------

#: What Fusion drew for the frame of a box in the table in each light theme before #2520.
LIGHT_FRAMES = {
    "light": 1.77,
    "catppuccin-latte": 1.77,
    "everforest-light": 1.75,
    "rose-pine-dawn": 1.74,
}
OFF, ON, CANNOT = 0, 1, 3  # the rows of A, of B and of D, which has no molecule to fit


@pytest.fixture
def set_theme(qapp, monkeypatch):
    """Set a theme with the palettes of the application, and restyle only the dialog given.

    A new style sheet of the application restyles each widget that earlier tests left, which
    takes seconds a call on macOS (#2474). It holds nothing that a table or a box uses.
    """
    from pyqtgraph.Qt import QtWidgets

    def set_theme(name: str, dialog=None) -> theme.Theme:
        active = theme.set_mode(name)
        if dialog is not None:
            for widget in (dialog.dialog, *dialog.dialog.findChildren(QtWidgets.QWidget)):
                widget.setPalette(qapp.palette(widget))
        return active

    theme.install(qapp)
    before = theme.mode()
    palettes_only = SimpleNamespace(
        setPalette=qapp.setPalette, setStyleSheet=lambda _sheet: None, allWidgets=list
    )
    with monkeypatch.context() as patch:
        patch.setitem(theme._state, "app", palettes_only)
        yield set_theme
        theme.set_mode(before)


def _list_of_conditions(qtbot, store):  # noqa: F811
    """Show the dialog with a box that is off, one that is on and one that is disabled."""
    dialog, _ran = _dialog(qtbot, store)
    _check(dialog, OFF, False)
    with qtbot.waitExposed(dialog.dialog):
        dialog.dialog.show()
    return dialog, dialog.conditions_table


def _drawn(table):
    """The picture of the cells of *table*, and the place of the box in each row."""
    from pyqtgraph.Qt import QtWidgets

    QtWidgets.QApplication.processEvents()  # Qt can give a table its new palette with an event
    places = []
    for row in range(table.rowCount()):
        index = table.model().index(row, CONDITION)
        option = QtWidgets.QStyleOptionViewItem()
        table.initViewItemOption(option)
        option.rect = table.visualRect(index)
        table.itemDelegateForIndex(index).initStyleOption(option, index)
        part = QtWidgets.QStyle.SubElement.SE_ItemViewItemCheckIndicator
        places.append(table.style().subElementRect(part, option, table))
    return table.viewport().grab().toImage(), places


def _beside(image, box) -> str:
    """The color of the cell to the left of its *box*."""
    cell = _place(image, box.adjusted(-2, 0, 0, 0))
    return image.pixelColor(cell.left(), cell.center().y()).name()


@pytest.mark.gui
@_needs_qt
def test_the_box_of_each_condition_is_easy_to_see(set_theme, qtbot, store) -> None:  # noqa: F811
    """In each theme, set while the dialog is open, and also in a selected cell."""
    dialog, table = _list_of_conditions(qtbot, store)
    opened = []  # one in each theme; Qt can crash when a shown dialog is dropped before the end
    for name in theme.THEME_NAMES:
        dark = set_theme(name, dialog).base == "dark"
        table.setCurrentCell(-1, -1)
        image, boxes = _drawn(table)
        for row in (OFF, ON, CANNOT):
            ratio = _edge_contrast(image, boxes[row], _beside(image, boxes[row]))
            floor = DISABLED_FLOOR if row == CANNOT else ENABLED_FLOOR
            assert ratio >= (floor if dark else LIGHT_FRAMES[name]), (name, row)
        opened.append(_list_of_conditions(qtbot, store))
        fresh, places = _drawn(opened[-1][1])
        drawn = [image.copy(_place(image, box)) for box in boxes]
        assert drawn == [fresh.copy(_place(fresh, box)) for box in places], name

        table.setCurrentCell(OFF, CONDITION)
        image, boxes = _drawn(table)
        # The frame is close to the color of the selection in a dark theme: the inside shows it.
        inside = image.pixelColor(_place(image, boxes[OFF]).center()).name()
        assert theme.contrast_ratio(inside, _beside(image, boxes[OFF])) >= ENABLED_FLOOR, name


@pytest.mark.gui
@_needs_qt
def test_only_the_boxes_in_the_list_change(set_theme, qtbot, store) -> None:  # noqa: F811
    """The grid, the header, the selection, the texts and the rows are as Qt draws them."""
    set_theme("dark")
    _shown, table = _list_of_conditions(qtbot, store)
    table.setCurrentCell(ON, CONDITION)
    _, boxes = _drawn(table)
    after, heights = table.grab().toImage(), [table.rowHeight(row) for row in range(4)]
    delegate = table.itemDelegateForColumn(CONDITION)
    table.setItemDelegateForColumn(CONDITION, None)
    assert _drawn(table)[1] == boxes
    before = table.grab().toImage()
    table.setItemDelegateForColumn(CONDITION, delegate)
    assert [table.rowHeight(row) for row in range(4)] == heights
    assert before != after and before.size() == after.size()
    places = [_place(after, box.translated(table.viewport().pos())) for box in boxes]
    changed = [
        (x, y)
        for x in range(before.width())
        for y in range(before.height())
        if before.pixel(x, y) != after.pixel(x, y)
        and not any(place.contains(x, y) for place in places)
    ]
    assert changed == []
