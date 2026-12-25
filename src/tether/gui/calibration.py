# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The shell's Calibration menu: make a channel map once, use it for later movies (#353).

A bead-slide video or one bead image gives the donor<->acceptor registration of a
setup. [`ChannelMapActions`][] makes that map with the ``map`` service command
([`tether.services.maps`][]), which saves it as a ``.npz`` map file, and keeps the
file as the session's channel map. A later movie is then extracted with the ``extract``
service command and ``map_path`` set to that file, so the extraction reloads the saved
map instead of fitting its own (``tether extract --map``). A map file from an earlier
session is chosen with **Choose channel map…**.

Every action runs a service command and nothing else (ADR-0100): the command line
(``tether map create``, ``tether extract --map``) gives the same result for the same
input. The two long commands run on a background worker of their own
([`TaskService`][tether.gui.task_service.TaskService], #343), so the window, its lock
refresh and its other timers stay live while a map is made or a movie extracted; the
result is applied on the main thread when the command finishes. One such command runs
at a time, and the menu refuses another until it has finished.

**Make channel map…** opens the mapping page
([`MappingPage`][tether.gui.mapping_page.MappingPage], #917): the bead image, the spots, the
pairs and their residuals, and the quality record, where the map is revised and accepted. Its
fits run here, as any other map does.

A bead video whose frames are compressed or in separate pages makes a map, because the map
reads its frames one at a time, while **Add movies…** refuses such a movie, which it reads in
place; the guide *Import movies* states the difference and how to save a copy (#1940).

The ``*_dialog`` methods only ask for paths; the headless methods they call are what
the ``pytest-qt`` tests drive.
"""

from __future__ import annotations

from collections.abc import Callable
from functools import partial
from os import PathLike
from pathlib import Path
from typing import TYPE_CHECKING, Any

from tether.gui.mapping_page import MappingPage
from tether.gui.preferences import DialogFolders
from tether.gui.registration_dialog import (
    WAITING_TEXT,
    OverGateChoice,
    OverGateDialog,
    aborted_text,
    answered_request,
    waiting_text,
)
from tether.gui.task_service import TaskService
from tether.services import (
    ExtractRequest,
    ExtractResult,
    MapCreateRequest,
    MapCreateResult,
)
from tether.services import run as run_service
from tether.services.extract import OverGateRefused
from tether.services.preview import window_error

if TYPE_CHECKING:
    from tether.gui.tasks import TaskOutcome
    from tether.project.extract import ExtractionSummary

__all__ = ["ChannelMapActions"]

_MAP_FILTER = "Channel map (*.npz)"
_TETHER_FILTER = "Tether project (*.tether)"


def _movie_filter() -> str:
    """Return the file-dialog filter of a movie to extract: every suffix it reads (#1388)."""
    from tether.services.movies import movie_file_suffixes  # noqa: PLC0415 - imports the readers

    patterns = " ".join(f"*{suffix}" for suffix in movie_file_suffixes())
    return f"Movie ({patterns});;All files (*)"


#: The interval of the main-thread poll of a running map or extract command, in ms.
_POLL_MS = 50


class ChannelMapActions:
    """Make, choose and apply the session's channel map file.

    ``status`` shows one line in the window's status bar; ``open_project`` opens a
    ``.tether`` in the shell (the shell's ``load_project``); ``window`` parents the
    file dialogs; ``indicator`` is the busy indicator a running command shows (an
    object with ``start(name)`` and ``stop()``, default none).
    ``warning`` shows extraction warnings and defaults to ``status``. ``folders`` is the
    [`DialogFolders`][tether.gui.preferences.DialogFolders] the save dialogs start in
    (#1945), one that remembers nothing by default. ``project_path``, ``run_write``,
    ``curator`` and ``use_map`` are what the mapping page needs of the shell to accept a map
    and to give it to the extraction page
    ([`MappingPage`][tether.gui.mapping_page.MappingPage]).

    [`make_map`][tether.gui.calibration.ChannelMapActions.make_map] and
    [`extract_with_map`][tether.gui.calibration.ChannelMapActions.extract_with_map]
    start their command on the background worker and return at once; the outcome is
    applied on the main thread, and is then
    [`last_result`][tether.gui.calibration.ChannelMapActions.last_result].
    Create this on the main thread, after the ``QApplication``.
    """

    def __init__(
        self,
        *,
        status: Callable[[str], None],
        open_project: Callable[[Path], object],
        window: Any = None,
        indicator: Any = None,
        warning: Callable[[str], None] | None = None,
        folders: DialogFolders | None = None,
        project_path: Callable[[], Path | None] = lambda: None,
        run_write: Callable[..., bool] | None = None,
        curator: Callable[[], str | None] = lambda: None,
        use_map: Callable[[str, Path], object] | None = None,
    ) -> None:
        self._status = status
        self._folders = folders if folders is not None else DialogFolders()
        self._warning = warning if warning is not None else status
        self._open_project = open_project
        self._window = window
        self._map_path: Path | None = None
        self._tasks = TaskService(poll_ms=_POLL_MS, indicator=indicator)
        self._last_result: MapCreateResult | ExtractResult | None = None
        # The dialog that waits for the answer on an over-gate map (#351), or None.
        self._over_gate_dialog: OverGateDialog | None = None
        self._page: MappingPage | None = None  # made when it is first opened (#917)
        self._page_needs = {
            "project_path": project_path,
            "run_write": run_write,
            "curator": curator,
            "use_map": use_map,
        }

    @property
    def mapping_page(self) -> MappingPage | None:
        """The mapping page (#917), ``None`` until it is first opened."""
        return self._page

    @property
    def map_path(self) -> Path | None:
        """The session's channel map file, or ``None`` when none is made or chosen."""
        return self._map_path

    @property
    def busy(self) -> bool:
        """Whether a map or extract command runs, its outcome not yet applied.

        An extraction that waits for the answer on its over-gate map counts (#351).
        """
        return self._tasks.busy or self._over_gate_dialog is not None

    @property
    def over_gate_dialog(self) -> OverGateDialog | None:
        """The dialog that asks about an over-gate map, ``None`` when none waits.

        An [`OverGateDialog`][tether.gui.registration_dialog.OverGateDialog] (#351).
        """
        return self._over_gate_dialog

    @property
    def last_result(self) -> MapCreateResult | ExtractResult | None:
        """The result of the last command that finished, ``None`` when it failed."""
        return self._last_result

    def make_map(
        self,
        source: str | PathLike[str],
        output: str | PathLike[str],
        *,
        overwrite: bool = True,
    ) -> bool:
        """Start making a map file from a bead file; keep it as the session's map.

        Returns whether the command started. When it finishes, the status bar says
        whether the map was made, and a made map becomes the session's map. With
        ``overwrite`` (the save dialog asked first) an existing file at ``output`` is
        replaced, by a complete map only; without it an existing file is refused. A
        map over the RMS gate is still kept, and the status line says it is
        low-confidence.
        """
        return self.run_map(
            MapCreateRequest(source=str(source), output=str(output), overwrite=overwrite)
        )

    def run_map(self, request: MapCreateRequest) -> bool:
        """Start ``request`` as [`make_map`][] does; the mapping page fits with it (#917)."""
        if self._refuse_while_busy("Channel map"):
            return False
        self._status(f"Making channel map {Path(request.output).name}…")
        return self._start(request, request, "Making channel map", self._finish_make_map)

    def choose_map(self, path: str | PathLike[str]) -> Path | None:
        """Keep an existing ``.npz`` map file as the session's map.

        The file is read when a movie is extracted with it, and a file that is not a
        usable map is refused there with the reason. Refused while a command runs.
        """
        if self._refuse_while_busy("Choose channel map"):
            return None
        path = Path(path)
        if path.suffix.lower() != ".npz" or not path.is_file():
            self._status(f"Channel map not chosen: {path.name} is not a .npz map file")
            return None
        self._map_path = path
        self._status(f"Channel map: {path.name}")
        return path

    def extract_with_map(self, movie: str | PathLike[str], output: str | PathLike[str]) -> bool:
        """Start extracting ``movie`` into a new ``output`` project with the session's map.

        Returns whether the command started. The extraction reloads the saved map file
        (``map_path``), so the movie is split and registered as the map says. When it
        finishes, the new project is opened in the shell; when the shell cannot open it
        then (an idealization is running, say), the status line says the project is
        saved but not opened. An existing ``output`` is refused, never replaced.

        A map over its RMS gate writes nothing and asks the user first (PRD §7.1, #351):
        import a ``.tmap`` in its place, accept the movie with a flag, or abort it
        ([`over_gate_dialog`][tether.gui.calibration.ChannelMapActions.over_gate_dialog]).

        The status line carries the extraction's warnings: a map over its RMS gate that the
        user accepted (the molecules are tagged ``low-confidence-registration``) and halves
        that look swapped (the advisory donor-side check, ADR-0070).
        """
        if self._refuse_while_busy("Extract"):
            return False
        if self._map_path is None:
            self._status("Extract: make or choose a channel map first")
            return False
        request = ExtractRequest(
            movie=str(movie),
            output=str(output),
            map_path=str(self._map_path),
            refuse_over_gate=True,
        )
        return self._run_extraction(request)

    def _run_extraction(self, request: ExtractRequest) -> bool:
        """Start ``request``, which applies a map file or a ``.tmap``."""
        name = Path(request.movie).name
        self._status(f"Extracting {name} with channel map {_map_of(request).name}…")
        return self._start(request, request, f"Extracting {name}", self._finish_extract)

    def close(self) -> None:
        """Forget a running command without applying its outcome, and stop the worker.

        The command itself keeps running until it ends; a map or project it was writing
        is published whole or not at all.
        """
        if self._over_gate_dialog is not None:
            self._over_gate_dialog.dismiss()  # nothing was written, and nothing is
            self._over_gate_dialog = None
        if self._page is not None:
            self._page.close()
            self._page = None
        self._tasks.abandon()
        self._tasks.shutdown()

    # --- the background command -------------------------------------------------

    def _refuse_while_busy(self, feature: str) -> bool:
        if not self.busy:
            return False
        if self._over_gate_dialog is not None:
            self._status(f"{feature} unavailable: {WAITING_TEXT}")
            return True
        self._status(f"{feature} unavailable: wait for the running channel-map command to finish")
        return True

    def _start(
        self,
        request: MapCreateRequest | ExtractRequest,
        context: object,
        label: str,
        on_finished: Callable[[TaskOutcome], None],
    ) -> bool:
        # ``run_service`` is read here, at the call, so a test may replace it.
        task = self._tasks.start(
            run_service, request, context=context, label=label, on_finished=on_finished
        )
        return task is not None

    def _finish_make_map(self, outcome: TaskOutcome) -> None:
        self._show_made_map(outcome)
        if self._page is not None:
            self._page.fit_finished(outcome)

    def _show_made_map(self, outcome: TaskOutcome) -> None:
        from tether.gui.tasks import TaskState

        if outcome.state is not TaskState.DONE:
            self._last_result = None
            self._status(f"Channel map not made: {outcome.error}")
            return
        result: MapCreateResult = outcome.value
        self._last_result = result
        self._map_path = result.path
        note = " (low confidence: over the RMS gate)" if result.low_confidence else ""
        self._status(
            f"Channel map {result.path.name}: RMS {result.rms_residual:.3f} px over "
            f"{result.n_pairs} bead pairs{note}"
        )

    def _finish_extract(self, outcome: TaskOutcome) -> None:
        from tether.gui.tasks import TaskState

        request: ExtractRequest = outcome.context
        if isinstance(outcome.error, OverGateRefused):
            self._last_result = None
            self._ask_over_gate(request, outcome.error)
            return
        if outcome.state is not TaskState.DONE:
            self._last_result = None
            self._status(f"Extraction failed: {window_error(outcome.error)}")
            return
        result: ExtractResult = outcome.value
        self._last_result = result
        summary = result.summary
        opened = self._open_project(summary.output_path)
        where = summary.output_path.name
        if opened is None:  # the shell refused or failed the open; the movie is saved
            where += " (saved, not opened: use File > Open project once the shell is free)"
        warnings = _extraction_warnings(summary)
        post = self._warning if warnings else self._status
        post(
            f"Extracted {summary.n_molecules} molecule(s) with channel map "
            f"{_map_of(request).name} -> {where}{warnings}"
        )

    def _ask_over_gate(self, request: ExtractRequest, refused: OverGateRefused) -> None:
        """Ask what to do with the movie, whose channel map is over its gate (#351)."""
        self._status(waiting_text(request.movie))
        dialog = self._over_gate_dialog = OverGateDialog(
            refused,
            request.movie,
            on_choice=partial(self._answer_over_gate, request, refused),
            open_mapping=self.open_mapping,
            parent=self._window,
        )
        dialog.open()

    def _answer_over_gate(
        self,
        request: ExtractRequest,
        refused: OverGateRefused,
        choice: OverGateChoice,
        tmap: str | None,
    ) -> None:
        """Carry out the user's choice: run the changed request, or say why nothing ran.

        The session's channel map does not change: the answer counts for this movie only.
        """
        self._over_gate_dialog = None
        answered = answered_request(request, choice, tmap)
        if answered is None:
            self._status(aborted_text(request.movie, refused))
            return
        self._run_extraction(answered)

    # --- dialogs ----------------------------------------------------------------

    def open_mapping(self) -> MappingPage:
        """Open the mapping page, as it was left, and return it (#917)."""
        if self._page is None:
            self._page = MappingPage(
                fit=self.run_map,
                choose_output=self._ask_map_file,
                status=self._status,
                window=self._window,
                **self._page_needs,
            )
        self._page.show()
        return self._page

    def make_map_dialog(self) -> None:
        """Menu entry: open the mapping page, which asks for the bead file and the map file."""
        self.open_mapping()

    def _ask_map_file(self, source: str) -> tuple[str, bool] | None:
        """Ask for the map file, named after ``source``; ``None`` when none is given.

        The second value is whether an existing file may be replaced. The dialog is the
        mapping page's own, so that the page and not the main window is behind it.
        """
        output = self._save_name(
            "channel_map",
            "Save channel map",
            source,
            ".npz",
            _MAP_FILTER,
            parent=None if self._page is None else self._page.dialog,
        )
        if not output:
            return None
        # The dialog asked before replacing the name it returned; a name the suffix
        # changes was never asked about, so an existing file there is refused.
        asked = output.lower().endswith(".npz")
        return (output if asked else f"{output}.npz"), asked

    def choose_map_dialog(self) -> None:  # pragma: no cover - interactive file dialog
        """Menu entry: pick an existing map file."""
        from pyqtgraph.Qt import QtWidgets

        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self._window, "Choose channel map", "", _MAP_FILTER
        )
        if not path:
            self._status("Choose channel map cancelled")
            return
        self.choose_map(path)

    def extract_with_map_dialog(self) -> None:  # pragma: no cover - interactive file dialog
        """Menu entry: pick a movie and a new project name, then extract with the map."""
        from pyqtgraph.Qt import QtWidgets

        if self._map_path is None:
            self._status("Extract: make or choose a channel map first")
            return
        movie, _ = QtWidgets.QFileDialog.getOpenFileName(
            self._window, "Movie to extract", "", _movie_filter()
        )
        if not movie:
            self._status("Extract cancelled")
            return
        output = self._save_name("project", "New project", movie, ".tether", _TETHER_FILTER)
        if not output:
            self._status("Extract cancelled")
            return
        if not output.lower().endswith(".tether"):
            output += ".tether"
        self.extract_with_map(movie, output)

    def _save_name(
        self, kind: str, title: str, source: str, suffix: str, filters: str, parent: Any = None
    ) -> str:
        """Ask for the file to save, named after ``source``, in the folder of ``folders``.

        The dialog starts in the open project's folder, else the last folder of ``kind``,
        else the work folder (#1945), never in the folder of ``source`` unless it is one of
        those. A chosen file's folder is remembered for the next dialog of ``kind``. ``parent``
        is the window that asks, the main window by default.
        """
        from pyqtgraph.Qt import QtWidgets

        name = Path(source).with_suffix(suffix).name
        output, _ = QtWidgets.QFileDialog.getSaveFileName(
            self._window if parent is None else parent,
            title,
            self._folders.suggest(kind, name),
            filters,
        )
        if output:
            self._folders.remember(kind, output)
        return output


def _map_of(request: ExtractRequest) -> Path:
    """Return the channel map that ``request`` applies: its ``.tmap``, else its map file."""
    return Path(request.tmap or request.map_path or "")


def _extraction_warnings(summary: ExtractionSummary) -> str:
    """Return the status-line warnings of one extraction, ``""`` when it has none."""
    notes = []
    if summary.low_confidence_registration:
        gate = "its" if summary.rms_gate is None else f"the {summary.rms_gate:g} px"
        notes.append(
            f"low confidence: RMS {summary.rms_residual:.3f} px is over {gate} gate, "
            "molecules tagged 'low-confidence-registration'"
        )
    check = summary.donor_side_check
    if check is not None and check.swapped:
        notes.append(
            f"donor and acceptor halves look swapped ({check.n_swapped} of "
            f"{check.n_events} bleach events); check the channel order of the map"
        )
    return "".join(f"; warning: {note}" for note in notes)
