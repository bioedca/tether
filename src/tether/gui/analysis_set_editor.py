# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The Analysis set dock of Analyze: which molecules are analyzed together (#935, PRD §7.7).

[`AnalysisSetEditor`][] edits the analysis sets that the open project stores (ADR-0178). The user

* makes a set from the project, and changes its name and its settings;
* sees how many molecules a freeze takes, or why it is refused;
* freezes a version, and sees the versions of the set.

Each action is a request of [`tether.services.analysis_sets`][], the same one that ``tether set``
makes. The dock reads the project only while it shows. It needs a live ``QApplication``.
"""

from __future__ import annotations

import weakref
from pathlib import Path
from typing import TYPE_CHECKING, Any

from tether.gui.corrected_review import refusal_words
from tether.services import run
from tether.services.analysis_sets import (
    SetAddRequest,
    SetCreateRequest,
    SetEditRequest,
    SetFreezeRequest,
    SetShowRequest,
    run_held,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from tether.services.analysis_sets import SetOverview
    from tether.services.base import Request
    from tether.services.plots import PlotSeries

__all__ = ["EMPTY_TEXT", "NO_SET_TEXT", "AnalysisSetEditor"]

#: What the dock says while the project has no set.
EMPTY_TEXT = (
    "An analysis set holds the molecules that you analyze together. They can come from several "
    "projects. Click New… to make one from this project. A plot of this project alone needs no set."
)

#: Why a control is off while the project has no set.
NO_SET_TEXT = "Not available: the project has no analysis set. Click New… to make one."

#: The choices of each setting: the stored value and its words.
_SETTINGS: dict[str, tuple[str, str, tuple[tuple[str, str], ...]]] = {
    "mode": (
        "E values",
        "The FRET efficiency that the set is analyzed in. Corrected E needs projects whose "
        "corrections are complete.",
        (("apparent", "Apparent E"), ("corrected", "Corrected E")),
    ),
    "molecule_filter": (
        "Molecules",
        "The molecules that a version takes. Not rejected takes the undecided ones too, unless "
        "you finished curation without them.",
        (("not_rejected", "Not rejected"), ("accepted", "Accepted only")),
    ),
    "scope": (
        "Scope",
        "Pooled analyzes the movies of a condition together. Per movie analyzes each movie alone.",
        (("pooled", "Pooled"), ("per_movie", "Per movie")),
    ),
}

_KINETIC_TEXT = "Read times and rates"
_KINETIC_TIP = (
    "A time or a rate needs one frame time, so all movies of the set must have the same one. "
    "Turn this off for a set that you read no time and no rate from."
)

#: The width that the dock opens with, in heights of a line of text.
_WIDTH_LINES = 24


def _page(shown: Callable[[], object]) -> Any:
    """Return the widget of the dock, which calls ``shown`` each time that it shows."""
    from pyqtgraph.Qt import QtCore, QtWidgets

    class Page(QtWidgets.QWidget):
        def sizeHint(self) -> Any:  # noqa: N802 (Qt override)
            # Room for the names in the list. The user can make the dock narrower.
            hint = super().sizeHint()
            return hint.expandedTo(QtCore.QSize(_WIDTH_LINES * self.fontMetrics().height(), 0))

        def showEvent(self, event: Any) -> None:  # noqa: N802 (Qt override)
            super().showEvent(event)
            shown()

    return Page()


class AnalysisSetEditor:
    """The editor of the analysis sets that the open project stores.

    ``project_path`` returns the open project. ``read(act)`` runs a read now, or once no task
    uses the project. ``write_unavailable`` says why no write can start now, ``run_write`` runs
    one on the held project, and ``curator`` names the person who makes it. ``add_layers`` adds
    series to the layer list of the page, and ``go_to_corrections(path)`` opens the corrections of
    a project, ``None`` for the open one: the dock has no control for these two yet.
    """

    def __init__(
        self,
        *,
        project_path: Callable[[], Path | None],
        read: Callable[[Callable[[], object]], object],
        write_unavailable: Callable[[], str | None],
        run_write: Callable[..., bool],
        curator: Callable[[], str],
        add_layers: Callable[[Sequence[PlotSeries]], object],
        go_to_corrections: Callable[[Path | None], object],
    ) -> None:
        self._project_path = project_path
        self._read = read
        self._write_unavailable = write_unavailable
        self._run_write = run_write
        self._curator = curator
        self._add_layers = add_layers
        self._go_to_corrections = go_to_corrections
        self._path: Path | None = None
        self._names: dict[str, str] = {}  # of each set of the project, by id
        self._chosen: str | None = None
        self._overview: SetOverview | None = None
        self._gates: dict[int, Any] = {}
        self._filling = False
        self._build()
        self._sync()

    # --- the widgets --------------------------------------------------------------------------

    def _build(self) -> None:
        from pyqtgraph.Qt import QtCore, QtWidgets

        # The widget must not hold the editor: Qt deletes it after the window lets go of both.
        me = weakref.ref(self)
        self.widget = _page(lambda: (editor := me()) is not None and editor.refresh())
        self.widget.setObjectName("analysis-set")
        outer = QtWidgets.QVBoxLayout(self.widget)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        scroll.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
        outer.addWidget(scroll)
        content = QtWidgets.QWidget()
        scroll.setWidget(content)
        self._scroll = scroll
        column = QtWidgets.QVBoxLayout(content)

        self._sets = self._combo("Analysis set", "The analysis sets of this project")
        self._sets.activated.connect(lambda _row: self.choose(self._sets.currentData()))
        column.addWidget(self._sets)
        self._new = self._button("New…", "Make an analysis set from this project.", self.ask_new)
        self._rename = self._button("Rename…", "Give the set another name.", self._ask_rename)
        column.addLayout(self._row(self._new, self._rename))
        self._empty = self._label("analysis-set-empty")
        self._empty.setText(EMPTY_TEXT)
        self._empty.setAlignment(QtCore.Qt.AlignmentFlag.AlignTop)
        column.addWidget(self._empty, 1)

        self._body = QtWidgets.QWidget()
        column.addWidget(self._body, 1)
        body = QtWidgets.QVBoxLayout(self._body)
        body.setContentsMargins(0, 0, 0, 0)
        form = QtWidgets.QFormLayout()
        self._settings: dict[str, Any] = {}
        for name, (title, tip, choices) in _SETTINGS.items():
            combo = self._settings[name] = self._combo(title, tip)
            for value, words in choices:
                combo.addItem(words, value)
            combo.activated.connect(
                lambda _row, n=name, c=combo: self.edit(**{n: str(c.currentData())})
            )
            form.addRow(title, combo)
        self._kinetic = QtWidgets.QCheckBox(_KINETIC_TEXT)
        self._kinetic.setToolTip(_KINETIC_TIP)
        self._kinetic.clicked.connect(lambda checked: self.edit(kinetic=checked))
        form.addRow(self._kinetic)
        body.addLayout(form)

        self._check = self._label("analysis-set-check")
        body.addWidget(self._check)
        self._freeze = self._button(
            "Freeze version",
            "Store the molecules, the windows and the corrections as they are now. No later "
            "change of a project changes a version.",
            self.freeze,
        )
        body.addLayout(self._row(self._freeze))
        self._versions = QtWidgets.QListWidget()
        self._versions.setObjectName("analysis-set-versions")
        self._versions.setAccessibleName("Versions of the analysis set")
        self._versions.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body.addLayout(self._growing(self._versions, rows=4), 1)
        self._message = self._label("analysis-set-message")
        column.addWidget(self._message)
        # The dock gets lower than its controls, and not narrower: nothing scrolls sideways.
        bar = scroll.verticalScrollBar().sizeHint().width()
        scroll.setMinimumWidth(content.minimumSizeHint().width() + bar)

    @staticmethod
    def _combo(name: str, tip: str) -> Any:
        from pyqtgraph.Qt import QtWidgets

        combo = QtWidgets.QComboBox()
        combo.setAccessibleName(name)
        combo.setToolTip(tip)
        # A long name of a set must not make the dock wider.
        combo.setSizeAdjustPolicy(combo.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        combo.setMinimumContentsLength(10)
        return combo

    @staticmethod
    def _button(text: str, tip: str, act: Callable[[], object]) -> Any:
        from pyqtgraph.Qt import QtWidgets

        button = QtWidgets.QPushButton(text)
        button.setToolTip(tip)
        button.clicked.connect(lambda _checked=False: act())
        return button

    @staticmethod
    def _label(name: str) -> Any:
        from pyqtgraph.Qt import QtCore, QtWidgets

        label = QtWidgets.QLabel()
        label.setObjectName(name)
        label.setWordWrap(True)
        label.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        return label

    @staticmethod
    def _row(*widgets: Any) -> Any:
        from pyqtgraph.Qt import QtWidgets

        row = QtWidgets.QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        for widget in widgets:
            row.addWidget(widget)
        row.addStretch(1)
        return row

    @staticmethod
    def _growing(view: Any, *, rows: int) -> Any:
        """Return a layout of ``view`` that asks for the height of ``rows`` lines and takes more.

        A list asks for more height than a small window has, and the dock would scroll for it.
        """
        from pyqtgraph.Qt import QtWidgets

        policy = QtWidgets.QSizePolicy.Policy
        view.setSizePolicy(policy.Expanding, policy.Ignored)
        row = QtWidgets.QHBoxLayout()
        row.addStrut(rows * view.fontMetrics().lineSpacing() + 2 * view.frameWidth())
        row.addWidget(view)
        return row

    # --- what the dock shows ------------------------------------------------------------------

    @property
    def overview(self) -> SetOverview | None:
        """The chosen set as it was last read, or ``None``."""
        return self._overview

    @property
    def message(self) -> str:
        """The last message of the dock: what an action did, or why it did nothing."""
        return self._message.text()

    @property
    def check_text(self) -> str:
        """What a freeze takes now, or each reason that it is refused."""
        return self._check.text()

    def refresh(self) -> None:
        """Read the sets of the open project again, when the dock shows."""
        if self.widget.isVisible() or self._project_path() != self._path:
            self._read(self._load)

    def _load(self) -> None:
        path = self._project_path()
        if path != self._path:
            self._path, self._chosen = path, None
            self._message.clear()
        self._names, self._overview = {}, None
        if path is not None and self.widget.isVisible():
            try:
                found = run(SetShowRequest(project=str(path))).sets
                self._names = {
                    one.analysis_set.set_id: one.analysis_set.definition.name for one in found
                }
                if self._chosen not in self._names:
                    self._chosen = next(reversed(self._names), None)
                if self._chosen is not None:
                    request = SetShowRequest(project=str(path), analysis_set=self._chosen)
                    (self._overview,) = run(request).sets
            except Exception as exc:  # noqa: BLE001 - the window stays alive; say why
                self._message.setText(f"The analysis sets cannot be read: {exc}")
        self._fill()

    def _fill(self) -> None:
        """Write the widgets from the last read."""
        overview = self._overview
        self._filling = True
        self._sets.clear()
        for set_id, name in self._names.items():
            self._sets.addItem(name, set_id)
        self._sets.setCurrentIndex(self._sets.findData(self._chosen))
        self._sets.setVisible(bool(self._names))
        # The keyboard goes here when the dock opens.
        self.widget.setFocusProxy(self._sets if self._names else self._new)
        self._empty.setVisible(overview is None)
        self._body.setVisible(overview is not None)
        row = self._versions.currentRow()
        count = self._versions.count()
        self._versions.clear()
        if overview is not None:
            definition = overview.analysis_set.definition
            for name, combo in self._settings.items():
                combo.setCurrentIndex(combo.findData(str(getattr(definition, name))))
            self._kinetic.setChecked(definition.kinetic)
            self._check.setText(self._check_words(overview))
            for version in reversed(overview.versions):  # the latest first
                n, m = len(version.molecules), len(version.movies)
                self._versions.addItem(
                    f"Version {version.version}: {n} molecule{'s' * (n != 1)}, "
                    f"{m} movie{'s' * (m != 1)}, {version.frozen_at[:10]}"
                )
                mode = dict(_SETTINGS["mode"][2])[str(version.definition.mode)]
                scope = dict(_SETTINGS["scope"][2])[str(version.definition.scope)]
                self._versions.item(self._versions.count() - 1).setToolTip(
                    f"{mode}, {scope.lower()}. Frozen by {version.frozen_by.name}."
                )
            self._versions.setCurrentRow(row if row > 0 and count == self._versions.count() else 0)
        self._filling = False
        self._sync()

    @staticmethod
    def _check_words(overview: SetOverview) -> str:
        """Say what a freeze takes, or each reason that it is refused."""
        check = overview.check
        assert check is not None
        members = sum(p.n_members for p in overview.projects)
        if not check.problems:
            text = f"A version takes {check.n_molecules} of the {members} molecules in the set."
            if check.duplicates:
                text += f" {len(check.duplicates)} molecules are in the set two times."
            return text
        if not members:
            return "The set has no molecule."
        names = {m.movie_id: m.name for p in overview.projects for m in p.movies if m.movie_id}
        lines = []
        for problem in check.problems:
            text = refusal_words(problem)
            for movie_id, name in names.items():
                text = text.replace(movie_id, name)
            lines.append(f"• {text}")
        return "\n".join(["The set cannot be frozen:", *lines])

    # --- which controls are on ----------------------------------------------------------------

    def _rules(self) -> tuple[tuple[Any, Callable[[], str | None]], ...]:
        writes = (*self._settings.values(), self._kinetic, self._rename)
        return (
            (self._new, self._busy),
            *((control, self._no_change) for control in writes),
            (self._freeze, lambda: self._no_change() or self._no_freeze()),
        )

    def gate_controls(self, require: Callable[..., Any]) -> None:
        """Hand the controls to the requirement gates of the window (#898).

        ``require`` is [`TetherShell.require`][tether.gui.shell.TetherShell.require]. Each
        control needs an open project, then its own rule.
        """
        from tether.gui.requirements import PROJECT_OPEN

        for control, rule in self._rules():
            self._gates[id(control)] = require(control, PROJECT_OPEN, rule=rule)

    def sync_controls(self) -> None:
        """Turn each control on, or off with its reason, for what the dock shows now."""
        for control, rule in self._rules():
            gate = self._gates.get(id(control))
            if gate is not None:
                gate.recheck()
            else:
                control.setEnabled(rule() is None)

    def _sync(self) -> None:
        if not self._filling:
            self.sync_controls()

    def _busy(self) -> str | None:
        why = None if self._path is None else self._write_unavailable()
        return None if why is None else f"Not available: {why}."

    def _no_change(self) -> str | None:
        return NO_SET_TEXT if self._overview is None else self._busy()

    def _no_freeze(self) -> str | None:
        check = None if self._overview is None else self._overview.check
        if check is None or not check.problems:
            return None
        return "Not available: the set cannot be frozen now. The text above the button says why."

    # --- the actions --------------------------------------------------------------------------

    def _write(
        self,
        label: str,
        *requests: Request,
        chosen: bool = False,
        background: bool = False,
        done: Callable[[Any], str] | None = None,
    ) -> bool:
        """Run ``requests`` on the held project, in order; return whether the write started.

        ``chosen`` shows the set that the first request made. ``done`` gives the message from
        the last result. Else the message is only what the person did not ask for by name (the
        notes of the command), because the dock itself shows what they asked for.
        """
        path = self._path

        def work(project: Any, _guard: Callable[[], None]) -> list[Any]:
            return [run_held(request, project) for request in requests]  # type: ignore[arg-type]

        def ended(results: list[Any]) -> None:
            if self._path != path:
                return
            if chosen:
                self._chosen = results[0].analysis_set.set_id
            last = results[-1]
            self._message.setText(done(last) if done else "\n".join(last.notes))
            self._read(self._load)

        def failed(why: str) -> None:
            if self._path == path:
                # The first of two requests can be stored when the second one fails.
                end = "did nothing" if len(requests) == 1 else "did not finish"
                self._message.setText(f"{label} {end}: {why}")
                self._read(self._load)  # a check mark or a choice goes back

        started = self._run_write(label, work, ended, background=background, failed=failed)
        if not started:
            self._fill()
        return started

    def _about(self) -> dict[str, Any]:
        """Return the fields that each request about the chosen set has."""
        return {"project": str(self._path), "analysis_set": self._chosen, "by": self._curator()}

    def choose(self, set_id: str) -> None:
        """Show the set ``set_id``."""
        self._chosen = set_id
        self._message.clear()
        self._read(self._load)

    def new(self, name: str, mode: str) -> bool:
        """Make the set ``name`` with the molecules of the open project, and show it.

        ``mode`` is the person's choice, as in ``tether set create``: it has no default.
        """
        path = str(self._path)
        return self._write(
            "New analysis set",
            SetCreateRequest(project=path, name=name, mode=mode, by=self._curator()),
            SetAddRequest(project=path, analysis_set=name, every=True, by=self._curator()),
            chosen=True,
        )

    def edit(self, **changes: Any) -> bool:
        """Change the name or a setting of the set: the fields of ``SetEditRequest``."""
        return self._write("Change the set", SetEditRequest(**self._about(), **changes))

    def freeze(self) -> bool:
        """Freeze the set as its next version, in the background."""

        def words(result: Any) -> str:
            number = result.version.version
            if result.created:
                return f"Froze version {number}."
            return f"Nothing changed since version {number}, so there is no new version."

        request = SetFreezeRequest(**self._about())
        started = self._write("Freeze version", request, background=True, done=words)
        if started:
            self._versions.setCurrentRow(0)
            self._message.setText("Freezing the set…")
        return started

    # --- the dialogs --------------------------------------------------------------------------

    def _ask_text(self, title: str, label: str, text: str = "") -> str:
        from pyqtgraph.Qt import QtWidgets

        answer, ok = QtWidgets.QInputDialog.getText(self.widget, title, label, text=text)
        return answer.strip() if ok else ""

    def _ask_mode(self) -> str | None:
        """Ask for the E values of a new set. No choice is made for the person."""
        from pyqtgraph.Qt import QtWidgets

        _label, tip, choices = _SETTINGS["mode"]
        box = QtWidgets.QMessageBox(self.widget)
        box.setWindowTitle("New analysis set")
        box.setText("Which E values is the set analyzed in?")
        box.setInformativeText(f"{tip} You can change it later.")
        roles = QtWidgets.QMessageBox.ButtonRole
        buttons = {box.addButton(text, roles.AcceptRole): mode for mode, text in choices}
        box.setDefaultButton(box.addButton(QtWidgets.QMessageBox.StandardButton.Cancel))
        box.exec()
        mode = buttons.get(box.clickedButton())
        box.deleteLater()
        return mode

    def ask_new(self) -> None:
        """Ask for the name and the E values of a new set, and make it."""
        name = self._ask_text("New analysis set", "Name of the set:")
        mode = self._ask_mode() if name else None
        if mode:
            self.new(name, mode)

    def _ask_rename(self) -> None:
        name = self._ask_text(
            "Rename analysis set", "New name of the set:", self._sets.currentText()
        )
        if name:
            self.edit(name=name)
