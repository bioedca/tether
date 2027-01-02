# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The **Queue** view of the Prepare section: many movies extracted into one project (#645).

[`ExtractionQueue`][] is a table with one row for each movie. **Start the queue** runs the rows
through the ``batch`` service command ([`tether.services.batch.run`][]), the run of
``tether batch --into``: one movie after another, each on its own, so a movie that fails stops
no other. The registration, the geometry steps and the options are those of the extraction page,
the same for each movie, and so are its condition and its frame time when the page has them
(#2644). A movie pair of the Import dock is one row, named by its two files (#2761). The project
is the one the page puts a movie into: the open project, under the lock that the window holds on
it, or one that the user names.

* A row says ``waiting``, ``running`` with the stage of the extraction, ``done``, ``flagged``
  or ``failed``, and why ([`row_after`][]). A stage that the run deferred shows on each row.
* A registration over its gate asks nothing here: the choice **Registration over the gate**
  keeps the movie with a flag or leaves it out, as ``tether batch --policy`` does.
* The project is the checkpoint: a movie that it holds is skipped. **Start the queue** takes
  the rows that are not complete, and **Retry failed** the failed ones only.
* A queue that is not complete is kept as a recipe file ([`queue_path`][]) beside the
  preferences, with its settings. The next window shows it again, and **Start the queue** goes
  on with it. **Save as recipe…** writes the same file for ``tether run``.

The view starts no task: the page runs the request that it gives. The module imports no Qt at
import time; the class imports it when it is built.
"""

from __future__ import annotations

import contextlib
import dataclasses
import os
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from tether.gui.messages import EmptyState
from tether.gui.preferences import DialogFolders
from tether.services.base import ServiceError

if TYPE_CHECKING:
    from tether.gui.tasks import CancelToken, ProgressReport, TaskOutcome
    from tether.project.batch import BatchSummary, MovieJob, MovieResult
    from tether.services.batch import BatchRequest

__all__ = [
    "DONE",
    "FAILED",
    "FLAGGED",
    "NO_MOVIES_TEXT",
    "QUEUE_TEXT",
    "RUNNING",
    "WAITING",
    "ExtractionQueue",
    "QueueResult",
    "QueueRow",
    "QueueWatch",
    "end_text",
    "page_values_text",
    "queue_path",
    "row_after",
    "run_queue",
]

WAITING, RUNNING, DONE, FLAGGED, FAILED = "waiting", "running", "done", "flagged", "failed"

#: What the view is for, over its table.
QUEUE_TEXT = (
    "Extract many movies into one project, one after another, with the registration, the "
    "geometry steps and the options of this page. Check them on one movie with Preview first. "
    "Each movie gets the name in Condition; if it is empty, each keeps the condition of its file "
    "name. A movie whose file records no frame time gets the one that you typed. The queue skips "
    "a movie that the project holds already. After the last movie, Tether corrects the project."
)
#: The empty state of the table.
NO_MOVIES_TEXT = "No movie is in the queue. Add movies or a folder of movies."
_OVER_GATE = "Registration over the gate: its molecules are tagged low-confidence-registration"
_SWAPPED = "The donor and acceptor halves look swapped: the summary has the evidence"
_POLICIES = (("warn", "Keep the movie with a flag"), ("fail", "Leave the movie out"))
#: The end of a row whose project waits for an idealization that this computer cannot do now.
_NO_SIDECAR = "Idealize deferred: the sidecar is not available"
#: What the user can do then, over the buttons.
_NO_SIDECAR_REMEDY = (
    "The project is corrected, but not idealized: the sidecar, the separate environment that "
    "every fit runs in, is not available. To idealize, open the project and choose Process → "
    "Idealize project… in Curate and correct. Locate… in that dialog finds the sidecar; the "
    "install guide says how to install it."
)
_IN_THE_PROJECT = {
    "correct": "In the project, but not corrected: ",
    "idealize": "In the project, but not idealized: ",
}
_POLL_MS = 100
#: The height of the table; it scrolls, as the queue can hold hundreds of movies.
_TABLE_PX = 260


@dataclasses.dataclass(frozen=True)
class QueueRow:
    """One movie of the queue: its state, why, and the molecules that the run added.

    ``complete`` says that the queue can do no more for it, so **Start the queue** leaves it out.
    ``no_sidecar`` says that its project is not idealized, as the sidecar is not available.
    ``flag`` is what the user must look at in a movie that is in the project; it stays when a
    later run skips the movie. ``acceptor`` is the acceptor file of a movie pair, whose donor
    file is ``movie`` (#2761).
    """

    movie: Path
    state: str = WAITING
    detail: str = ""
    molecules: int | None = None
    complete: bool = False
    flag: str = ""
    no_sidecar: bool = False
    acceptor: Path | None = None

    @property
    def files(self) -> tuple[Path, ...]:
        """The movie file, or the donor and the acceptor file of a pair."""
        return (self.movie,) if self.acceptor is None else (self.movie, self.acceptor)


def _request_inputs(rows: Sequence[QueueRow]) -> dict[str, tuple[str, ...]]:
    """Return the ``movies`` and the ``pairs`` of a ``batch`` request for ``rows``."""
    pairs = [row.files for row in rows if row.acceptor is not None]
    return {
        "movies": tuple(str(row.movie) for row in rows if row.acceptor is None),
        "pairs": tuple(str(path) for files in pairs for path in files),
    }


def _pairs_refusal(request: BatchRequest) -> str:
    """Return why the movie pairs of ``request`` cannot get its settings, or ``""`` (#2761)."""
    if not request.pairs:
        return ""
    if request.tmap is not None:
        return "a Deep-LASI .tmap splits one frame, so it is not for a movie pair"
    if request.channel_layout is not None or request.donor_side != "left":
        return (
            "a channel layout and the right donor half are not for a movie pair. Put the pairs "
            "in a queue of their own"
        )
    return ""


def queue_path() -> Path:
    """Return the file that keeps a queue which is not complete, beside the preferences."""
    from tether.gui.preferences import preferences_path

    return preferences_path().with_name("extraction-queue.json")


def row_after(row: QueueRow, result: MovieResult) -> QueueRow:
    """Return ``row`` with the outcome of its movie in a run of the queue.

    A stage of the project (correction, idealization) that failed or was deferred shows on the
    row of each movie of the run, because ``tether batch`` gives it to each of them too.
    """
    from tether.services.batch import only_the_sidecar_is_missing

    molecules = result.n_molecules if result.n_molecules is not None else row.molecules
    flags = [text for text in (row.flag,) if text]
    if result.low_confidence and _OVER_GATE not in row.flag:
        flags.append(_OVER_GATE)
    if result.donor_side_swapped and _SWAPPED not in row.flag:
        flags.append(_SWAPPED)
    flag = ". ".join(flags)
    row = QueueRow(row.movie, molecules=molecules, flag=flag, acceptor=row.acceptor)
    if result.failures:
        failed = result.failures[0]
        stage, error = failed.stage, failed.window_error or failed.error
        why = f"{_IN_THE_PROJECT.get(stage, '')}{error}"
        return dataclasses.replace(row, state=FAILED, detail=why)
    blocked = [stage.detail for stage in result.stages.values() if stage.status == "blocked"]
    if blocked:  # another writer replaced the project, which no longer holds the movie
        return dataclasses.replace(row, state=FAILED, detail=f"Not corrected: {blocked[0]}")
    notes = [row.flag] if row.flag else []
    if result.stages["extract"].status == "skipped":
        notes.append("Already in the project")
    # Another run of the queue cannot help then, so the movie is complete.
    no_sidecar = only_the_sidecar_is_missing(result)
    if no_sidecar:
        notes.append(_NO_SIDECAR)
    else:
        notes += [
            f"{name.capitalize()} deferred: {result.stages[name].detail}"
            for name in result.deferred
        ]
    return dataclasses.replace(
        row,
        state=FLAGGED if row.flag else DONE,
        detail=". ".join(notes),
        # A result without the stages of the project is from a run cancelled before them.
        complete="correct" in result.stages and (no_sidecar or not result.deferred),
        no_sidecar=no_sidecar,
    )


def end_text(rows: Sequence[QueueRow], project: Path, *, cancelled: bool) -> str:
    """Return the one line that says how a run of the queue ended.

    Movies that failed are named before the first colon, so the window holds the line as an
    error until the user has seen it.
    """
    counts = {state: sum(row.state == state for row in rows) for state in (FLAGGED, FAILED)}
    into = counts[FLAGGED] + sum(row.state == DONE for row in rows)
    end = "cancelled" if cancelled else "finished"
    failed = f", {counts[FAILED]} movie(s) failed" if counts[FAILED] else ""
    text = f"Extraction queue {end}{failed}: {into} of {len(rows)} movie(s) in {project.name}"
    if counts[FLAGGED]:
        text += f", {counts[FLAGGED]} flagged"
    if any(not row.complete and row.state in (DONE, FLAGGED) for row in rows):
        text += ". The project stages are not complete: Start the queue does them"
    elif any(row.no_sidecar for row in rows):
        text += ". Not idealized: the sidecar is not available"
    return text


def page_values_text(request: BatchRequest) -> str:
    """Return the line that names the page's values in ``request``, or ``""`` for none (#2644).

    They are the channel map file, the geometry steps, the condition and the frame time. A
    queue that goes on has the values of its first run, and the page can show others by then.
    """
    from tether.gui.extraction import steps_text

    values = []
    if request.map_path is not None:
        values.append(f"the channel map file {Path(request.map_path).name}")
    steps = steps_text(vars(request))
    if steps:
        values.append(f"the geometry steps ({steps})")
    if request.condition is not None:
        values.append(f"the condition {request.condition}")
    if request.frame_time is not None:
        values.append(f"the frame time {request.frame_time:g} s where the file records none")
    return f"Its movies get {', '.join(values)}." if values else ""


class QueueWatch:
    """What a run of the queue tells the view: a batch observer on the worker thread.

    ``rows`` holds one [`QueueRow`][] for each movie of the run. Each value is replaced whole,
    so the main thread reads it with no lock. ``on_stage(name, done, total)`` gets the stages of
    each extraction and of the project, and ``on_movies(done, total)`` the movies done.
    """

    def __init__(self, rows: Iterable[QueueRow]) -> None:
        self.rows = {row.movie: row for row in rows}
        self.on_stage: Callable[[str, int, int], None] = lambda *_: None
        self.on_movies: Callable[[int, int], None] = lambda *_: None
        self._movie: Path | None = None
        self._idealize = False

    def run_started(self, *, idealize: bool, **_setup: Any) -> None:
        """Note whether the project is idealized after its correction."""
        self._idealize = idealize

    def event(self, record: Mapping[str, Any]) -> None:
        """Follow the project from its correction to its idealization."""
        if self._idealize and record["movie"] == "(batch)" and record["stage"] == "correct":
            self.on_stage("idealize", 1, 2)

    def movie_started(self, index: int, total: int, job: MovieJob) -> None:
        """Show the movie as running."""
        self._movie = job.movie_path
        row = self.rows[job.movie_path]
        self.rows[job.movie_path] = dataclasses.replace(row, state=RUNNING, detail="")
        self.on_movies(index - 1, total)

    def extract_stage(self, name: str, done: int, total: int) -> None:
        """Show the stage of the running movie on its row."""
        from tether.gui.extraction import STAGE_TEXTS

        self.on_stage(name, done, total)
        assert self._movie is not None  # noqa: S101 - a movie started first
        self.rows[self._movie] = dataclasses.replace(
            self.rows[self._movie], detail=f"{STAGE_TEXTS[name]}…"
        )

    def movie_finished(self, index: int, total: int, result: MovieResult) -> None:
        """Show the outcome of the movie, whose project stages come after the last movie."""
        movie = result.job.movie_path
        self.rows[movie] = row_after(self.rows[movie], result)
        self.on_movies(index, total)
        if index == total:
            self.on_stage("correct", 0, 1 + self._idealize)


@dataclasses.dataclass(frozen=True)
class QueueResult:
    """What a run of the queue made: its summary, a cancelled run included.

    ``reconciliation`` is always ``None``: the queue skips a movie that the project holds, so
    the window has no new trace generation to show after it.
    """

    summary: BatchSummary
    reconciliation: None = None


def run_queue(
    request: BatchRequest,
    watch: QueueWatch,
    guard: Callable[[], None] | None = None,
    *,
    cancel: CancelToken,
    progress: ProgressReport,
) -> QueueResult:
    """Run ``request`` on a worker thread; ``guard`` is the window's check of its lock."""
    from tether.services.batch import run

    watch.on_movies = progress.report
    return QueueResult(run(request, progress=watch, guard=guard, cancel=cancel).summary)


class ExtractionQueue:
    """The view: the table of the movies, their run, its summary and the resume of a queue.

    ``status`` shows one line in the window. ``settings(rows)`` returns the ``batch`` fields of
    the registration, the steps, the options, the condition and the frame time of the page, or
    ``None`` after the page said why not;
    ``destination()`` returns the project for the movies, or ``None`` when the user names none.
    ``run(request, watch, done)`` starts the run, which tells ``watch`` its progress, and returns
    whether it started; ``done(outcome)`` then returns the line of its end. ``import_movies``
    returns the movies of the Import dock, each with its acceptor file or ``None``; without it
    there is no **Add from Import**.
    ``open_project`` opens the project when the queue has ended.
    """

    def __init__(
        self,
        *,
        status: Callable[[str], None],
        settings: Callable[[Sequence[QueueRow]], dict[str, Any] | None],
        destination: Callable[[], Path | None],
        run: Callable[[BatchRequest, QueueWatch, Callable[[TaskOutcome], str]], bool],
        import_movies: Callable[[], Sequence[tuple[Path, Path | None]]] | None = None,
        open_project: Callable[[Path], object] | None = None,
        folders: DialogFolders | None = None,
        window: Any = None,
    ) -> None:
        self._status = status
        self._settings = settings
        self._destination = destination
        self._run = run
        self._import_movies = import_movies
        self._open_project = open_project
        self._folders = folders if folders is not None else DialogFolders()
        self._window = window
        self._rows: list[QueueRow] = []
        self._shown: list[QueueRow] = []
        # The project that the queue goes into once it has run, and the request it goes on with
        # after a restart of the application.
        self._into: Path | None = None
        self._saved: BatchRequest | None = None
        self._request: BatchRequest | None = None
        self._watch: QueueWatch | None = None
        self._build()
        self._restore()

    # --- widgets ------------------------------------------------------------------

    def _build(self) -> None:
        from pyqtgraph.Qt import QtCore, QtWidgets

        from tether.gui.extraction import _form_widgets
        from tether.gui.import_page import _table

        widgets = _form_widgets()
        self._widget = widgets.Column()
        layout = QtWidgets.QVBoxLayout(self._widget)
        layout.addWidget(_wrapped(QUEUE_TEXT))
        grid = QtWidgets.QGridLayout()
        actions = [("Add movies…", self._movies_dialog), ("Add a folder…", self._folder_dialog)]
        if self._import_movies is not None:
            actions.append(("Add from Import", self.add_from_import))
        actions += [("Remove", self.remove_selected), ("Clear", self.clear)]
        for index, (text, slot) in enumerate(actions):
            grid.addWidget(self._button(text, slot), *divmod(index, 2))
        layout.addLayout(grid)
        self._policy = QtWidgets.QComboBox()
        for value, text in _POLICIES:
            self._policy.addItem(text, value)
        self._policy.setAccessibleName("Registration over the gate")
        gate = QtWidgets.QLabel("Registration over the gate")
        gate.setBuddy(self._policy)
        layout.addWidget(gate)
        layout.addWidget(self._policy)
        self._idealize = QtWidgets.QCheckBox("Idealize the corrected project")
        self._idealize.setChecked(True)
        layout.addWidget(self._idealize)
        self._note = _wrapped("")
        layout.addWidget(self._note)
        self._start_button = self._button("Start the queue", self.start)
        self._retry_button = self._button("Retry failed", self.retry_failed)
        self._recipe_button = self._button("Save as recipe…", self._recipe_dialog)
        layout.addWidget(
            widgets.Buttons(self._start_button, self._retry_button, self._recipe_button)
        )
        # The table comes after the buttons, so a long page never hides **Start the queue**.
        self._empty = EmptyState("Empty queue")
        layout.addWidget(self._empty.widget)
        self._table = _table(("Movie", "State", "Molecules", "Detail"), "Extraction queue")
        self._table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.ExtendedSelection)
        # The names of one experiment differ at their ends, so a long one is cut in the middle.
        self._table.setTextElideMode(QtCore.Qt.TextElideMode.ElideMiddle)
        self._table.setColumnWidth(0, 110)
        for column in (1, 2):
            self._table.horizontalHeader().setSectionResizeMode(
                column, QtWidgets.QHeaderView.ResizeMode.ResizeToContents
            )
        self._table.setFixedHeight(_TABLE_PX)
        layout.addWidget(self._table)
        self._summary_box = QtWidgets.QGroupBox("Queue summary")
        summary_layout = QtWidgets.QVBoxLayout(self._summary_box)
        self._summary = QtWidgets.QPlainTextEdit()
        self._summary.setReadOnly(True)
        self._summary.setTabChangesFocus(True)
        self._summary.setAccessibleName("Queue summary")
        self._summary.setMinimumHeight(120)
        summary_layout.addWidget(self._summary)
        summary_row = QtWidgets.QHBoxLayout()
        summary_row.addWidget(self._button("Save summary…", self._summary_dialog))
        self._open_button = self._button("Open in Curate", self.open_project)
        if self._open_project is None:
            self._open_button.setHidden(True)
        summary_row.addWidget(self._open_button)
        summary_row.addStretch(1)
        summary_layout.addLayout(summary_row)
        self._summary_box.setHidden(True)
        layout.addWidget(self._summary_box)
        layout.addStretch(1)
        self._timer = QtCore.QTimer(self._widget)
        self._timer.setInterval(_POLL_MS)
        self._timer.timeout.connect(self._follow)

    @staticmethod
    def _button(text: str, slot: Callable[[], object]) -> Any:
        from pyqtgraph.Qt import QtWidgets

        button = QtWidgets.QPushButton(text)
        button.clicked.connect(lambda: slot())
        return button

    @property
    def widget(self) -> Any:
        """The view, a ``QWidget`` of the Prepare views."""
        return self._widget

    @property
    def rows(self) -> tuple[QueueRow, ...]:
        """The movies of the queue, in the order of the run."""
        return tuple(self._rows)

    @property
    def table(self) -> Any:
        """The ``QTableWidget``: movie, state, molecules, detail."""
        return self._table

    @property
    def note(self) -> str:
        """The line over the buttons: the project of the queue, and what a resume does."""
        return self._note.text()

    @property
    def policy_combo(self) -> Any:
        """**Registration over the gate**: keep the movie with a flag, or leave it out."""
        return self._policy

    @property
    def idealize_box(self) -> Any:
        """**Idealize the corrected project**, on by default."""
        return self._idealize

    @property
    def start_button(self) -> Any:
        """**Start the queue**."""
        return self._start_button

    @property
    def retry_button(self) -> Any:
        """**Retry failed**, shown while a movie of the queue has failed."""
        return self._retry_button

    @property
    def summary_text(self) -> str:
        """The summary of the last run: that of ``tether batch``, with the words of the window."""
        return self._summary.toPlainText()

    @property
    def running(self) -> bool:
        """Whether the queue runs."""
        return self._watch is not None

    def _show(self) -> None:
        """Show the rows, and the controls that act on them."""
        from pyqtgraph.Qt import QtWidgets

        table = self._table
        table.setRowCount(len(self._rows))
        for number, row in enumerate(self._rows):
            if number < len(self._shown) and self._shown[number] == row:
                continue
            count = "" if row.molecules is None else str(row.molecules)
            tips = ("\n".join(map(str, row.files)), "", "", row.detail)
            name = " + ".join(path.name for path in row.files)
            for column, text in enumerate((name, row.state, count, row.detail)):
                item = QtWidgets.QTableWidgetItem(text)
                item.setToolTip(tips[column])
                table.setItem(number, column, item)
        self._shown = list(self._rows)
        table.setHidden(not self._rows)
        if self._rows:
            self._empty.hide()
        else:
            self._empty.show(NO_MOVIES_TEXT)
        self._retry_button.setHidden(self.running or all(row.state != FAILED for row in self._rows))
        note = "" if self._into is None else f"The movies go into {self._into}."
        if self._saved is not None:
            note += (
                " This queue is not complete. Start the queue goes on with the registration and "
                "the options that it had; Clear drops them."
            )
            note += f" {page_values_text(self._saved)}".rstrip()
        elif not self.running and any(row.no_sidecar for row in self._rows):
            note += f" {_NO_SIDECAR_REMEDY}"
        self._note.setText(note.strip())
        self._note.setHidden(not note)

    # --- the movies ---------------------------------------------------------------

    def _refuse_while_running(self, what: str) -> bool:
        if self.running:
            self._status(f"{what}: wait for the queue, or cancel it first")
        return self.running

    def add(
        self, paths: Iterable[str | Path], pairs: Iterable[tuple[str | Path, str | Path]] = ()
    ) -> bool:
        """Add movie files, the movies of folders and movie pairs; return whether they were added.

        Each of ``pairs`` is a donor and an acceptor file (#2761). A movie that is in the queue
        keeps its row, and a pair with a missing file gives way to a new row of its other file.
        The rows are in the order of the run.
        """
        from tether.services.batch import movie_inputs

        if self._refuse_while_running("Movies not added"):
            return False
        rows = {row.files: row for row in self._rows}
        try:
            found = movie_inputs([os.path.abspath(path) for path in paths])
            # A movie of the queue that is gone now stays on its row: only the run needs it.
            gone = [row for row in self._rows if not all(path.is_file() for path in row.files)]
            new = [QueueRow(movie) for movie, _ in found]
            new += [
                QueueRow(Path(os.path.abspath(donor)), acceptor=Path(os.path.abspath(acceptor)))
                for donor, acceptor in pairs
            ]
            here = [row for row in self._rows if row not in gone]
            inputs = _request_inputs([*here, *(row for row in new if row.files not in rows)])
            movies = movie_inputs(inputs["movies"], inputs["pairs"])
        except ServiceError as exc:
            self._status(f"Movies not added: {exc}")
            return False
        found_rows = [QueueRow(movie, acceptor=acceptor) for movie, acceptor in movies]
        self._rows = [rows.get(row.files, row) for row in found_rows]
        # A pair with a missing file gives way to a new row of its other file.
        taken = {path for row in self._rows for path in row.files}
        self._rows += [row for row in gone if taken.isdisjoint(row.files)]
        self._keep()
        self._show()
        self._say_how_many()
        return True

    def add_from_import(self) -> bool:
        """Add the movies and the movie pairs of the Import dock, as **Add from Import** does.

        The layout and the steps applied to a movie there are not used: those of this page are
        the same for each movie of the queue.
        """
        movies = [] if self._import_movies is None else self._import_movies()
        if not movies:
            self._status("Movies not added: the Import dock has no movie")
            return False
        return self.add(
            [movie for movie, acceptor in movies if acceptor is None],
            [(movie, acceptor) for movie, acceptor in movies if acceptor is not None],
        )

    def remove_selected(self) -> bool:
        """Remove the selected rows; a movie that is in the project stays there."""
        if self._refuse_while_running("Movies not removed"):
            return False
        chosen = {index.row() for index in self._table.selectionModel().selectedRows()}
        if not chosen:
            self._status("Movies not removed: select one or more rows first")
            return False
        self._rows = [row for number, row in enumerate(self._rows) if number not in chosen]
        self._table.clearSelection()
        if not self._rows:
            return self.clear()
        self._keep()
        self._show()
        self._say_how_many()
        return True

    def _say_how_many(self) -> None:
        self._status(f"The extraction queue has {len(self._rows)} movie(s)")

    def clear(self) -> bool:
        """Empty the queue, and drop its project and its saved settings."""
        if self._refuse_while_running("Extraction queue not cleared"):
            return False
        self._rows = []
        self._into = self._saved = self._request = None
        self._summary_box.setHidden(True)
        self._keep()
        self._show()
        self._say_how_many()
        return True

    # --- the run ------------------------------------------------------------------

    def start(self) -> bool:
        """Run each movie that is not complete; return whether the run started."""
        return self._start([row for row in self._rows if not row.complete])

    def retry_failed(self) -> bool:
        """Run the failed movies only; return whether the run started."""
        return self._start([row for row in self._rows if row.state == FAILED])

    def _start(self, rows: list[QueueRow]) -> bool:
        if self._refuse_while_running("Extraction queue not started"):
            return False
        if not rows:
            why = "each movie is complete" if self._rows else "add movies first"
            self._status(f"Extraction queue not started: {why}")
            return False
        request = self.request(rows)
        if request is None:
            return False
        # A movie that is gone fails its own row, not the run.
        gone = [row for row in rows if not all(path.is_file() for path in row.files)]
        self._replace(
            QueueRow(
                row.movie,
                FAILED,
                "The movie file is not there" if row.acceptor is None else "A file is not there",
                acceptor=row.acceptor,
            )
            for row in gone
        )
        rows = [row for row in rows if row not in gone]
        if not rows:
            self._status("Extraction queue not started: no movie file of the queue is there")
            self._show()
            return False
        request = dataclasses.replace(request, **_request_inputs(rows))
        self._watch = QueueWatch(dataclasses.replace(row, state=WAITING) for row in rows)
        # Only a run that starts fixes the project: a refused one leaves the choice open.
        before, self._into = self._into, Path(str(request.into))
        if not self._run(request, self._watch, self._finished):
            self._watch, self._into = None, before
            self._show()
            return False
        # Kept while it runs, so that a window that closes in the middle resumes it.
        self._request = request
        self._keep()
        self._summary_box.setHidden(True)
        self._timer.start()
        self._follow()
        return True

    def request(self, rows: Sequence[QueueRow] | None = None) -> BatchRequest | None:
        """Return the ``batch`` request of ``rows`` (every row by default), or ``None``.

        The user names the project when the queue has none yet; the queue does not keep it, as
        only a run fixes it. ``None`` comes after a line that says why, or when the user names
        none.
        """
        from tether.gui.idealize_project import located_sidecar
        from tether.services.batch import BatchRequest

        rows = self._rows if rows is None else rows
        if not rows:
            self._status("The extraction queue is not ready: add movies first")
            return None
        if self._saved is None:
            values = self._settings(rows)
            if values is None:
                return None
            into = self._into or self._destination()
            if into is None:
                return None
            request = BatchRequest(movies=(), into=str(into), **values)
        else:
            request = self._saved
        request = dataclasses.replace(request, **_request_inputs(rows))
        why = _pairs_refusal(request)
        if why:
            self._status(f"Extraction queue not started: {why}")
            return None
        sidecar = located_sidecar()
        return dataclasses.replace(
            request,
            policy=self._policy.currentData(),
            idealize=self._idealize.isChecked(),
            sidecar_python=None if sidecar is None else str(sidecar),
        )

    def _replace(self, rows: Iterable[QueueRow]) -> None:
        new = {row.movie: row for row in rows}
        self._rows = [new.get(row.movie, row) for row in self._rows]

    def _follow(self) -> None:
        """Show how far the run is; a timer calls this while it goes."""
        if self._watch is not None:
            self._replace(list(self._watch.rows.values()))
            self._show()

    def _finished(self, outcome: TaskOutcome) -> str:
        """Show how the run ended; return its line."""
        from tether.gui.tasks import TaskState
        from tether.services.preview import window_error

        assert self._watch is not None and self._into is not None  # noqa: S101 - it ran
        self._timer.stop()
        rows, self._watch = dict(self._watch.rows), None
        result: QueueResult | None = outcome.value
        if result is not None:
            for ended in result.summary.results:
                movie = ended.job.movie_path
                rows[movie] = row_after(rows[movie], ended)
        # The run ended inside this movie, or before it: it is not in the project.
        for movie, row in rows.items():
            if row.state == RUNNING:
                rows[movie] = QueueRow(movie, acceptor=row.acceptor)
        self._replace(rows.values())
        # Cut with movies in the project: the rest gets the same settings, whatever the page
        # shows by then. With no movie in, there is nothing that the rest must agree with.
        if any(row.state == WAITING for row in rows.values()) and any(
            row.state in (DONE, FLAGGED) or row.molecules is not None for row in self._rows
        ):
            self._saved = self._request
        if result is not None and any(
            ended.stages["idealize"].status in ("done", "skipped")
            for ended in result.summary.results
            if "idealize" in ended.stages
        ):  # the whole project is idealized, so also the movies of an earlier run
            self._rows = [
                dataclasses.replace(
                    row,
                    detail=row.detail.removesuffix(_NO_SIDECAR).removesuffix(". "),
                    no_sidecar=False,
                )
                for row in self._rows
            ]
        self._keep()
        if all(row.complete for row in self._rows):
            self._saved = self._request = None
        if result is not None:
            self._show_summary(result.summary)
        self._show()
        if outcome.state is TaskState.FAILED:
            return f"Extraction queue failed: {window_error(outcome.error)}"
        cancelled = result is None or result.summary.cancelled
        return end_text(self._rows, self._into, cancelled=cancelled)

    def _show_summary(self, summary: BatchSummary) -> None:
        from tether.services.batch import only_the_sidecar_is_missing

        waits = all(only_the_sidecar_is_missing(end) for end in summary.results if end.deferred)
        resume = "the sidecar is not available" if waits else "Start the queue does the rest"
        results = [_in_window_words(result) for result in summary.results]
        summary = dataclasses.replace(summary, results=results)
        self._summary.setPlainText(summary.format_report(resume))
        self._summary_box.setHidden(False)

    def open_project(self) -> object:
        """Open the project of the queue, as **Open in Curate** does."""
        if self._open_project is None or self._into is None:
            return None
        return self._open_project(self._into)

    # --- the resume ---------------------------------------------------------------

    def _keep(self) -> None:
        """Keep the movies of a queue that has run and is not complete, or drop the file."""
        from tether.services.recipe import write_recipe

        left = [row for row in self._rows if not row.complete]
        path = queue_path()
        try:
            if self._request is None or not left:
                path.unlink(missing_ok=True)
                return
            path.parent.mkdir(parents=True, exist_ok=True)
            write_recipe(path, [dataclasses.replace(self._request, **_request_inputs(left))])
        except OSError as exc:
            self._status(f"Extraction queue not kept for a restart: {exc}")

    def _restore(self) -> None:
        """Show the queue that an earlier window did not complete, if there is one."""
        from tether.services.batch import BatchRequest

        path = queue_path()
        request = None
        if path.is_file():
            from tether.services.recipe import read_recipe

            # A file that cannot be read is no queue: the movies are on the disk all the same.
            with contextlib.suppress(ServiceError, OSError, ValueError):
                request = read_recipe(path.resolve()).steps[0].request
        if isinstance(request, BatchRequest) and request.into is not None:
            # The file holds paths from its own real folder, which are read back with "..".
            request = dataclasses.replace(
                request,
                movies=tuple(map(os.path.abspath, request.movies)),
                pairs=tuple(map(os.path.abspath, request.pairs)),
                into=os.path.abspath(request.into),
                tmap=None if request.tmap is None else os.path.abspath(request.tmap),
                map_path=None if request.map_path is None else os.path.abspath(request.map_path),
            )
            self._saved = self._request = request
            self._into = Path(str(request.into))
            self._rows = [QueueRow(Path(movie)) for movie in request.movies]
            files = [Path(path) for path in request.pairs]
            self._rows += [
                QueueRow(donor, acceptor=acceptor)
                for donor, acceptor in zip(files[::2], files[1::2], strict=False)
            ]
            self._rows.sort(key=lambda row: row.movie)  # the order of the run
            self._policy.setCurrentIndex(max(self._policy.findData(request.policy), 0))
            self._idealize.setChecked(request.idealize)
        self._show()

    def save_recipe(self, path: str | Path) -> bool:
        """Write the queue as a recipe for ``tether run``; return whether it was written."""
        from tether.services.recipe import write_recipe

        request = self.request()
        if request is None:
            return False
        try:
            write_recipe(path, [request])
        except OSError as exc:
            self._status(f"Recipe not saved: {exc}")
            return False
        self._show()
        self._status(f"Recipe saved: {Path(path).name}")
        return True

    def save_summary(self, path: str | Path) -> bool:
        """Write the summary of the last run as text; return whether it was written."""
        try:
            Path(path).write_text(self.summary_text + "\n", encoding="utf-8")
        except OSError as exc:
            self._status(f"Summary not saved: {exc}")
            return False
        self._status(f"Summary saved: {Path(path).name}")
        return True

    def close(self) -> None:
        """Stop following the run. The page cancels it, and the kept file resumes it."""
        self._timer.stop()

    # --- dialogs ------------------------------------------------------------------

    def _movies_dialog(self) -> None:  # pragma: no cover - interactive file dialog
        from pyqtgraph.Qt import QtWidgets

        from tether.gui.extraction import movie_filter

        paths, _ = QtWidgets.QFileDialog.getOpenFileNames(
            self._window, "Movies for the queue", "", movie_filter()
        )
        if paths:
            self.add(paths)

    def _folder_dialog(self) -> None:  # pragma: no cover - interactive file dialog
        from pyqtgraph.Qt import QtWidgets

        path = QtWidgets.QFileDialog.getExistingDirectory(self._window, "Folder of movies")
        if path:
            self.add([path])

    def _recipe_dialog(self) -> None:  # pragma: no cover - interactive file dialog
        path = self._save_name("Save the queue as a recipe", "recipe", "queue.json", "*.json")
        if path:
            self.save_recipe(path)

    def _summary_dialog(self) -> None:  # pragma: no cover - interactive file dialog
        name = "queue-summary.txt" if self._into is None else f"{self._into.stem}-summary.txt"
        path = self._save_name("Save the summary", "project", name, "*.txt")
        if path:
            self.save_summary(path)

    def _save_name(  # pragma: no cover - interactive file dialog
        self, title: str, kind: str, name: str, pattern: str
    ) -> str:
        from pyqtgraph.Qt import QtWidgets

        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self._window, title, self._folders.suggest(kind, name), pattern
        )
        return path


def _in_window_words(result: MovieResult) -> MovieResult:
    """Return ``result`` with each error that names a command-line option in window words."""
    stages = {
        name: stage
        if stage.window_error is None
        else dataclasses.replace(stage, error=stage.window_error)
        for name, stage in result.stages.items()
    }
    return dataclasses.replace(result, stages=stages)


def _wrapped(text: str) -> Any:
    from pyqtgraph.Qt import QtCore, QtWidgets

    label = QtWidgets.QLabel(text)
    label.setWordWrap(True)
    label.setTextFormat(QtCore.Qt.TextFormat.PlainText)
    return label
