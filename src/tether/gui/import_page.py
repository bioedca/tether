# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The import page of the Prepare section: add movies, pair, set the layout, repair (#913).

[`ImportPage`][] is the **Import** dock of the Prepare section (FR-WORKFLOW, FR-EXTRACT). The
user:

* **adds movies** with **Add movies…** or by a drop of files on the page. Each movie is read
  once on the background worker, and the page shows its reader, its shape, its pixel type
  and each metadata value with its origin (from the file, from you, or unknown). A frame
  time the file does not record is typed into that table, and then reads *from you* (#1944).
  A file
  that is not added is one line of the message under the page, with what to do when the
  file only stores its frames in a way the in-place reader cannot read (#1940), and the
  reader's own words under **Details**. The page scrolls to that message and puts a frame
  around it, which stays until the next message (#2151);
* **pairs two movies** as the donor and the acceptor files of one acquisition (#909). The
  pair is refused when the frame count, the frame time, the pixel type or the frame size
  differ;
* **sets the channel layout** (#908) and the **frame steps** (#1435), and exchanges the
  donor and the acceptor. Each change shows at once on the frame view, as two outlined
  rectangles on the frame, and is kept only on **Apply**, which applies it to every
  selected movie and names the count and each movie that refused it (#1942). A movie with
  no layout of its own shows the layout last applied, marked as not applied yet. The frame
  view fits the frame when a movie is shown, sets its contrast from the frame, and has a
  black and a white level to change the contrast and a slider to show any frame (#1944),
  which a worker of its own reads, so the window stays live meanwhile (#2041) and the
  label beside the slider names the frame being read (#2205).
  The **Halves** row gives the mean intensity of each half of the frame on show, as the
  layout sets them now, as plain numbers that describe the frame and are no verdict on which
  half is the donor (#1952);
* **sets each geometry step** of a movie (#1437) in one control
  ([`StepsEditor`][tether.gui.geometry_steps.StepsEditor]): the steps of the whole frame before
  the split, and those of each channel after it (#1436), whose images then show below the frame
  view. A **channel map** can split the frame in place of the layout; the frame view then
  outlines the map's channels. A map can bring default frame steps, and the page says whether
  they apply or the movie's own;
* **saves a recipe** (#899) with one ``extract`` step for each applied movie, or **uses a
  movie in the extraction page** beside it, which receives the movie, its layout and a frame
  time typed for it. These two buttons stay in view below the page while it scrolls;
* on the open project, **links a missing source again** (#912) and **gives a missing frame
  time** (#911). A frame time from you shows as *from you, not verified* until **Confirm**.
  Both tables name a file in the first column, and its tooltip gives the whole name (#2300).
  At the Expert detail level ([`set_detail_level`][ImportPage.set_detail_level]) the tooltip
  of a movie in the frame-time table gives the movie id too.

With the keyboard, a line goes around the list, the table or the image view that has the focus,
and Tab brings the whole control into view (#2322).

Every step is a function of [`tether.services.movie_import`][] (ADR-0100), so this page adds
no direct call into the core. The module imports no Qt at import time; the class imports it
when it is built.
"""

from __future__ import annotations

import dataclasses
import math
from pathlib import Path
from typing import TYPE_CHECKING, Any

from tether.gui.geometry_steps import StepsEditor
from tether.gui.messages import Place, RefusalMessage, show_refusal
from tether.services import movie_import as mi
from tether.services.base import RequestRefused, ServiceError

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Sequence

    import numpy as np

    from tether.gui.tasks import TaskOutcome
    from tether.project.core import Project

__all__ = [
    "HALVES_NOTE",
    "IMPORT_GUIDE",
    "ImportEntry",
    "ImportPage",
    "Refusal",
    "half_means",
    "halves_text",
    "refusal_text",
]

#: The interval of the main-thread poll of a running read or link, in ms.
_POLL_MS = 50

#: The line that marks the control with the keyboard focus, and its gap to the control, in px.
_FOCUS_LINE, _FOCUS_GAP = 2, 2

_RECIPE_FILTER = "Tether recipe (*.json);;All files (*)"
_MAP_FILTER = "Channel maps (*.npz *.tmap);;All files (*)"

#: The places of a movie that take geometry steps (#1437), and their words in the page.
_FRAME, _DONOR, _ACCEPTOR = "frame_steps", "donor_recipe", "acceptor_recipe"
_STEP_PLACES = {
    _FRAME: "Whole frame, before the split",
    _DONOR: "Donor channel, after the split",
    _ACCEPTOR: "Acceptor channel, after the split",
}
#: The movie's own frame steps that stand for "no steps" beside a map with default steps.
_NO_STEPS = "none"

#: The guide, and its section, that says how to save a copy Tether reads (#1940).
IMPORT_GUIDE = "docs/how-to/import-movies.md"
_GUIDE_SECTION = "#if-a-movie-is-not-added"

# The memory-map refusal of ``tether.io.movie.MovieReader``: a compressed TIFF, or one whose
# frames are not one block. An uncompressed copy of such a file opens (#1940).
_NOT_MAPPABLE = "is not memory-mappable"

# Each names only the files refused for how they store their frames ({names}), so a file
# refused for another reason in the same batch is not given this remedy.
_STORAGE_WHY = (
    "Tether reads a movie in place, one frame at a time, without loading the whole "
    "file. That needs an uncompressed TIFF that keeps its frames one after another. The "
    "frames of {names} are compressed, or kept in separate pieces."
)
_STORAGE_TODO = (
    "open {names} in Fiji and save a copy{each} with File > Save As > Tiff…, "
    "under a new name. Then add the copy. The guide Import movies shows the steps."
)

#: The metadata row of the frame time, which the user may type when the file records none.
_FRAME_TIME = "Frame time (s)"

#: The percentiles of the frame's values that automatic contrast maps to black and white.
_CONTRAST_PERCENTILES = (0.5, 99.5)

#: The most decimals a contrast field shows, for the narrowest range of values.
_MAX_LEVEL_DECIMALS = 10

#: The line under the mean intensity of the two halves (#1952): a description, never a verdict.
HALVES_NOTE = "These numbers describe the frame. They do not say which half is the donor."

_HIDDEN_LAYOUT = (
    "the movie pair shown hides the layout boxes. Select this movie on its own to see and "
    "apply its layout"
)


@dataclasses.dataclass(frozen=True)
class ImportEntry:
    """One acquisition on the page: one movie, or the two files of a movie pair.

    ``geometry`` holds the applied choices, and ``layout`` and ``frame_steps`` are two of
    them; ``applied`` says whether the user applied them, so a recipe holds only movies the
    user saw on the frame view.
    """

    donor: mi.MovieDescription
    acceptor: mi.MovieDescription | None = None
    geometry: mi.GeometryChoice = mi.GeometryChoice()
    applied: bool = False

    @property
    def layout(self) -> mi.LayoutChoice:
        """The channel layout, which counts when no channel map splits the frame."""
        return self.geometry.layout

    @property
    def frame_steps(self) -> str:
        """The movie's own frame steps, ``""`` for none given."""
        return self.geometry.frame_steps

    @property
    def is_pair(self) -> bool:
        """Whether the entry is a movie pair (two files)."""
        return self.acceptor is not None

    @property
    def name(self) -> str:
        """The label of the entry: the movie, or ``donor + acceptor`` for a pair."""
        if self.acceptor is None:
            return self.donor.name
        return f"{self.donor.name} + {self.acceptor.name}"


@dataclasses.dataclass(frozen=True, eq=False)
class _WantedFrame:
    """One move of the frame slider: the frame it selects, compared by identity.

    A file added again keeps its path, so an equal path and index can still name a frame of
    the old file; only the read started for this very move is shown (#2041).
    """

    path: Path
    index: int


@dataclasses.dataclass(frozen=True)
class Refusal:
    """One file that was not added: the line the page shows, and the reader's words.

    ``storage`` says that the file opens once it is saved again as an uncompressed TIFF
    whose frames are one block: the reader refused how it stores its frames, not what it
    holds.
    """

    name: str
    line: str
    detail: str
    storage: bool = False


def _refusal(path: Path, exc: RequestRefused) -> Refusal:
    causes: list[str] = []
    cause = exc.__cause__
    while cause is not None:
        causes.append(str(cause))
        cause = cause.__cause__
    detail = " <- ".join([str(exc), *causes[1:]])
    if causes and _NOT_MAPPABLE in causes[0]:
        line = f"{path.name}: Tether cannot read how this file stores its frames."
        return Refusal(path.name, line, detail, storage=True)
    return Refusal(path.name, str(exc), detail)


def _read_movies(paths: Sequence[Path]) -> tuple[list[tuple[Any, Any]], list[Refusal]]:
    """Describe each movie and read its first frame, from one open of it (worker thread)."""
    found: list[tuple[Any, Any]] = []
    refused: list[Refusal] = []
    for path in paths:
        try:
            found.append(mi.inspect_movie(path))
        except RequestRefused as exc:
            refused.append(_refusal(path, exc))
    return found, refused


def refusal_text(added: int, refused: Sequence[Refusal]) -> str | RefusalMessage:
    """Return the message of one **Add movies**: what was added, each file refused, what to do.

    Each refused file is one line. When a file was refused only for how it stores its
    frames, the message is a [`RefusalMessage`][tether.gui.messages.RefusalMessage], which
    says why and what to do, with the reader's words as its details (#1924).
    """
    lines = [f"Added {added} movie(s)."] if added else []
    if refused:
        lines.append(f"{len(refused)} file(s) not added:")
        lines += [f"• {r.line}" for r in refused]
    storage = [r.name for r in refused if r.storage]
    if storage:
        names = ", ".join(storage)
        each = " of each" if len(storage) > 1 else ""
        return RefusalMessage(
            "\n".join(lines),
            _STORAGE_WHY.format(names=names),
            _STORAGE_TODO.format(names=names, each=each),
            tuple(r.detail for r in refused),
        )
    return "\n".join(lines) or "No movie added."


def _rect_text(rect: tuple[int, ...] | None) -> str:
    return "" if rect is None else ", ".join(str(v) for v in rect)


def _parse_rect(text: str, name: str) -> tuple[int, int, int, int]:
    parts = [p for p in text.replace(",", " ").split() if p]
    try:
        values = tuple(int(p) for p in parts)
    except ValueError:
        values = ()
    if len(values) != 4:
        raise RequestRefused(f"{name} needs four whole numbers: y1, x1, y2, x2")
    return values  # type: ignore[return-value]


def half_means(view: mi.FrameView) -> tuple[float, float]:
    """Return the mean intensity of the donor and the acceptor rectangle of ``view`` (#1952).

    Each rectangle is ``(y1, x1, y2, x2)``, 1-based and inclusive, in ``view.frame``: the
    two halves as the layout sets them now, on the frame shown.
    """
    import numpy as np

    means = []
    for y1, x1, y2, x2 in (view.donor_rect, view.acceptor_rect):
        means.append(float(np.mean(view.frame[y1 - 1 : y2, x1 - 1 : x2], dtype=np.float64)))
    return means[0], means[1]


def halves_text(means: tuple[float, float]) -> str:
    """Return the **Halves** lines of the layout: the two means, then [`HALVES_NOTE`][] (#1952).

    Each mean ends a line of its own, so a longer number does not move the controls below when
    the frame changes (#2228).
    """
    donor, acceptor = means
    return (
        f"Mean intensity on this frame\nHalf set as donor: {donor:.4g}\n"
        f"Half set as acceptor: {acceptor:.4g}\n{HALVES_NOTE}"
    )


class ImportPage:
    """The Import dock of the Prepare section.

    ``status`` shows one line in the window's status bar; ``window`` parents the file dialogs;
    ``use_movie`` receives ``(movie path, layout form texts, frame time)`` for **Use in
    extraction**, the frame time being the seconds per frame typed for a movie whose file
    records none, or ``None``; ``use_movie`` is ``None`` to hide that button.
    ``write_blocked(feature)`` answers whether another background writer owns the project now
    (the shell's fit or correction pass), and reports it; the page asks it before each write,
    because such a writer replaces the whole file when it finishes and would drop the change.
    ``frame_time_changed`` is called after a frame time is given or confirmed, so the shell
    gives its loaded traces the new value (#1517). ``relinked`` is called after a ``movie``
    source is linked again and the registry holds its new path, so the shell reads its movies
    again whatever section shows (#1562). Create this on the main thread, after the
    ``QApplication``. The page is [`widget`][].
    """

    def __init__(
        self,
        *,
        status: Callable[[str], None],
        window: Any = None,
        use_movie: Callable[[Path, dict[str, str], float | None], None] | None = None,
        write_blocked: Callable[[str], bool] | None = None,
        frame_time_changed: Callable[[], None] | None = None,
        relinked: Callable[[], object] | None = None,
    ) -> None:
        from tether.gui.task_service import TaskService

        self._status = status
        self._window = window
        self._use_movie = use_movie
        self._write_blocked = write_blocked
        self._frame_time_changed = frame_time_changed
        self._on_relinked = relinked
        self._relinking = False
        self._tasks = TaskService(poll_ms=_POLL_MS)
        # The frame slider reads on a worker of its own, so a slider move never holds
        # **Add movies** or **Link again** back, nor they the slider (#2041).
        self._frame_tasks = TaskService(poll_ms=_POLL_MS)
        self._wanted: _WantedFrame | None = None
        self._entries: list[ImportEntry] = []
        self._frames: dict[Path, np.ndarray] = {}
        self._view: mi.FrameView | None = None
        self._project_path: Path | None = None
        self._project: Project | None = None
        self._sources: tuple[mi.ProjectSource, ...] = ()
        self._frame_times: tuple[mi.FrameTime, ...] = ()
        # The geometry last applied in this session: the start of a movie that has none of
        # its own (#1942).
        self._last_applied: mi.GeometryChoice | None = None
        self._map: mi.ChannelMap | None = None  # the map of the draft (#1437)
        # The mean intensity of the two halves of the frame on show (#1952).
        self._halves: tuple[float, float] | None = None
        self._loading = False
        # The frame time typed for each movie file whose file records none (#1944).
        self._typed: dict[Path, float] = {}
        self._filling = False
        # The frame the view shows: its movie and index, and a frame other than the first.
        self._frame_path: Path | None = None
        self._drawn: tuple[Path | None, tuple[int, ...]] | None = None
        self._frame_index = 0
        self._other_frame: np.ndarray | None = None
        self._levels: tuple[float, float] | None = None
        self._expert = False
        self._movie_names: dict[str, str] = {}
        self._build()

    # --- widgets ------------------------------------------------------------------

    def _build(self) -> None:
        import pyqtgraph as pg
        from pyqtgraph.Qt import QtCore, QtWidgets

        from tether.gui import theme

        outer = self._widget = _DropWidget(self.add_movies)
        outer.setAccessibleName("Import")
        outer_layout = QtWidgets.QVBoxLayout(outer)
        outer_layout.setContentsMargins(0, 0, 0, 0)
        scroll = self._scroll = _FocusScrollArea()
        outer.on_tab = scroll.show_focus
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        outer_layout.addWidget(scroll)
        content = QtWidgets.QWidget()
        scroll.setWidget(content)
        layout = QtWidgets.QVBoxLayout(content)
        intro = QtWidgets.QLabel(
            "Add movies, or drop movie files here. Set the channel layout and the "
            "geometry steps of each movie, and check them on the frame view before you apply them."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)

        add_row = QtWidgets.QHBoxLayout()
        self._add_button = QtWidgets.QPushButton("&Add movies…")
        self._add_button.clicked.connect(self._add_dialog)
        self._pair_button = QtWidgets.QPushButton("&Pair two movies")
        self._pair_button.setToolTip("Select two movies: the first one is the donor file")
        self._pair_button.clicked.connect(self.pair_selected)
        self._unpair_button = QtWidgets.QPushButton("&Unpair")
        self._unpair_button.clicked.connect(self.unpair_selected)
        for button in (self._add_button, self._pair_button, self._unpair_button):
            add_row.addWidget(button)
        layout.addLayout(add_row)

        self._movie_list = QtWidgets.QListWidget()
        self._movie_list.setAccessibleName("Movies")
        self._movie_list.setSelectionMode(
            QtWidgets.QAbstractItemView.SelectionMode.ExtendedSelection
        )
        self._movie_list.currentRowChanged.connect(self._show_entry)
        layout.addWidget(_FocusRing(self._movie_list))

        self._metadata_table = QtWidgets.QTableWidget(0, 3)
        self._metadata_table.setAccessibleName("Movie details")
        self._metadata_table.setHorizontalHeaderLabels(["Setting", "Value", "Origin"])
        self._metadata_table.horizontalHeader().setStretchLastSection(True)
        self._metadata_table.verticalHeader().setVisible(False)
        triggers = QtWidgets.QAbstractItemView.EditTrigger
        self._metadata_table.setEditTriggers(
            triggers.DoubleClicked | triggers.EditKeyPressed | triggers.SelectedClicked
        )
        self._metadata_table.setTabKeyNavigation(False)  # Tab leaves the table (#2229)
        self._metadata_table.itemChanged.connect(self._detail_edited)
        layout.addWidget(_FocusRing(self._metadata_table))

        geometry = QtWidgets.QGroupBox("Channels")
        form = self._layout_form = QtWidgets.QFormLayout(geometry)
        self._kind_combo = QtWidgets.QComboBox()
        self._kind_combo.setAccessibleName("Channel layout")
        for kind in mi.LAYOUT_KINDS:
            self._kind_combo.addItem(kind, kind)
        form.addRow("Layout", self._kind_combo)
        self._donor_combo = QtWidgets.QComboBox()
        self._donor_combo.setAccessibleName("Donor channel")
        form.addRow("Donor", self._donor_combo)
        self._donor_rect = QtWidgets.QLineEdit()
        self._donor_rect.setAccessibleName("Donor rectangle")
        self._donor_rect.setPlaceholderText("y1, x1, y2, x2")
        form.addRow("Donor rectangle", self._donor_rect)
        self._acceptor_rect = QtWidgets.QLineEdit()
        self._acceptor_rect.setAccessibleName("Acceptor rectangle")
        self._acceptor_rect.setPlaceholderText("y1, x1, y2, x2")
        form.addRow("Acceptor rectangle", self._acceptor_rect)
        self._map_label = QtWidgets.QLabel()
        self._map_label.setWordWrap(True)
        self._map_label.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        form.addRow("Channel map", self._map_label)
        map_row = QtWidgets.QHBoxLayout()
        self._map_button = QtWidgets.QPushButton("C&hoose map…")
        self._map_button.clicked.connect(self._map_dialog)
        self._no_map_button = QtWidgets.QPushButton("&No map")
        self._no_map_button.clicked.connect(self.remove_map)
        map_row.addWidget(self._map_button)
        map_row.addWidget(self._no_map_button)
        form.addRow(map_row)
        # Each geometry step, before and after the split (#1437).
        form.addRow(QtWidgets.QLabel("Geometry steps"))
        self._steps = StepsEditor(changed=self._draft_changed, say=self._say, targets=_STEP_PLACES)
        form.addRow(self._steps.widget)
        self._default_box = QtWidgets.QCheckBox("Use the default steps of the &map")
        self._default_box.toggled.connect(self._default_toggled)
        form.addRow(self._default_box)
        self._applies_label = QtWidgets.QLabel()
        self._applies_label.setWordWrap(True)
        self._applies_label.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        form.addRow(self._applies_label)
        # The mean intensity of each half of the frame on show, as set now (#1952).
        self._halves_label = QtWidgets.QLabel()
        self._halves_label.setWordWrap(True)
        self._halves_label.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self._halves_label.setAccessibleName("Halves")
        form.addRow("Halves", self._halves_label)
        buttons = QtWidgets.QHBoxLayout()
        self._swap_button = QtWidgets.QPushButton("&Swap donor and acceptor")
        self._swap_button.clicked.connect(self.swap_roles)
        self._apply_button = QtWidgets.QPushButton("A&pply")
        self._apply_button.clicked.connect(self.apply)
        buttons.addWidget(self._swap_button)
        buttons.addWidget(self._apply_button)
        form.addRow(buttons)
        layout.addWidget(geometry)
        self._kind_combo.currentIndexChanged.connect(self._kind_changed)
        self._donor_combo.currentIndexChanged.connect(self._draft_changed)
        for field in (self._donor_rect, self._acceptor_rect):
            field.textChanged.connect(self._draft_changed)

        self._view_note = QtWidgets.QLabel("Add a movie to see its first frame.")
        self._view_note.setWordWrap(True)
        self._view_note.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self._view_note.setAccessibleName("Frame view note")
        layout.addWidget(self._view_note)
        self._plot = pg.PlotWidget()
        self._plot.setMinimumHeight(240)
        self._plot.setAspectLocked(True)
        self._plot.invertY(True)
        self._plot.hideAxis("left")
        self._plot.hideAxis("bottom")
        self._image = pg.ImageItem()
        self._plot.addItem(self._image)
        self._rect_items = {}
        colors = theme.current()
        for role in ("donor", "acceptor"):
            item = QtWidgets.QGraphicsRectItem()
            item.setPen(pg.mkPen(colors.trace(role), width=2))
            item.setVisible(False)
            self._plot.addItem(item)
            self._rect_items[role] = item
        layout.addWidget(_FocusRing(self._plot))
        layout.addWidget(self._build_channel_views())
        # The contrast control: the values shown as black and as white.
        contrast = QtWidgets.QHBoxLayout()
        self._level_fields = []
        for name in ("Black", "White"):
            field = QtWidgets.QDoubleSpinBox()
            field.setAccessibleName(f"{name} level")
            field.setRange(-1e12, 1e12)
            field.setDecimals(1)
            field.setKeyboardTracking(False)  # apply a typed value once it is complete
            # The field asks for the width of its range, a trillion with its decimals. A level
            # is much shorter, so a narrow dock can make the field smaller (#2228).
            field.setMinimumWidth(field.minimumSizeHint().width() // 2)
            field.valueChanged.connect(self._levels_edited)
            contrast.addWidget(QtWidgets.QLabel(name))
            contrast.addWidget(field, 1)
            self._level_fields.append(field)
        layout.addLayout(contrast)
        view_buttons = QtWidgets.QHBoxLayout()
        self._fit_button = QtWidgets.QPushButton("&Fit to view")
        self._fit_button.clicked.connect(self.fit_view)
        self._contrast_button = QtWidgets.QPushButton("Auto &contrast")
        self._contrast_button.clicked.connect(self.auto_contrast)
        view_buttons.addWidget(self._fit_button)
        view_buttons.addWidget(self._contrast_button)
        layout.addLayout(view_buttons)
        # The slider and its label have a row of their own, so both fit a narrow dock (#2228).
        frame_row = QtWidgets.QHBoxLayout()
        self._frame_slider = QtWidgets.QSlider(QtCore.Qt.Orientation.Horizontal)
        self._frame_slider.setAccessibleName("Frame")
        self._frame_slider.setTracking(False)  # read a frame when the drag ends
        self._frame_slider.valueChanged.connect(self._frame_changed)
        self._frame_label = QtWidgets.QLabel()
        frame_row.addWidget(self._frame_slider, 1)
        frame_row.addWidget(self._frame_label)
        layout.addLayout(frame_row)

        project_box = QtWidgets.QGroupBox("Open project")
        project_layout = QtWidgets.QVBoxLayout(project_box)
        self._project_note = QtWidgets.QLabel("Open a project to repair its sources.")
        self._project_note.setWordWrap(True)
        self._project_note.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        project_layout.addWidget(self._project_note)
        self._source_table = _table(("Source", "Role", "State"), "Project sources")
        project_layout.addWidget(_FocusRing(self._source_table))
        self._relink_button = QtWidgets.QPushButton("&Link again…")
        self._relink_button.clicked.connect(self._relink_dialog)
        project_layout.addWidget(self._relink_button)
        # Names the source while its file dialog is open: on macOS that dialog has no title (#2232).
        # It has no accessible name, which a screen reader would read in place of the text.
        self._relink_note = QtWidgets.QLabel()
        self._relink_note.setWordWrap(True)
        self._relink_note.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self._relink_note.setVisible(False)
        project_layout.addWidget(self._relink_note)
        self._time_table = _table(("Movie", "Frame time (s)", "Origin"), "Frame times")
        # "not verified" and "confirmed" must stay readable in a narrow dock: the origin takes
        # the width that is left, and a row grows to hold the lines its text needs (#2228).
        modes = QtWidgets.QHeaderView.ResizeMode
        columns = self._time_table.horizontalHeader()
        columns.setStretchLastSection(False)  # which never makes a column narrower than it was
        columns.setSectionResizeMode(2, modes.Stretch)
        rows = self._time_table.verticalHeader()
        rows.setMinimumSectionSize(rows.defaultSectionSize())
        rows.setSectionResizeMode(modes.ResizeToContents)
        project_layout.addWidget(_FocusRing(self._time_table))
        time_row = QtWidgets.QHBoxLayout()
        self._time_field = QtWidgets.QDoubleSpinBox()
        self._time_field.setAccessibleName("Frame time in seconds")
        self._time_field.setDecimals(6)
        self._time_field.setRange(0.0, 3600.0)
        self._time_field.setSingleStep(0.01)
        self._give_button = QtWidgets.QPushButton("&Give frame time")
        self._give_button.clicked.connect(self._give_clicked)
        self._confirm_button = QtWidgets.QPushButton("&Confirm frame time")
        self._confirm_button.clicked.connect(self._confirm_clicked)
        time_row.addWidget(self._time_field)
        time_row.addWidget(self._give_button)
        project_layout.addLayout(time_row)
        project_layout.addWidget(self._confirm_button)  # below them: a narrow dock (#2228)
        layout.addWidget(project_box)

        self._message = QtWidgets.QLabel()
        self._message.setWordWrap(True)
        # File names and reader errors are never read as markup (#1528).
        self._message.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self._message.setAccessibleName("Import message")
        self._message.setLineWidth(2)  # of the frame that marks refused movies (#2151)
        self._message.setMargin(4)
        self._message.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self._message)
        from tether.gui import about

        self._guide_link = QtWidgets.QLabel(
            f'<a href="{about.docs_page_url(IMPORT_GUIDE)}{_GUIDE_SECTION}">'
            "Open the guide Import movies</a>"
        )
        self._guide_link.setOpenExternalLinks(True)
        self._guide_link.setVisible(False)
        layout.addWidget(self._guide_link)
        self._details_button = QtWidgets.QPushButton("&Details")
        self._details_button.setCheckable(True)
        self._details_button.setVisible(False)
        self._details = QtWidgets.QPlainTextEdit()
        self._details.setReadOnly(True)
        self._details.setAccessibleName("Import message details")
        self._details.setVisible(False)
        self._details_button.toggled.connect(self._details.setVisible)
        layout.addWidget(self._details_button)
        layout.addWidget(self._details)
        layout.addStretch(1)

        # The two outputs sit below the scrolled content, so they stay in view (#1944).
        out_row = QtWidgets.QHBoxLayout()
        out_row.setContentsMargins(6, 4, 6, 4)
        self._recipe_button = QtWidgets.QPushButton("Save &recipe…")
        self._recipe_button.clicked.connect(self._recipe_dialog)
        out_row.addWidget(self._recipe_button)
        self._use_button = QtWidgets.QPushButton("Use in &extraction")
        self._use_button.clicked.connect(self.use_in_extraction)
        out_row.addWidget(self._use_button)
        outer_layout.addLayout(out_row)
        # Once the button is on the page: with no parent it would show as a window (#2190).
        self._use_button.setHidden(self._use_movie is None)
        self._kind_changed()
        self._show_project()

    def _build_channel_views(self) -> Any:
        """Build the images of the two channels after their own steps (#1437)."""
        import pyqtgraph as pg
        from pyqtgraph.Qt import QtWidgets

        from tether.gui import theme

        box = self._channel_box = QtWidgets.QWidget()
        column = QtWidgets.QVBoxLayout(box)
        column.setContentsMargins(0, 0, 0, 0)
        self._channel_note = QtWidgets.QLabel()
        self._channel_note.setWordWrap(True)
        column.addWidget(self._channel_note)
        graphics = pg.GraphicsLayoutWidget()
        graphics.setAccessibleName("Donor and acceptor image after the steps")
        graphics.setFixedHeight(180)
        column.addWidget(_FocusRing(graphics))
        self._channel_items = {}
        for col, role in enumerate(("donor", "acceptor")):
            view = graphics.addViewBox(
                row=0,
                col=col,
                lockAspect=True,
                enableMouse=False,
                invertY=True,
                border=pg.mkPen(theme.current().trace(role), width=2),
            )
            item = self._channel_items[role] = pg.ImageItem(axisOrder="row-major")
            view.addItem(item)
        box.setVisible(False)
        return box

    # --- the state a test reads ---------------------------------------------------

    @property
    def widget(self) -> Any:
        """The page: the ``QWidget`` the shell places in the Import dock."""
        return self._widget

    @property
    def entries(self) -> tuple[ImportEntry, ...]:
        """The acquisitions on the page, in list order."""
        return tuple(self._entries)

    @property
    def view(self) -> mi.FrameView | None:
        """What the frame view shows now: the stepped frame and the two rectangles."""
        return self._view

    @property
    def steps(self) -> StepsEditor:
        """The control of the geometry steps, before and after the split (#1437)."""
        return self._steps

    @property
    def default_box(self) -> Any:
        """**Use the default steps of the map** (a ``QCheckBox``), hidden without such steps."""
        return self._default_box

    @property
    def applies(self) -> str:
        """Which frame steps apply beside a map: its default, or the movie's own."""
        return str(self._applies_label.text())

    @property
    def channel_box(self) -> Any:
        """The images of the two channels after their own steps, hidden when none has any."""
        return self._channel_box

    @property
    def halves(self) -> tuple[float, float] | None:
        """The mean intensity of the donor and the acceptor half on show, as set (#1952).

        ``None`` with no frame view, and for a movie pair, whose two files are each one
        whole channel.
        """
        return self._halves

    @property
    def halves_label(self) -> Any:
        """The **Halves** row of the layout: the two means and that they are no verdict."""
        return self._halves_label

    @property
    def message(self) -> str:
        """The page's last message: a refusal, a warning or what an action did."""
        return str(self._message.text())

    @property
    def message_details(self) -> str:
        """The reader's own words for each file the last **Add movies** refused."""
        return str(self._details.toPlainText())

    @property
    def guide_link(self) -> Any:
        """The link to the guide that the message names (a ``QLabel``), shown with it."""
        return self._guide_link

    @property
    def details(self) -> list[tuple[str, str, str]]:
        """The rows of the details table: ``(setting, value, origin)``."""
        table = self._metadata_table
        return [
            tuple(table.item(r, c).text() for c in range(3))  # type: ignore[misc]
            for r in range(table.rowCount())
        ]

    @property
    def details_table(self) -> Any:
        """The details table (a ``QTableWidget``); an unknown frame time is typed in it."""
        return self._metadata_table

    @property
    def frame_slider(self) -> Any:
        """The slider of the frame the view shows (a ``QSlider``), from 0."""
        return self._frame_slider

    @property
    def reading_frame(self) -> bool:
        """Whether the view still waits for the frame that the slider selects (#2041)."""
        return self._wanted is not None

    @property
    def levels(self) -> tuple[float, float] | None:
        """The black and white levels of the frame view, or ``None`` with no frame."""
        return self._levels

    @property
    def plot(self) -> Any:
        """The frame view (a ``pyqtgraph`` ``PlotWidget``)."""
        return self._plot

    @property
    def sources(self) -> tuple[mi.ProjectSource, ...]:
        """The source records of the open project."""
        return self._sources

    @property
    def frame_times(self) -> tuple[mi.FrameTime, ...]:
        """The frame time of each movie of the open project."""
        return self._frame_times

    @property
    def busy(self) -> bool:
        """Whether a read or a link runs, its outcome not yet applied."""
        return self._tasks.busy

    @property
    def writing(self) -> bool:
        """Whether a link again runs: it writes the project, so no other writer may start."""
        return self._relinking and self._tasks.busy

    @property
    def movie_list(self) -> Any:
        """The list of acquisitions (a ``QListWidget``)."""
        return self._movie_list

    @property
    def source_table(self) -> Any:
        """The table of the open project's sources."""
        return self._source_table

    @property
    def time_table(self) -> Any:
        """The table of the open project's frame times."""
        return self._time_table

    # --- add movies --------------------------------------------------------------

    def add_movies(self, paths: Iterable[str | Path]) -> bool:
        """Read the movies at ``paths`` on the worker and add each one that opens.

        Returns whether the read started. A file that no reader opens is named in the
        message with the reason, and the others are still added.
        """
        files = [Path(p) for p in paths]
        if not files:
            return False
        if self._refuse_while_busy("Add movies"):
            return False
        self._say(f"Reading {len(files)} movie(s)…")
        task = self._tasks.start(
            _read_movies, files, label="Reading movies", on_finished=self._movies_read
        )
        return task is not None

    def _movies_read(self, outcome: TaskOutcome) -> None:
        from tether.gui.tasks import TaskState

        if outcome.state is not TaskState.DONE:
            self._say(f"Movies not added: {outcome.error}")
            return
        found, refused = outcome.value
        # The whole message is on the page; the status bar gets one line that fits it.
        status = f"Added {len(found)} movie(s)." if found else ""
        if refused:
            status += f" Not added: {len(refused)} file(s), listed on the Import panel."
        self._say(refusal_text(len(found), refused), status=status.strip() or None, refused=refused)
        if found:  # else keep the list and the draft as they are (#1528)
            current = None
            for description, frame in found:
                self._frames[description.path] = frame
                # A file read again may be another movie: a frame time typed for the old one
                # must not go with it into a project.
                self._typed.pop(description.path, None)
                current = self._place(description)
            # A file read again may have changed: the view starts again at its first frame.
            self._frame_path = None
            self._refresh_list(current)
        if refused:  # last, since a movie shown above the message moves it
            self._scroll_to_message()

    def _scroll_to_message(self) -> None:
        """Put the first line of the message in view, at the top when there is room (#2151)."""
        self._lay_out_page()
        self._scroll.horizontalScrollBar().setValue(0)  # where each line and file name starts
        self._scroll.verticalScrollBar().setValue(self._message.y())

    def _lay_out_page(self) -> None:
        """Give the page its new height now, for a new text that has not been laid out yet."""
        from pyqtgraph.Qt import QtCore, QtWidgets

        self._scroll.widget().layout().activate()
        QtWidgets.QApplication.sendEvent(
            self._scroll, QtCore.QEvent(QtCore.QEvent.Type.LayoutRequest)
        )

    def _place(self, movie: mi.MovieDescription) -> int:
        """Add ``movie``, or replace the entry that already holds its file; return its row.

        A file read again may have changed, so the entry that holds it loses its applied
        layout: the user applies again after seeing the new frame. A pair whose file
        changed is checked again and split when it is no longer one acquisition.
        """
        for row, entry in enumerate(self._entries):
            if movie.path not in (entry.donor.path, getattr(entry.acceptor, "path", None)):
                continue
            if entry.acceptor is None:
                self._entries[row] = ImportEntry(movie)
                return row
            donor = movie if entry.donor.path == movie.path else entry.donor
            acceptor = movie if entry.acceptor.path == movie.path else entry.acceptor
            try:
                mi.check_movie_pair(donor, acceptor)
            except RequestRefused:
                self._entries[row : row + 1] = [ImportEntry(donor), ImportEntry(acceptor)]
                return row
            self._entries[row] = ImportEntry(donor, acceptor)
            return row
        self._entries.append(ImportEntry(movie))
        return len(self._entries) - 1

    # --- pair -----------------------------------------------------------------------

    def _selected_rows(self) -> list[int]:
        return sorted(self._movie_list.row(item) for item in self._movie_list.selectedItems())

    def pair_selected(self) -> bool:
        """Pair the two selected movies, the upper one as the donor file (#909)."""
        rows = self._selected_rows()
        if len(rows) != 2 or any(self._entries[r].is_pair for r in rows):
            self._say("Not paired: select two movies that are not paired")
            return False
        donor, acceptor = (self._entries[r].donor for r in rows)
        try:
            mi.check_movie_pair(donor, acceptor)
        except RequestRefused as exc:
            self._say(f"Not paired: {exc}")
            return False
        first, second = rows
        del self._entries[second]
        self._entries[first] = ImportEntry(donor, acceptor)
        self._refresh_list(first)
        self._say(f"Paired: {donor.name} is the donor file, {acceptor.name} the acceptor file")
        return True

    def unpair_selected(self) -> bool:
        """Split the selected movie pair back into two movies."""
        row = self._movie_list.currentRow()
        if row < 0 or not self._entries[row].is_pair:
            self._say("Not unpaired: select a movie pair")
            return False
        entry = self._entries[row]
        assert entry.acceptor is not None
        self._entries[row : row + 1] = [ImportEntry(entry.donor), ImportEntry(entry.acceptor)]
        self._refresh_list(row)
        self._say(f"Unpaired {entry.name}")
        return True

    # --- the layout and the frame view ---------------------------------------------

    def _current(self) -> ImportEntry | None:
        row = self._movie_list.currentRow()
        return self._entries[row] if 0 <= row < len(self._entries) else None

    def set_layout(self, layout: mi.LayoutChoice, frame_steps: str = "") -> None:
        """Set the draft layout and frame steps in the form, with no map and no channel steps."""
        self.set_geometry(mi.GeometryChoice(layout, frame_steps))

    def set_geometry(self, geometry: mi.GeometryChoice) -> None:
        """Set every geometry step of the draft in the form; the frame view shows them (#1437)."""
        layout = geometry.layout
        self._loading = True
        try:
            self._kind_combo.setCurrentIndex(max(self._kind_combo.findData(layout.kind), 0))
            self._fill_donor_positions()
            if layout.donor is not None:
                self._donor_combo.setCurrentIndex(max(self._donor_combo.findData(layout.donor), 0))
            self._donor_rect.setText(_rect_text(layout.donor_rect))
            self._acceptor_rect.setText(_rect_text(layout.acceptor_rect))
            self._map = geometry.channel_map
            own = geometry.frame_steps
            self._steps.set_texts(
                {
                    _FRAME: "" if own == _NO_STEPS and self._map_default() is not None else own,
                    _DONOR: geometry.donor_recipe,
                    _ACCEPTOR: geometry.acceptor_recipe,
                }
            )
            self._default_box.setChecked(not own)
            self._show_default()
        finally:
            self._loading = False
        self._enable_layout_fields()
        self._draft_changed()

    def draft(self) -> tuple[mi.LayoutChoice, str]:
        """Return the layout and the frame steps the form holds now (not yet applied)."""
        geometry = self.geometry()
        return geometry.layout, geometry.frame_steps

    def geometry(self) -> mi.GeometryChoice:
        """Return every geometry step the form holds now (not yet applied), with its map."""
        steps = self._steps.text(_FRAME)
        if self._map_default() is not None:
            steps = "" if self._default_box.isChecked() else steps or _NO_STEPS
        try:
            layout = self._layout()
        except RequestRefused:
            entry = self._current()
            if self._map is None and (entry is None or not entry.is_pair):
                raise
            layout = mi.LayoutChoice()  # a map or a pair does not use it, and hides the boxes
        return mi.GeometryChoice(
            layout, steps, self._map, self._steps.text(_DONOR), self._steps.text(_ACCEPTOR)
        )

    def _layout(self) -> mi.LayoutChoice:
        kind = str(self._kind_combo.currentData())
        if kind == "rectangles":
            return mi.LayoutChoice(
                kind=kind,
                donor=None,
                donor_rect=_parse_rect(self._donor_rect.text(), "the donor rectangle"),
                acceptor_rect=_parse_rect(self._acceptor_rect.text(), "the acceptor rectangle"),
            )
        return mi.LayoutChoice(kind=kind, donor=str(self._donor_combo.currentData()))

    # --- the channel map and its default steps (#1437) -------------------------------

    def use_map(self, path: str | Path) -> bool:
        """Split the movie shown with the channel map at ``path``; return whether the read started.

        It is a draft like each other choice: **Apply** gives it to the selected movies.
        """
        if self._current() is None:
            self._say("Map not set: select a movie first")
            return False
        if self._refuse_while_busy("Choose map"):
            return False
        self._map_label.setText(f"Reading {Path(path).name}…")
        self._tasks.start(
            mi.read_channel_map,
            path,
            context=self._movie_list.currentRow(),
            label="Reading a channel map",
            on_finished=self._map_read,
        )
        return True

    def _map_read(self, outcome: TaskOutcome) -> None:
        from tether.gui.tasks import TaskState

        if outcome.state is not TaskState.DONE:
            self._say(f"Map not set: {outcome.error}")
        elif outcome.context != self._movie_list.currentRow():
            self._say(
                f"Map not set: you selected another movie before {outcome.value.name} was read"
            )
        else:
            self._set_map(outcome.value)
            self._say(f"{outcome.value.name} splits the frame; check the frame view, then apply")
            return
        self._show_default()  # the label names the map of the draft again

    def remove_map(self) -> None:
        """**No map**: split the frame with the layout again."""
        self._set_map(None)

    def _set_map(self, channel_map: mi.ChannelMap | None) -> None:
        self._map = channel_map
        self._loading = True
        self._default_box.setChecked(True)  # a new map brings its own default steps
        self._loading = False
        self._show_default()
        self._enable_layout_fields()
        self._draft_changed()

    def _map_default(self) -> str | None:
        """Return the default frame steps of the draft's map, ``None`` when it has none."""
        return None if self._map is None else self._map.frame_steps

    def _default_toggled(self, use: bool) -> None:
        if self._loading:
            return
        if not use and not self._steps.text(_FRAME):  # start from the default, to change it
            self._steps.set_texts({_FRAME: self._map_default() or ""})
        self._show_default()
        self._draft_changed()

    def _show_default(self) -> None:
        """Show the map of the draft, and its default steps in the list while they apply."""
        default = self._map_default()
        self._map_label.setText(
            "None. The layout splits the frame."
            if self._map is None
            else f"{self._map.name}. The map splits the frame."
        )
        self._no_map_button.setEnabled(self._map is not None)
        self._default_box.setVisible(default is not None)
        use = default is not None and self._default_box.isChecked()
        self._steps.set_fixed(_FRAME, default if use else None)

    def _show_applies(self) -> None:
        """Say which frame steps apply: the default of the map, or the movie's own."""
        default, text = self._map_default(), ""
        if self._map is not None:
            name = self._map.name
            if default is None:
                text = f"{name} has no default frame steps."
            elif self._default_box.isChecked():
                text = f"The default frame steps of {name} apply: {default}."
            else:
                own = self._steps.text(_FRAME)
                what = (
                    f"This movie's own frame steps apply: {own}" if own else "No frame steps apply"
                )
                text = f"{what}. The default steps of {name} ({default}) do not."
        self._applies_label.setText(text)
        self._applies_label.setVisible(bool(text))

    # --- swap and apply -------------------------------------------------------------

    def swap_roles(self) -> bool:
        """Exchange the donor and the acceptor in the draft (for a pair, the two files)."""
        entry = self._current()
        if entry is None:
            self._say("Not swapped: select a movie first")
            return False
        if self._map is not None:
            way = "" if entry.acceptor is None else ". Click No map, swap, and choose the map again"
            self._say(f"Not swapped: {self._map.name} says which channel is the donor{way}")
            return False
        if entry.acceptor is not None:
            row = self._movie_list.currentRow()
            draft = self.geometry()  # the steps of each file go with it, also not applied yet
            geometry = dataclasses.replace(
                draft, donor_recipe=draft.acceptor_recipe, acceptor_recipe=draft.donor_recipe
            )
            self._entries[row] = dataclasses.replace(
                entry,
                donor=entry.acceptor,
                acceptor=entry.donor,
                geometry=geometry,
                applied=False,
            )
            self._refresh_list(row)
            self.set_geometry(geometry)
            self._say(f"Swapped: {entry.acceptor.name} is now the donor file")
            return True
        try:
            geometry = self.geometry()
        except RequestRefused as exc:
            self._say(f"Not swapped: {exc}")
            return False
        self.set_geometry(geometry.swapped())
        self._say("Swapped the donor and the acceptor; check the frame view, then apply")
        return True

    def apply(self) -> bool:
        """Keep the draft geometry for each selected movie that it fits.

        With no movie selected, the current one is used. A movie the draft does not fit
        (another frame size) keeps what it had and is named with its reason, and the others
        are still applied (#1942). Returns whether any movie was applied.
        """
        rows = self._selected_rows() or (
            [self._movie_list.currentRow()] if self._current() is not None else []
        )
        if not rows:
            self._say("Not applied: select a movie first")
            return False
        try:
            geometry = self.geometry()
        except RequestRefused as exc:
            self._say(f"Not applied: {exc}")
            return False
        applied: list[int] = []
        warned: list[tuple[str, str]] = []
        refused: list[tuple[str, str]] = []
        # A movie pair hides the layout boxes, so a single movie never takes a layout it
        # could not see from the draft of a pair.
        current = self._current()
        hidden = current is not None and current.is_pair
        for row in rows:
            entry = self._entries[row]
            if hidden and not entry.is_pair:
                refused.append((entry.name, _HIDDEN_LAYOUT))
                continue
            try:
                view = self._view_of(entry, self._frames[entry.donor.path], geometry)
            except RequestRefused as exc:
                refused.append((entry.name, str(exc)))
                continue
            self._entries[row] = dataclasses.replace(entry, geometry=geometry, applied=True)
            applied.append(row)
            if view.warning:
                warned.append((entry.name, view.warning))
        if len(rows) == 1:
            if refused:  # the draft stays in the form, to be corrected
                self._say(f"Not applied: {refused[0][1]}")
                return False
            self._finish_apply(geometry, applied)
            name = self._entries[applied[0]].name
            self._say(f"Applied to {name}" + (f". Warning: {warned[0][1]}" if warned else ""))
            return True
        if applied:
            self._finish_apply(geometry, applied)
        lines = [f"Applied to {len(applied)} of {len(rows)} selected movies."]
        lines += [f"Not applied to {name}: {reason}" for name, reason in refused]
        lines += [f"Warning for {name}: {warning}" for name, warning in warned]
        status = lines[0] + (
            f" Not applied: {len(refused)}, listed on the Import panel." if refused else ""
        )
        self._say("\n".join(lines), status=status, entries=lines[1:])
        return bool(applied)

    def _view_of(
        self, entry: ImportEntry, frame: np.ndarray, geometry: mi.GeometryChoice
    ) -> mi.FrameView:
        """Return ``frame`` of ``entry`` after ``geometry``, or raise why it does not fit."""
        other = None if entry.acceptor is None else self._frames[entry.acceptor.path]
        return mi.frame_view(
            frame,
            geometry.layout,
            geometry.frame_steps,
            pair=entry.is_pair,
            acceptor_frame=other,
            **geometry.options(),
        )

    def _finish_apply(self, geometry: mi.GeometryChoice, applied: list[int]) -> None:
        """Remember the applied geometry, and show the list again on a movie that has it."""
        self._last_applied = geometry
        current = self._movie_list.currentRow()
        self._refresh_list(current if current in applied else applied[0])

    def _fill_donor_positions(self) -> None:
        kind = str(self._kind_combo.currentData())
        self._donor_combo.blockSignals(True)
        self._donor_combo.clear()
        for position in mi.donor_positions(kind):
            self._donor_combo.addItem(position, position)
        self._donor_combo.blockSignals(False)

    def _enable_layout_fields(self) -> None:
        """Show the rows the layout uses: the donor half, or the two rectangles.

        A movie pair uses neither, since each file is one whole channel, and nor does a
        channel map, which splits the frame itself. Rows are hidden rather than disabled, so
        no control waits on a step it cannot name.
        """
        entry = self._current()
        pair = entry is not None and entry.is_pair
        used = not pair and self._map is None
        rects = str(self._kind_combo.currentData()) == "rectangles"
        form = self._layout_form
        form.setRowVisible(self._kind_combo, used)
        form.setRowVisible(self._donor_combo, used and not rects)
        form.setRowVisible(self._donor_rect, used and rects)
        form.setRowVisible(self._acceptor_rect, used and rects)
        form.setRowVisible(self._halves_label, not pair)

    def _kind_changed(self, *_args: object) -> None:
        if self._loading:
            return
        self._fill_donor_positions()
        self._enable_layout_fields()
        self._draft_changed()

    def _draft_changed(self, *_args: object) -> None:
        """Show the draft on the frame view: the stepped frame and the two rectangles."""
        if self._loading:
            return
        entry = self._current()
        self._view = None
        self._show_halves(None)
        self._show_applies()
        if entry is None:
            self._draw(None)
            self._view_note.setText("Add a movie to see its first frame.")
            return
        try:
            geometry = self.geometry()
            self._view = self._view_of(entry, self._frame_of(entry), geometry)
        except RequestRefused as exc:
            self._draw(None)
            self._view_note.setText(f"Cannot show this geometry: {exc}")
            return
        self._draw(self._view)
        self._show_halves(None if entry.is_pair else self._view)
        pending = geometry != entry.geometry or not entry.applied
        state = "Preview, not applied yet." if pending else "Applied."
        what = (
            "Each file is one whole channel."
            if entry.is_pair
            else "The donor and the acceptor trace colors outline the two channels."
        )
        warning = f" Warning: {self._view.warning}" if self._view.warning else ""
        self._view_note.setText(f"{state} {what}{warning}")

    def _show_halves(self, view: mi.FrameView | None) -> None:
        """Show the mean intensity of each half of ``view``; clear for ``None`` (#1952)."""
        self._halves = None if view is None else half_means(view)
        self._halves_label.setText("" if self._halves is None else halves_text(self._halves))

    def _draw(self, view: mi.FrameView | None) -> None:
        from pyqtgraph.Qt import QtCore

        self._draw_channels(view)
        if view is None:
            self._image.clear()
            self._levels = None
            for item in self._rect_items.values():
                item.setVisible(False)
            return
        # A new movie, or no levels yet: set the contrast from the frame and fit it (#1944).
        first = self._levels is None or (self._drawn or (None,))[0] != self._frame_path
        # A step can turn or crop the frame, which then fits the view no more (#1437).
        shown = (self._frame_path, view.frame.shape)
        refit = first or shown != self._drawn
        self._drawn = shown
        if first:
            self._levels = _auto_levels(view.frame)
            self._fit_level_fields(self._levels)
        # pyqtgraph reads an image as [column, row]; the frame is [row, column].
        self._image.setImage(view.frame.T, autoLevels=False, levels=self._levels)
        for item in self._channel_items.values():
            item.setLevels(self._levels)
        self._show_levels()
        for role, rect in (("donor", view.donor_rect), ("acceptor", view.acceptor_rect)):
            y1, x1, y2, x2 = rect
            item = self._rect_items[role]
            item.setRect(QtCore.QRectF(x1 - 1, y1 - 1, x2 - x1 + 1, y2 - y1 + 1))
            item.setVisible(True)
        if refit:
            self.fit_view()

    def _draw_channels(self, view: mi.FrameView | None) -> None:
        """Show each channel image after the split, once a channel has steps or may get them."""
        wanted = self._steps.target != _FRAME or any(
            self._steps.text(place) for place in (_DONOR, _ACCEPTOR)
        )
        self._channel_box.setVisible(view is not None and wanted)
        if view is None or not wanted:
            return
        entry = self._current()
        pair = entry is not None and entry.is_pair
        self._channel_note.setText(
            "Each channel after its steps: the donor on the left, the acceptor on the right"
            + (" (its first frame)." if pair else ".")
        )
        for role, image in (("donor", view.donor_image), ("acceptor", view.acceptor_image)):
            item = self._channel_items[role]
            item.setImage(image, autoLevels=False)
            item.getViewBox().autoRange(padding=0.02)

    def fit_view(self) -> None:
        """**Fit to view**: show the whole frame, as large as the view allows."""
        if self._image.image is not None:
            self._plot.getViewBox().autoRange(items=[self._image], padding=0.02)

    def auto_contrast(self) -> None:
        """**Auto contrast**: map the frame's 0.5th to 99.5th percentile to black and white."""
        if self._view is None:
            return
        levels = _auto_levels(self._view.frame)
        self._fit_level_fields(levels)  # this frame's range may need other decimals
        self.set_levels(*levels)

    def set_levels(self, black: float, white: float) -> None:
        """Show ``black`` and below as black and ``white`` and above as white.

        A new frame of the same movie keeps them; ``white`` must be above ``black``.
        """
        if self._image.image is None:
            return
        if not white > black:
            self._say(f"Contrast not changed: white ({white:g}) must be above black ({black:g})")
            self._show_levels()
            return
        self._levels = (float(black), float(white))
        for item in (self._image, *self._channel_items.values()):
            item.setLevels(self._levels)
        self._show_levels()

    def _levels_edited(self, *_args: object) -> None:
        black, white = (float(f.value()) for f in self._level_fields)
        if self._levels is not None and (black, white) != self._levels:
            self.set_levels(black, white)

    def _fit_level_fields(self, levels: tuple[float, float]) -> None:
        """Give the contrast fields enough decimals for the values of the movie shown.

        A field rounds what it holds to its decimals, so a floating-point movie whose values
        lie between 0 and 0.01 needs more than the one decimal of a camera's whole counts.
        """
        span = levels[1] - levels[0]
        decimals = min(_MAX_LEVEL_DECIMALS, max(1, 3 - math.floor(math.log10(span))))
        for field in self._level_fields:
            field.blockSignals(True)
            field.setDecimals(decimals)
            field.setSingleStep(10.0 ** (math.floor(math.log10(span)) - 1))
            field.blockSignals(False)

    def _show_levels(self) -> None:
        """Show the levels of the frame view in the two contrast fields."""
        if self._levels is None:
            return
        for field, value in zip(self._level_fields, self._levels, strict=True):
            field.blockSignals(True)
            field.setValue(value)
            field.blockSignals(False)

    def set_frame(self, index: int) -> None:
        """Show frame ``index`` (from 0) of the movie shown, as the frame slider does.

        A frame other than the first is read on a worker; [`reading_frame`][] is true until
        the view shows it or the page says why it cannot.
        """
        self._frame_slider.setValue(index)

    def _frame_of(self, entry: ImportEntry) -> np.ndarray:
        """Return the frame of ``entry`` that the view shows: the slider's, else the first."""
        if self._frame_path == entry.donor.path and self._other_frame is not None:
            return self._other_frame
        return self._frames[entry.donor.path]

    def _frame_changed(self, index: int) -> None:
        """Show frame ``index``: the first at once, any other when the worker has read it."""
        entry = self._current()
        if entry is None or self._loading:
            return
        self._wanted = None  # a read for an earlier position of the slider is not shown
        if index == self._frame_index:  # moved back to the frame on show
            self._label_frame()
            return
        if index == 0:  # in memory since the movie was added
            self._show_frame(None, 0)
            return
        self._wanted = _WantedFrame(entry.donor.path, index)
        self._label_frame()
        self._read_wanted()

    def _read_wanted(self) -> None:
        """Read the wanted frame on the worker, unless a read runs: its end starts this one."""
        wanted = self._wanted
        if wanted is None or self._frame_tasks.busy:
            return
        self._frame_tasks.start(
            _read_frame,
            wanted.path,
            wanted.index,
            context=wanted,
            on_finished=self._frame_read,
        )

    def _frame_read(self, outcome: TaskOutcome) -> None:
        """Show the frame read, if the slider still selects it; say why if it failed."""
        from tether.gui.tasks import TaskState

        wanted = self._wanted
        if wanted is None or outcome.context is not wanted:
            self._read_wanted()
            return
        self._wanted = None
        if outcome.state is TaskState.DONE:
            self._show_frame(outcome.value, wanted.index)
            return
        # A file that left the disk, a reader that refuses it, or a runner that stops.
        # The frame on show stays, with the slider back on it.
        self._say(f"Frame {wanted.index + 1} not shown: {outcome.error}")
        self._frame_slider.blockSignals(True)
        self._frame_slider.setValue(self._frame_index)
        self._frame_slider.blockSignals(False)
        self._label_frame()

    def _label_frame(self) -> None:
        """Name the frame that the view waits for, or else the frame on show (#2205)."""
        frames = self._frame_slider.maximum() + 1
        if self._wanted is not None:
            self._frame_label.setText(_reading_text(self._wanted.index + 1))
        else:
            self._frame_label.setText(_frame_text(self._frame_index + 1, frames))

    def _reserve_label(self, frames: int) -> None:
        """Make the label as wide as its longest text for a movie of ``frames`` frames.

        The slider beside it then keeps its width. If the slider widened while its handle is
        dragged, the same mouse position would select another frame (#2205).
        """
        widest = 0
        for digit in "0123456789" if frames else "":  # digits differ in width in some fonts
            number = digit * len(str(frames))
            for text in (_reading_text(number), _frame_text(number, frames)):
                self._frame_label.setText(text)
                widest = max(widest, self._frame_label.sizeHint().width())
        self._frame_label.setMinimumWidth(widest)

    def _show_frame(self, frame: np.ndarray | None, index: int) -> None:
        """Show ``frame``, frame ``index`` of the movie; ``None`` is its first frame."""
        self._other_frame, self._frame_index = frame, index
        self._label_frame()
        self._draft_changed()

    def _reset_frame(self, entry: ImportEntry | None) -> None:
        """Point the frame slider at ``entry``'s movie; a new movie starts at its first frame."""
        path = None if entry is None else entry.donor.path
        if path == self._frame_path:
            return
        self._frame_path, self._frame_index, self._other_frame = path, 0, None
        self._wanted = None  # a read of the movie shown before is not shown
        frames = 0 if entry is None else entry.donor.shape[0]
        self._frame_slider.blockSignals(True)
        self._frame_slider.setRange(0, max(frames - 1, 0))
        self._frame_slider.setValue(0)
        self._frame_slider.blockSignals(False)
        self._frame_slider.setEnabled(frames > 1)
        self._reserve_label(frames)
        self._frame_label.setText(_frame_text(1, frames) if frames else "")

    def _show_entry(self, *_args: object) -> None:
        entry = self._current()
        self._reset_frame(entry)
        self._show_details(entry)
        if entry is None:
            self._draft_changed()
            return
        geometry, last = entry.geometry, self._last_applied
        # A movie with no layout of its own starts from the last one applied; the frame view
        # marks it as not applied yet (#1942). A map of a pair fits no single movie, and the
        # other way round.
        if (
            last is not None
            and not _has_layout(entry)
            and (last.channel_map is None or last.channel_map.for_pair == entry.is_pair)
        ):
            geometry = last
        self.set_geometry(geometry)

    def _show_details(self, entry: ImportEntry | None) -> None:
        from pyqtgraph.Qt import QtCore, QtWidgets

        rows: list[tuple[str, str, str, Path | None]] = []
        if entry is not None:
            files = (
                [("", entry.donor)]
                if entry.acceptor is None
                else [
                    ("Donor file: ", entry.donor),
                    ("Acceptor file: ", entry.acceptor),
                ]
            )
            for prefix, movie in files:
                frames, height, width = movie.shape
                rows += [
                    (f"{prefix}Reader", movie.reader, "file", None),
                    (f"{prefix}Shape", f"{frames} frames of {height} x {width} px", "file", None),
                    (f"{prefix}Pixel type", movie.pixel_type, "file", None),
                ]
                for m in movie.metadata:
                    if m.name == _FRAME_TIME and movie.frame_time is None:
                        typed = self._typed.get(movie.path)
                        value, origin = ("", "unknown") if typed is None else (f"{typed:g}", "user")
                        rows.append((f"{prefix}{m.name}", value, origin, movie.path))
                    else:
                        rows.append((f"{prefix}{m.name}", m.value, m.origin, None))
        table = self._metadata_table
        editable = QtCore.Qt.ItemFlag.ItemIsEditable
        self._filling = True
        try:
            table.setRowCount(len(rows))
            for r, (setting, value, origin, path) in enumerate(rows):
                for c, text in enumerate((setting, value, mi.ORIGIN_TEXT.get(origin, origin))):
                    item = QtWidgets.QTableWidgetItem(text)
                    if c == 1 and path is not None:
                        # The file records no frame time: the user types it here (#1944).
                        item.setData(QtCore.Qt.ItemDataRole.UserRole, str(path))
                        item.setToolTip("Type the frame time in seconds, such as 0.05")
                    else:
                        item.setFlags(item.flags() & ~editable)
                    table.setItem(r, c, item)
        finally:
            self._filling = False

    def _detail_edited(self, item: Any) -> None:
        """Keep the frame time the user typed for a movie whose file records none (#1944)."""
        from pyqtgraph.Qt import QtCore

        if self._filling:
            return
        stored = item.data(QtCore.Qt.ItemDataRole.UserRole)
        if not stored:
            return
        path = Path(stored)
        text = item.text().strip()
        if not text:
            self._typed.pop(path, None)
            self._say(f"Frame time of {path.name}: unknown")
        else:
            try:
                seconds = float(text)
            except ValueError:
                seconds = math.nan
            if not (math.isfinite(seconds) and seconds > 0.0):
                self._say(f"Frame time not changed: {text!r} is not a number of seconds above 0")
            else:
                self._typed[path] = seconds
                self._say(f"Frame time of {path.name}: {seconds:g} s, from you")
        typed = self._typed.get(path)
        self._filling = True
        try:
            item.setText("" if typed is None else f"{typed:g}")
            origin = self._metadata_table.item(item.row(), 2)
            origin.setText(mi.ORIGIN_TEXT["unknown" if typed is None else "user"])
        finally:
            self._filling = False

    def _typed_time(self, movie: mi.MovieDescription) -> float | None:
        """Return the frame time typed for ``movie``, when its file records none."""
        return self._typed.get(movie.path) if movie.frame_time is None else None

    def _refresh_list(self, current: int | None) -> None:
        self._movie_list.blockSignals(True)
        self._movie_list.clear()
        for entry in self._entries:
            mark = "" if entry.applied else " (not applied)"
            self._movie_list.addItem(f"{entry.name}{mark}")
        self._movie_list.blockSignals(False)
        if current is not None and 0 <= current < len(self._entries):
            self._movie_list.setCurrentRow(current)
        self._show_entry()

    # --- the outputs -----------------------------------------------------------------

    def recipe_requests(self) -> list[Any]:
        """Return one ``extract`` request for each applied single movie, in list order.

        Each project is ``<movie name>.tether`` beside the movie. A movie pair is left out,
        because an extract step cannot hold one yet ([`excluded_pairs`][] names them). Raises
        [`RequestRefused`][tether.services.base.RequestRefused] naming both movies when two
        of them would write the same project, such as ``sample.tif`` and ``sample.nd2``.
        """
        requests = []
        outputs: dict[Path, Path] = {}
        for entry in self._entries:
            if not entry.applied or entry.is_pair:
                continue
            path = entry.donor.path
            output = path.with_suffix(".tether")
            if output in outputs:
                raise RequestRefused(
                    f"{outputs[output].name} and {path.name} would both write {output.name}; "
                    "rename one of the movies"
                )
            outputs[output] = path
            requests.append(
                mi.extract_request(
                    path, output, entry.layout, entry.frame_steps, **entry.geometry.options()
                )
            )
        return requests

    def excluded_pairs(self) -> list[str]:
        """Return the names of the applied movie pairs that a recipe leaves out."""
        return [e.name for e in self._entries if e.applied and e.is_pair]

    def save_recipe(self, path: str | Path) -> Path | None:
        """Write a recipe with one ``extract`` step for each applied single movie.

        Returns the recipe's path, or ``None`` with the reason in the message. The message
        names each applied movie pair that the recipe leaves out.
        """
        pairs = self.excluded_pairs()
        left_out = (
            f" Left out (a recipe cannot hold a movie pair yet): {', '.join(pairs)}"
            if pairs
            else ""
        )
        typed = [
            e.name
            for e in self._entries
            if e.applied and not e.is_pair and self._typed_time(e.donor) is not None
        ]
        if typed:
            left_out += (
                f" A recipe cannot hold a frame time yet; give the one you typed for "
                f"{', '.join(typed)} on the project after the run."
            )
        try:
            written = mi.save_recipe(path, self.recipe_requests())
        except ServiceError as exc:
            self._say(f"Recipe not saved: {exc}.{left_out}")
            return None
        self._say(f"Recipe saved: {written.name}.{left_out}")
        return written

    def use_in_extraction(self) -> bool:
        """Give the selected movie, its applied layout and a typed frame time to extraction.

        A frame time typed for a movie whose file records none goes with it, and the new
        project records it as *from you, not verified* (#1944).
        """
        entry = self._current()
        if self._use_movie is None or entry is None or not entry.applied:
            self._say("Not used: select a movie and apply its layout first")
            return False
        if entry.is_pair:
            self._say(
                "Not used: neither the extraction page nor a recipe can take a movie pair yet"
            )
            return False
        geometry = entry.geometry
        if geometry.frame_steps or geometry.donor_recipe or geometry.acceptor_recipe:
            self._say(
                "Not used: the extraction page cannot take frame steps or channel steps yet. "
                "Save a recipe instead"
            )
            return False
        if geometry.channel_map is not None:
            self._say(
                f"Not used: choose {geometry.channel_map.name} in Registration on the "
                "extraction page, or save a recipe"
            )
            return False
        frame_time = self._typed_time(entry.donor)
        self._use_movie(entry.donor.path, entry.layout.profile_texts(), frame_time)
        with_time = "" if frame_time is None else f", with the frame time {frame_time:g} s"
        self._say(f"{entry.name} is in the extraction page{with_time}")
        return True

    # --- the open project ----------------------------------------------------------

    def set_project(self, path: str | Path | None, project: Project | None) -> None:
        """Show the project at ``path``; ``project`` is its writable session, or ``None``.

        Without a writable session the lists show, and the repair and frame-time actions
        are refused. The selected source and movie stay selected while the same project is
        shown again; another project opens with neither selected.
        """
        shown = self._project_path
        self._project_path = None if path is None else Path(path)
        if self._project_path != shown:
            _select_row(self._source_table, None)
            _select_row(self._time_table, None)
        self._project = project
        self._show_project()

    def _show_project(self) -> None:
        # A row can hold another source once the project is read again (#2200).
        source_id, movie_id = self._selected_source(), self._selected_time()
        self._sources, self._frame_times, self._movie_names = (), (), {}
        if self._project_path is not None:
            try:
                self._sources = mi.read_project_sources(self._project_path)
                self._frame_times = mi.read_frame_times(self._project_path)
            except ServiceError as exc:
                self._say(f"Project sources not read: {exc}")
            self._movie_names = _movie_names(self._project_path)
        if self._project_path is None:
            note = "Open a project to repair its sources and give a missing frame time."
        elif self._project is None:
            note = (
                f"{self._project_path.name} is read-only here: the lists show, no change is made."
            )
        else:
            missing = sum(1 for s in self._sources if s.missing)
            note = f"{self._project_path.name}: {missing} missing source(s)."
        self._project_note.setText(note)
        _fill(self._source_table, [(s.name, s.role, s.missing or "found") for s in self._sources])
        _fill(
            self._time_table,
            [
                (
                    self._movie_names.get(t.movie_id, t.movie_id),
                    f"{t.seconds:g}" if t.seconds > 0 else "unknown",
                    t.state,
                )
                for t in self._frame_times
            ],
        )
        _select_row(self._source_table, _row_of(source_id, [s.source_id for s in self._sources]))
        _select_row(self._time_table, _row_of(movie_id, [t.movie_id for t in self._frame_times]))
        self._show_movie_ids()

    def set_detail_level(self, level: str) -> None:
        """Add the movie id of each frame time to its tooltip at the ``"expert"`` level."""
        self._expert = level == "expert"
        self._show_movie_ids()

    def _show_movie_ids(self) -> None:
        for row, record in enumerate(self._frame_times):
            item = self._time_table.item(row, 0)
            movie_id = f"\nMovie id: {record.movie_id}" if self._expert else ""
            item.setToolTip(item.text() + movie_id)

    def relink(self, source_id: str, new_path: str | Path) -> bool:
        """Link the source ``source_id`` to ``new_path`` on the worker; return if it started."""
        if self._project is None:
            self._say("Not linked: open the project writable first")
            return False
        if self._refuse_while_busy("Link again"):
            return False
        if self._blocked("Link again"):
            self._say("Not linked: a background task writes the project; wait for it to finish")
            return False
        self._say(f"Reading {Path(new_path).name} to compare its checksum…")
        task = self._tasks.start(
            self._relink_work,
            self._project,
            source_id,
            Path(new_path),
            label="Linking a source",
            on_finished=self._relinked,
            reports_progress=True,
        )
        self._relinking = task is not None
        return task is not None

    @staticmethod
    def _relink_work(project: Project, source_id: str, path: Path, *, progress: Any) -> Any:
        return mi.relink_source(project, source_id, path, progress=progress.report)

    def _relinked(self, outcome: TaskOutcome) -> None:
        from tether.gui.tasks import TaskState

        self._relinking = False
        if outcome.state is TaskState.DONE:
            self._say(f"Linked {outcome.value.name} again: {outcome.value.path.name}")
        else:
            self._say(f"Not linked: {outcome.error}")
        self._show_project()
        if (
            outcome.state is TaskState.DONE
            and outcome.value.role == "movie"
            and self._on_relinked is not None
        ):
            self._on_relinked()

    def give_frame_time(self, movie_id: str, seconds: float) -> bool:
        """Record ``seconds`` as the frame time of ``movie_id``: from you, not verified."""
        return self._frame_time_action(lambda p: mi.give_frame_time(p, movie_id, seconds))

    def confirm_frame_time(self, movie_id: str) -> bool:
        """Mark the frame time of ``movie_id`` as verified: the separate confirm."""
        return self._frame_time_action(lambda p: mi.confirm_frame_time(p, movie_id))

    def _frame_time_action(self, action: Callable[[Project], mi.FrameTime]) -> bool:
        if self._project is None:
            self._say("Frame time not changed: open the project writable first")
            return False
        if self._blocked("Frame time") or self.writing:
            self._say(
                "Frame time not changed: a background task writes the project; wait for it "
                "to finish"
            )
            return False
        try:
            record = action(self._project)
        except ServiceError as exc:
            self._say(f"Frame time not changed: {exc}")
            return False
        self._show_project()
        if self._frame_time_changed is not None:
            self._frame_time_changed()
        self._say(f"Frame time of {record.movie_id}: {record.seconds:g} s, {record.state}")
        return True

    def _selected_source(self) -> str | None:
        row = _selected_row(self._source_table)
        return self._sources[row].source_id if 0 <= row < len(self._sources) else None

    def _selected_time(self) -> str | None:
        row = _selected_row(self._time_table)
        return self._frame_times[row].movie_id if 0 <= row < len(self._frame_times) else None

    def _give_clicked(self) -> None:
        movie_id = self._selected_time()
        if movie_id is None:
            self._say("Frame time not changed: select a movie of the project")
            return
        self.give_frame_time(movie_id, float(self._time_field.value()))

    def _confirm_clicked(self) -> None:
        movie_id = self._selected_time()
        if movie_id is None:
            self._say("Frame time not changed: select a movie of the project")
            return
        self.confirm_frame_time(movie_id)

    # --- dialogs ---------------------------------------------------------------------

    def _add_dialog(self) -> None:  # pragma: no cover - interactive file dialog
        from pyqtgraph.Qt import QtWidgets

        from tether.services.movies import movie_file_suffixes

        suffixes = " ".join(f"*{s}" for s in movie_file_suffixes())
        paths, _ = QtWidgets.QFileDialog.getOpenFileNames(
            self._window, "Add movies", "", f"Movies ({suffixes});;All files (*)"
        )
        self.add_movies(paths)

    def _map_dialog(self) -> None:  # pragma: no cover - interactive file dialog
        from pyqtgraph.Qt import QtWidgets

        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self._window, "Choose a channel map", "", _MAP_FILTER
        )
        if path:
            self.use_map(path)

    def _recipe_dialog(self) -> None:  # pragma: no cover - interactive file dialog
        from pyqtgraph.Qt import QtWidgets

        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self._window, "Save recipe", "import-recipe.json", _RECIPE_FILTER
        )
        if path:
            self.save_recipe(path)

    def _relink_dialog(self) -> None:
        """Ask for the file of the selected source, named on the page while the dialog is open.

        The name also shows in the status bar, for a dialog that covers this dock (#2232).
        """
        from pyqtgraph.Qt import QtWidgets

        row = _selected_row(self._source_table)
        if not 0 <= row < len(self._sources):
            self._say("Not linked: select a source of the project")
            return
        source = self._sources[row]
        # Neither line may read as a warning: a cancel is the user's choice. A file name can hold
        # any text, so it comes after the first colon (``messages.classify``).
        asked = f"Link again: choose {source.name} at its new place"
        self._relink_note.setText(asked)
        self._relink_note.setVisible(True)
        self._lay_out_page()
        self._scroll.ensureWidgetVisible(self._relink_note, 0, 0)
        self._scroll.horizontalScrollBar().setValue(0)  # where the text starts
        self._status(asked)
        try:
            path, _ = QtWidgets.QFileDialog.getOpenFileName(
                self._window, f"Find {source.name}", "", "All files (*)"
            )
        finally:
            self._relink_note.setVisible(False)
            self._relink_note.clear()
        if path:
            self.relink(source.source_id, path)
        else:
            self._say(f"Nothing was linked: no file chosen for {source.name}")

    # --- helpers ---------------------------------------------------------------------

    def _blocked(self, feature: str) -> bool:
        return self._write_blocked is not None and self._write_blocked(feature)

    def _refuse_while_busy(self, feature: str) -> bool:
        if not self._tasks.busy:
            return False
        self._say(f"{feature} unavailable: wait for the running read to finish")
        return True

    def _say(
        self,
        text: str | RefusalMessage,
        *,
        status: str | None = None,
        refused: Sequence[Refusal] = (),
        entries: Sequence[str] = (),
    ) -> None:
        """Show ``text`` under the page and ``status`` (default ``text``) in the status bar.

        The guide link and **Details** show only with the message of the files ``refused``,
        and so does the frame around the message, which marks it without colour (#2151).
        In the window's Messages panel, each refused file, and each of ``entries`` (one per
        affected movie), is an entry of its own under the status line (#1925).
        """
        shape = type(self._message).Shape
        self._message.setFrameShape(shape.Box if refused else shape.NoFrame)
        if isinstance(text, RefusalMessage):
            show_refusal(text, Place.INLINE, self._message)
            text = text.text
        else:
            self._message.setText(text)
        self._guide_link.setVisible(any(r.storage for r in refused))
        self._details.setPlainText("\n".join(r.detail for r in refused))
        self._details_button.setVisible(bool(refused))
        if not refused:
            self._details_button.setChecked(False)
        shown = text if status is None else status
        details = [r.line for r in refused] + list(entries)
        if details and self._window is not None:
            # The status callback takes a line only, so the entries go through the window's
            # message center, which the callback reaches too.
            from tether.gui import messages

            messages.post(self._window, shown, details=details)
        else:
            self._status(shown)

    def close(self) -> None:
        """Forget a running read or link without applying it, and stop the workers."""
        self._wanted = None
        for tasks in (self._tasks, self._frame_tasks):
            tasks.abandon()
            tasks.shutdown()


def _auto_levels(frame: np.ndarray) -> tuple[float, float]:
    """Return the black and white levels of automatic contrast: percentiles of ``frame``."""
    import numpy as np

    values = np.asarray(frame, dtype=float)
    values = values[np.isfinite(values)]
    if values.size == 0:
        return 0.0, 1.0
    low, high = (float(v) for v in np.percentile(values, _CONTRAST_PERCENTILES))
    return (low, high) if high > low else (low, low + 1.0)


def _frame_text(number: int | str, frames: int) -> str:
    """Return the label of the frame on show, counted from 1."""
    return f"Frame {number} of {frames}"


def _reading_text(number: int | str) -> str:
    """Return the label while frame ``number`` is read; short, to leave the slider its width."""
    return f"Reading frame {number}…"


def _read_frame(path: Path, index: int) -> np.ndarray:
    """Return a copy of frame ``index`` of the movie at ``path``; nothing else is read.

    The movie is opened by the service that opens a project's movie for display
    ([`open_project_movie`][tether.services.movies.open_project_movie]), as a lazy source
    that reads only the frame asked for.
    """
    import numpy as np

    from tether.services.movies import ProjectMovie, movie_frames, open_project_movie

    none = np.empty((0, 2))
    movie = ProjectMovie("", path.name, path, None, none, none)
    with open_project_movie(movie) as source:
        return np.array(movie_frames(source)[index], copy=True)


def _movie_names(project_path: Path) -> dict[str, str]:
    """Map each movie id of the project to the file name the page shows for it."""
    from tether.services.movies import read_movie_names

    try:
        return read_movie_names(project_path)
    except (OSError, KeyError, ValueError):
        return {}


def _has_layout(entry: ImportEntry) -> bool:
    """Whether ``entry`` has a geometry of its own: applied, or kept from an earlier apply."""
    return entry.applied or entry.geometry != mi.GeometryChoice()


def _table(headers: Sequence[str], name: str) -> Any:
    from pyqtgraph.Qt import QtWidgets

    table = QtWidgets.QTableWidget(0, len(headers))
    table.setAccessibleName(name)
    table.setHorizontalHeaderLabels(list(headers))
    table.horizontalHeader().setStretchLastSection(True)
    table.verticalHeader().setVisible(False)
    table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
    table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)
    # Tab leaves the table for the next control, and the arrow keys move in it (#2229).
    table.setTabKeyNavigation(False)
    return table


def _row_of(chosen: str | None, ids: Sequence[str]) -> int | None:
    """Return the row of the id ``chosen`` in ``ids``, or ``None`` when it is not there."""
    return ids.index(chosen) if chosen in ids else None


def _selected_row(table: Any) -> int:
    """Return the highlighted row of ``table``, or -1 when there is none.

    That is not always the current row: a table that takes the focus with Tab makes its first
    row the current one and highlights nothing (#2229).
    """
    rows = table.selectionModel().selectedRows()
    return rows[0].row() if rows else -1


def _select_row(table: Any, row: int | None) -> None:
    """Make ``row`` the selected and the current row of ``table``; ``None``: no row."""
    from pyqtgraph.Qt import QtCore

    if row is None:
        table.selectionModel().clear()
        return
    # The command is explicit: the default one depends on the keys held down at the time.
    flag = QtCore.QItemSelectionModel.SelectionFlag
    table.setCurrentCell(row, max(table.currentColumn(), 0), flag.ClearAndSelect | flag.Rows)


def _fill(table: Any, rows: Sequence[tuple[str, ...]]) -> None:
    """Show ``rows``; the tooltip of a first cell is its whole text, which the column can cut."""
    from pyqtgraph.Qt import QtWidgets

    table.setRowCount(len(rows))
    for r, row in enumerate(rows):
        for c, text in enumerate(row):
            table.setItem(r, c, QtWidgets.QTableWidgetItem(text))
        table.item(r, 0).setToolTip(row[0])


def _DropWidget(on_drop: Callable[[list[str]], object]) -> Any:  # noqa: N802 - a widget class
    """Return a ``QWidget`` that takes a drop of local files and passes their paths on."""
    from pyqtgraph.Qt import QtWidgets

    class DropWidget(QtWidgets.QWidget):
        def __init__(self, on_drop: Callable[[list[str]], object]) -> None:
            super().__init__()
            # On the instance: a class whose closure reaches its instance is never freed (#2095).
            self._on_drop = on_drop
            self.on_tab: Callable[[], object] = lambda: None
            self.setAcceptDrops(True)

        def focusNextPrevChild(self, forward: bool) -> bool:  # noqa: N802
            """Show the control that Tab reaches from below the scrolled content too (#2322)."""
            moved = super().focusNextPrevChild(forward)
            self.on_tab()
            return moved

        @staticmethod
        def _paths(event: Any) -> list[str]:
            mime = event.mimeData()
            if mime is None or not mime.hasUrls():
                return []
            return [u.toLocalFile() for u in mime.urls() if u.isLocalFile()]

        def dragEnterEvent(self, event: Any) -> None:  # noqa: N802
            if self._paths(event):
                event.acceptProposedAction()

        def dragMoveEvent(self, event: Any) -> None:  # noqa: N802
            if self._paths(event):
                event.acceptProposedAction()

        def dropEvent(self, event: Any) -> None:  # noqa: N802
            paths = self._paths(event)
            if paths:
                event.acceptProposedAction()
                self._on_drop(paths)

    return DropWidget(on_drop)


def _FocusRing(control: Any) -> Any:  # noqa: N802 - a widget class
    """Return a frame around ``control`` that shows only while the focus is in it (#2322).

    That includes the field that edits a cell of a table. The frame has the text color of the
    theme. The gap keeps it apart from a highlighted row and from a dark image, and it covers no
    part of ``control``.
    """
    from pyqtgraph.Qt import QtWidgets

    class FocusRing(QtWidgets.QFrame):
        def __init__(self, control: Any) -> None:
            super().__init__()
            self._marked = False
            self.setFrameStyle(self.Shape.Box | self.Shadow.Plain)
            self.setLineWidth(_FOCUS_LINE)
            layout = QtWidgets.QVBoxLayout(self)
            layout.setContentsMargins(*(_FOCUS_GAP,) * 4)
            layout.addWidget(control)
            # The control itself gets no event when the focus leaves the field in a cell of it.
            QtWidgets.QApplication.instance().focusChanged.connect(self._focus_moved)

        def _focus_moved(self) -> None:
            focus = QtWidgets.QApplication.focusWidget()
            marked = focus is not None and self.isAncestorOf(focus)
            if marked != self._marked:
                self._marked = marked
                self.update()

        def paintEvent(self, event: Any) -> None:  # noqa: N802
            if self._marked:
                super().paintEvent(event)

    return FocusRing(control)


def _FocusScrollArea() -> Any:  # noqa: N802 - a widget class
    """Return a ``QScrollArea`` that shows the whole control that Tab goes to (#2322).

    Qt scrolls to the cursor of the control with a margin of 50 px. That is the current cell of
    a table, and only the top left corner of an image view.
    """
    from pyqtgraph.Qt import QtWidgets

    class FocusScrollArea(QtWidgets.QScrollArea):
        def focusNextPrevChild(self, forward: bool) -> bool:  # noqa: N802
            moved = super().focusNextPrevChild(forward)
            self.show_focus()
            return moved

        def show_focus(self) -> None:
            """Scroll up or down until the control with the focus, and its ring, are in view."""
            control = QtWidgets.QApplication.focusWidget()
            if control is None or not self.widget().isAncestorOf(control):
                return
            y = control.mapTo(self.widget(), control.rect().center()).y()
            room = control.height() // 2 + 1 + _FOCUS_LINE + _FOCUS_GAP
            self.ensureVisible(self.horizontalScrollBar().value(), y, 0, room)

    return FocusScrollArea()
