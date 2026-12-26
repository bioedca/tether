# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The "Idealize project…" dialog: **Locate…** (#2148), Enter (#2141), a refit's texts (#2348).

The tests of **Locate…** check which Python it takes, and what it says. Those of a refit
check what the dialog and the status line say about the molecules it left out.

The interpreters here are fake files, and no process starts. ``sys.executable`` is replaced,
so that a test states which environment Tether runs in.
"""

from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path

import pytest

pytest.importorskip("h5py")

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
        (field,) = dialog.dialog.findChildren(getattr(QtWidgets, kind))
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
