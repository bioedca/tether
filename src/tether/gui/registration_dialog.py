# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The blocking dialog of a low-confidence registration (PRD §7.1, #351).

An extraction that the application starts sets ``refuse_over_gate``: when the residual of the
registration is over its gate, the ``extract`` service command writes nothing and raises
[`OverGateRefused`][tether.services.extract.OverGateRefused]. The extraction page and the
**Calibration** menu then show [`OverGateDialog`][], which gives the RMS residual, the gate
and the number of control-point pairs, and offers three choices ([`OverGateChoice`][]):

* **Import a .tmap…**, the default: extract the movie with a Deep-LASI channel map;
* **Accept with a flag**: extract the movie as asked. Every molecule is kept and tagged
  ``low-confidence-registration``;
* **Abort this movie**: write nothing. The Escape key and the close button of the window do
  the same.

[`answered_request`][] turns the answer into the request of the next run. The answer counts for
one movie and is not kept. The dialog blocks its window and runs no event loop of its own, so
the timers of the window stay live while it waits.

The mapping page asks the same question about a channel map before it is accepted (#917). The
choices are the same, and [`OverGateWords`][] holds the words: [`movie_words`][] or
[`map_words`][].

Only the application shows this dialog. ``tether extract`` and ``tether batch`` leave
``refuse_over_gate`` off, or set it by ``--policy fail``, and never ask.

Like the other ``tether.gui`` dialogs, [`OverGateDialog`][] holds a ``QDialog`` and imports Qt
in ``__init__``, so the texts and [`answered_request`][] need no Qt.
"""

from __future__ import annotations

import dataclasses
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Any, TypeVar

from tether.services.profile import LAYOUT_FIELDS

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from tether.services import ExtractRequest
    from tether.services.extract import OverGateRefused
    from tether.services.profile import ExtractionFields

    _Fields = TypeVar("_Fields", bound=ExtractionFields)

__all__ = [
    "BUTTON_TEXTS",
    "CHOICE_TEXTS",
    "MAPPING_TEXT",
    "OVER_GATE_MEANING",
    "TITLE",
    "WAITING_TEXT",
    "OverGateChoice",
    "OverGateDialog",
    "OverGateWords",
    "aborted_text",
    "answered_request",
    "map_words",
    "movie_words",
    "residual_text",
    "waiting_text",
    "without_layout",
]

#: The window title of the dialog, which its guide is found by (`tether.gui.help_links`).
TITLE = "Low-confidence registration"

#: What an over-gate registration means for the traces.
OVER_GATE_MEANING = "The two halves may not line up, so an acceptor may be read beside its spot."


class OverGateChoice(StrEnum):
    """What to do with a movie whose registration is over the gate (PRD §7.1)."""

    #: Extract the movie with a Deep-LASI ``.tmap`` in place of the registration.
    IMPORT_TMAP = "import-tmap"
    #: Extract the movie as asked, with every molecule tagged.
    ACCEPT = "accept-with-flag"
    #: Write nothing.
    ABORT = "abort"


#: The text of each choice's button, by the choice; ``&`` marks its key.
BUTTON_TEXTS = {
    OverGateChoice.IMPORT_TMAP: "&Import a .tmap…",
    OverGateChoice.ACCEPT: "&Accept with a flag",
    OverGateChoice.ABORT: "A&bort this movie",
}
#: What each choice does, by the choice. The extraction guide quotes each text.
CHOICE_TEXTS = {
    OverGateChoice.IMPORT_TMAP: (
        "Tether extracts the movie with a Deep-LASI channel map that you choose. The .tmap "
        "also sets where the two channels are, so a channel layout that you set is not used."
    ),
    OverGateChoice.ACCEPT: (
        "Tether keeps every molecule and tags each one low-confidence-registration. Curate "
        "shows the tag. Nothing later in Tether removes a tagged molecule."
    ),
    OverGateChoice.ABORT: "Tether writes nothing. The Esc key does the same.",
}
#: The button that opens the mapping page, when the caller has one (#917).
MAPPING_TEXT = "Open the &mapping page"
#: Why another command is refused while the dialog waits for its answer.
WAITING_TEXT = "answer the question on the low-confidence registration first"

_TMAP_FILTER = "Deep-LASI map (*.tmap)"


@dataclasses.dataclass(frozen=True)
class OverGateWords:
    """The words of the dialog that depend on what is over the gate, a movie or a map."""

    #: The first line: what is over the gate.
    heading: str
    #: The line above the choices.
    question: str
    #: The text of each choice's button; ``&`` marks its key.
    buttons: Mapping[OverGateChoice, str]
    #: What each choice does.
    choices: Mapping[OverGateChoice, str]


def movie_words(movie: str) -> OverGateWords:
    """Return the words for the extraction of ``movie`` (#351)."""
    return OverGateWords(
        f"The registration of {Path(movie).name} is over the gate",
        "Nothing is written yet. Choose what to do with this movie:",
        BUTTON_TEXTS,
        CHOICE_TEXTS,
    )


def map_words(name: str) -> OverGateWords:
    """Return the words for the channel map ``name`` on the mapping page (#917)."""
    return OverGateWords(
        f"The channel map {name} is over the gate",
        "The map is not accepted yet. Choose what to do with it:",
        {**BUTTON_TEXTS, OverGateChoice.ABORT: "&Go back"},
        {
            OverGateChoice.IMPORT_TMAP: (
                "The extraction page uses a Deep-LASI channel map that you choose. This map is "
                "not accepted."
            ),
            OverGateChoice.ACCEPT: (
                "Tether records that you accepted the map. An extraction with it still asks "
                "about each movie, and tags each molecule low-confidence-registration."
            ),
            OverGateChoice.ABORT: (
                "The map is not accepted, and you can change it. The Esc key does the same."
            ),
        },
    )


def residual_text(refused: OverGateRefused) -> str:
    """Return the line of numbers: the RMS residual, the gate and the control-point pairs."""
    return (
        f"RMS residual: {refused.rms_residual:.3f} px. Gate: {refused.gate_px:g} px. "
        f"Control-point pairs: {refused.n_control_points}."
    )


def waiting_text(movie: str) -> str:
    """Return the status line while the dialog waits for the answer on ``movie``."""
    return (
        f"The registration of {Path(movie).name} is over the gate: choose what to do with the movie"
    )


def aborted_text(movie: str, refused: OverGateRefused) -> str:
    """Return the line that says why ``movie`` was not extracted, with the residual."""
    return (
        f"Not extracted: you aborted {Path(movie).name}. Its registration is over the gate: "
        f"RMS {refused.rms_residual:.3f} px, larger than the {refused.gate_px:g} px gate. "
        "Nothing was written"
    )


def without_layout(fields: _Fields) -> _Fields:
    """Return a copy of ``fields`` with no channel layout, as a ``.tmap`` needs.

    A ``.tmap`` splits the frame at its own stored geometry, and an extraction refuses it
    beside a channel layout.
    """
    defaults = {f.name: f.default for f in dataclasses.fields(fields) if f.name in LAYOUT_FIELDS}
    return dataclasses.replace(fields, **defaults)


def answered_request(
    request: ExtractRequest, choice: OverGateChoice, tmap: str | None = None
) -> ExtractRequest | None:
    """Return the request that carries out ``choice`` on the refused ``request``.

    Accepting runs the same request with ``refuse_over_gate`` off. Importing runs it with
    ``tmap`` in place of the native fit or the map file, and still refuses a registration over
    the gate. Aborting is ``None``: nothing runs.
    """
    if choice is OverGateChoice.ACCEPT:
        return dataclasses.replace(request, refuse_over_gate=False)
    if choice is OverGateChoice.IMPORT_TMAP:
        if not tmap:
            raise ValueError("importing a .tmap needs its path")
        return dataclasses.replace(
            without_layout(request),
            tmap=tmap,
            map_path=None,
            map_optics=None,
            confirm_optics=False,
        )
    return None


class OverGateDialog:
    """Ask what to do with a movie whose registration is over the gate.

    ``refused`` holds the numbers and ``movie`` is the path of the movie. ``on_choice`` is
    called once, after the dialog closed, with the [`OverGateChoice`][] and the path of the
    chosen ``.tmap`` (``None`` for the other two). With ``open_mapping``, the dialog also has
    **Open the mapping page**, which ends the run as *abort* does and then calls it (#917).
    ``words`` are the words of the dialog, those of ``movie`` by default.

    [`open`][tether.gui.registration_dialog.OverGateDialog.open] shows the dialog and returns
    at once. The keyboard focus and the Enter key are on **Import a .tmap…**, as PRD §7.1 asks.
    """

    def __init__(
        self,
        refused: OverGateRefused,
        movie: str,
        *,
        on_choice: Callable[[OverGateChoice, str | None], object],
        open_mapping: Callable[[], object] | None = None,
        words: OverGateWords | None = None,
        parent: Any = None,
    ) -> None:
        from pyqtgraph.Qt import QtCore, QtWidgets

        from tether.gui import theme

        words = movie_words(movie) if words is None else words
        self._on_choice: Callable[[OverGateChoice, str | None], object] | None = on_choice
        self._open_mapping = open_mapping
        self._choice = OverGateChoice.ABORT
        self._tmap: str | None = None
        self._to_mapping = False
        dialog = self._dialog = QtWidgets.QDialog(parent)
        # Written out, not TITLE: the guard of the help table reads the title from the source.
        dialog.setWindowTitle("Low-confidence registration")
        dialog.setAccessibleName(TITLE)
        column = QtWidgets.QVBoxLayout(dialog)

        def label(text: str, name: str) -> Any:
            widget = QtWidgets.QLabel(text)
            widget.setAccessibleName(name)
            widget.setWordWrap(True)
            widget.setTextFormat(QtCore.Qt.TextFormat.PlainText)
            widget.setMinimumWidth(480)
            column.addWidget(widget)
            return widget

        heading = label(words.heading, "Registration over the gate")
        heading.setFont(theme.heading_font())
        self._numbers = label(residual_text(refused), "Residual and gate")
        label(OVER_GATE_MEANING, "What it means")
        label(words.question, "Question")
        box = QtWidgets.QDialogButtonBox()
        role = QtWidgets.QDialogButtonBox.ButtonRole
        roles = {
            OverGateChoice.IMPORT_TMAP: role.AcceptRole,
            OverGateChoice.ACCEPT: role.ActionRole,
            OverGateChoice.ABORT: role.RejectRole,
        }
        self._buttons: dict[OverGateChoice, Any] = {}
        for choice, text in words.buttons.items():
            name = text.replace("&", "")
            label(f"{name}: {words.choices[choice]}", name)
            button = self._buttons[choice] = box.addButton(text, roles[choice])
            button.setAutoDefault(True)
        self._mapping_button: Any = None
        if open_mapping is not None:
            self._mapping_button = box.addButton(MAPPING_TEXT, role.ActionRole)
            self._mapping_button.clicked.connect(self._map)
        column.addWidget(box)
        self._buttons[OverGateChoice.IMPORT_TMAP].clicked.connect(self._import)
        self._buttons[OverGateChoice.ACCEPT].clicked.connect(self._accept)
        self._buttons[OverGateChoice.ABORT].clicked.connect(dialog.reject)
        # Escape and the close button reject the dialog, which is the abort it starts with.
        dialog.finished.connect(self._finished)
        self._buttons[OverGateChoice.IMPORT_TMAP].setDefault(True)
        self._buttons[OverGateChoice.IMPORT_TMAP].setFocus()

    @property
    def dialog(self) -> Any:
        """The ``QDialog``."""
        return self._dialog

    @property
    def buttons(self) -> dict[OverGateChoice, Any]:
        """The button of each of the three choices."""
        return dict(self._buttons)

    @property
    def mapping_button(self) -> Any:
        """**Open the mapping page**, or ``None`` when the caller has no such page (#917)."""
        return self._mapping_button

    @property
    def numbers_label(self) -> Any:
        """The label with the RMS residual, the gate and the control-point pairs."""
        return self._numbers

    def open(self) -> None:
        """Show the dialog, blocking its window, and return at once."""
        self._dialog.open()

    def dismiss(self) -> None:
        """Close the dialog without an answer: ``on_choice`` is not called.

        For the page or the window that asked, when it closes. After an answer it does nothing.
        """
        if self._on_choice is None:
            return
        self._on_choice = None
        self._dialog.reject()

    # --- the answers ------------------------------------------------------------

    def _import(self) -> None:
        """Ask for the ``.tmap``; a cancelled file dialog comes back to the three choices."""
        from pyqtgraph.Qt import QtWidgets

        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self._dialog, "Deep-LASI .tmap", "", _TMAP_FILTER
        )
        if not path:
            return
        self._choice, self._tmap = OverGateChoice.IMPORT_TMAP, path
        self._dialog.accept()

    def _accept(self) -> None:
        self._choice = OverGateChoice.ACCEPT
        self._dialog.accept()

    def _map(self) -> None:
        self._to_mapping = True
        self._dialog.reject()

    def _finished(self, _result: int) -> None:
        on_choice, self._on_choice = self._on_choice, None
        self._dialog.deleteLater()
        if on_choice is None:
            return
        on_choice(self._choice, self._tmap)
        if self._to_mapping and self._open_mapping is not None:
            self._open_mapping()
