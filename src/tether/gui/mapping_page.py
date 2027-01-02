# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The mapping page: the spots, the pairs and the residuals of a channel map (#917, G02).

**Calibration → Make channel map…** opens [`MappingPage`][], a window of its own beside the
main one. On it a person makes a channel map from a bead image or video, looks at the evidence,
and accepts the map or revises it:

* **Before a fit** the page shows the bead image with the two channels marked on it, so the
  layout is checked, and changed, before any spot is searched. For a video, the person chooses
  its frames and how they become one image, and the page shows that image (#2762).
* **A fit** shows the spots of both channels, the pairs, the residual of each pair as a line
  [`RESIDUAL_SCALE`][tether.services.maps.RESIDUAL_SCALE] times as long, and the quality record.
  A fit that finds too few beads shows the spots it did find, and says what to change.
* **To revise** the map, the person changes the channels, the detection method or its threshold,
  or removes pairs, and fits again. A removed pair stays in the list and can be put back.
* The map can hold **default frame steps** (#1435, #1437): the turns, flips, moves and crops that
  each later movie gets before the map splits it. They do not change the bead image or the fit.
* **Accept** records who accepted the map and when in the open project, a ``map.accept`` approval
  on the evidence of the map's report (ADR-0102), and gives the map to the extraction page. A map
  over its gate first asks in the dialog of a low-confidence registration
  ([`OverGateDialog`][tether.gui.registration_dialog.OverGateDialog], §7.1).

The page decides nothing about a map. A fit is the ``map`` service command, which writes the map
file and its report, the same files that ``tether map create`` writes for the same request; the
acceptance is [`accept_map`][tether.services.maps.accept_map] (ADR-0100). The caller runs both:
[`ChannelMapActions`][tether.gui.calibration.ChannelMapActions] on its background worker, and the
shell under the lock of the open project.
"""

from __future__ import annotations

import dataclasses
import math
from pathlib import Path
from typing import TYPE_CHECKING, Any

from tether.gui.geometry_steps import StepsEditor
from tether.gui.registration_dialog import OverGateChoice, OverGateDialog, map_words
from tether.gui.requirements import reason_tooltip
from tether.services import maps as map_service
from tether.services.base import CommandFailed, RequestRefused
from tether.services.maps import MapCreateRequest
from tether.services.movie_import import read_steps

if TYPE_CHECKING:
    from collections.abc import Callable
    from os import PathLike

    import numpy as np

    from tether.gui.tasks import TaskOutcome
    from tether.gui.theme import Theme
    from tether.imaging.beadmap import BeadEvidence
    from tether.services.maps import MapCreateResult

__all__ = [
    "CHANNEL_TEXTS",
    "METHODS",
    "NO_FILE_TEXT",
    "NO_IMAGE_REASON",
    "NO_PROJECT_TEXT",
    "ONE_IMAGE_REASON",
    "PROJECTION_TEXTS",
    "STALE_TEXT",
    "MappingPage",
    "failure_text",
    "quality_text",
]

#: The text of each channel layout the page offers, by the donor half it stands for.
CHANNEL_TEXTS: dict[str, str] = {
    "left": "Side by side, donor left",
    "right": "Side by side, donor right",
    "top": "Top and bottom, donor top",
    "bottom": "Top and bottom, donor bottom",
}
#: The detection methods, the default first: the methods of ``tether extract``.
METHODS: tuple[str, ...] = ("wavelet", "intensity", "bandpass", "zmw")
#: The text of each projection of a video, by its name in the request, the default first.
PROJECTION_TEXTS: dict[str, str] = {"max": "maximum", "mean": "mean"}
#: The fewest spots each channel needs for a map (``min_bead_spots``, PRD §11.2); a test keeps
#: it equal to the core's.
MIN_SPOTS = 6

NO_FILE_TEXT = (
    "Choose an image or a video of beads that show in both channels. The page then shows the "
    "two channels on it."
)
NO_IMAGE_REASON = "Not available: no bead image is read yet. Choose a bead file first."
ONE_IMAGE_REASON = (
    "Not available: the bead file is one image. Only a video has frames to choose from."
)
STALE_TEXT = "The settings changed. Click Fit again to see their result."
NO_PROJECT_TEXT = (
    "Not accepted: an acceptance is recorded in the open project, and no project is open. Open "
    "a project, or click Use in extraction to make one with this map, and accept the map then."
)
_STEPS_TEXT = (
    "Each later movie gets these steps before the map splits it, unless the movie has its own. "
    "They do not change the bead image."
)
_STEPS_HEIGHT = 150  # px of the control of the steps in the smallest window, where it scrolls
_CHECK_TEXT = "Check that Channels fits the image. Then click Fit."
_WAIT_TEXT = "Wait for the running fit to finish."
_NO_MAP_TEXT = "There is no map yet: fit one first."

_POLL_MS = 50
_FRAMES_MS = 400  # from the last key in the frame fields to the read of those frames
_USED, _REMOVED = "Used", "Removed"
_REMOVE_NEXT, _USE_NEXT = "To be removed", "To be used"
_COLUMNS = ("Pair", "Donor x, y (px)", "Acceptor x, y (px)", "Residual (px)", "State")
#: How many rows of the table the smallest window shows whole.
_MIN_ROWS = 4
#: The space round the whole image in its view, in pixels of the screen.
_MARGIN = 6.0


def _read_bead_file(
    source: str, frames: tuple[int, int] | None, projection: str
) -> tuple[np.ndarray | None, int, str]:
    """Return the image of these frames, the frame count, and why there is no image (worker).

    One bad frame gives no image of a video, and its frames can still be chosen without it.
    """
    try:
        image = map_service.bead_image(source, frames=frames, projection=projection)
        return image, map_service.bead_frame_count(source), ""
    except CommandFailed as error:
        count = map_service.bead_frame_count(source)
        try:  # refused for its range, before any frame is read, only when the file is a video
            map_service.bead_image(source, frames=(0, count + 1))
        except CommandFailed as refusal:
            if count > 1 and "frame range" in str(refusal):
                return None, count, str(error)
        raise


def quality_text(result: MapCreateResult, gate_px: float) -> str:
    """Return the quality record of a map in lines: the residual, the pairs and the field."""
    verdict = "over" if result.low_confidence else "within"
    lines = [f"RMS residual: {result.rms_residual:.3f} px, {verdict} the gate of {gate_px:g} px"]
    if result.low_confidence:
        lines.append("Confidence: low")
    evidence = result.evidence
    if evidence is not None:
        removed = int((~evidence.used).sum())
        lines.append(f"Pairs used: {result.n_pairs}. Pairs removed: {removed}")
        lines.append(
            f"Spots: {len(evidence.donor_spots)} donor, {len(evidence.acceptor_spots)} acceptor"
        )
    lines.append(f"Field inside the pairs: {result.coverage:.0%}")
    if result.report is not None and result.report_png is not None:
        lines.append(f"Report: {result.report.name} and {result.report_png.name}")
    return "\n".join(lines)


def failure_text(error: BaseException | None) -> str:
    """Return why a fit gave no map, and what to change when its spots or pairs are too few."""
    evidence: BeadEvidence | None = getattr(getattr(error, "__cause__", None), "evidence", None)
    if evidence is None:
        return f"No map: {str(error).removesuffix('.')}."
    n_pairs, n_used = len(evidence.used), int(evidence.used.sum())
    if n_pairs >= 2 > n_used:
        return (
            f"No map: {n_pairs - n_used} of the {n_pairs} pairs are removed, and a map needs at "
            "least 2. Put pairs back, then fit again."
        )
    return (
        f"No map. Donor spots: {len(evidence.donor_spots)}. Acceptor spots: "
        f"{len(evidence.acceptor_spots)}. Pairs: {n_pairs}. A map needs at least "
        f"{MIN_SPOTS} spots in each channel and 2 pairs. Check Channels first. Then "
        "try another detection method, or a lower threshold to find more spots."
    )


def _accepted_text(project: Path) -> str:
    """Return how the page names a map that ``project`` records as accepted."""
    return f"a map that {project.name} records as accepted"


def _lost_text(count: int) -> str:
    """Return what to check when ``count`` removed pairs have no spot in the new fit."""
    pairs = "1 removed pair is" if count == 1 else f"{count} removed pairs are"
    return f"{pairs} not found in this fit. Check the pairs again before you accept the map."


def _ignore_stray_enter(dialog: Any) -> Any:
    """Let Return in ``dialog`` press only what it should; return the filter that does it.

    Return presses the button that has the focus, and **Fit** from a field of the settings.
    Qt gives it to the default button, **Fit**, from the table and the image too: with this
    filter it does nothing there, because a fit replaces the map file of the last one (#2244).
    """
    from pyqtgraph.Qt import QtCore, QtWidgets

    # ``QKeyEvent.key()`` is an ``int`` and a ``Qt.Key`` member does not hash equal to one.
    enter = {QtCore.Qt.Key.Key_Return.value, QtCore.Qt.Key.Key_Enter.value}
    takes_enter = (QtWidgets.QPushButton, QtWidgets.QComboBox, QtWidgets.QLineEdit)

    class _StrayEnter(QtCore.QObject):
        def eventFilter(self, watched: Any, event: Any) -> bool:  # noqa: N802 (Qt override)
            if event.type() != QtCore.QEvent.Type.KeyPress or int(event.key()) not in enter:
                return False
            return not isinstance(watched.focusWidget(), takes_enter)

    guard = _StrayEnter(dialog)
    dialog.installEventFilter(guard)
    return guard


def _build_controls() -> Any:
    """Return the left side of the page, never lower than its wrapped texts and its table need.

    The smallest height that Qt gives a window does not count the lines that a text wraps to, so
    a long message took the rows of the table away in a small window (#2244).
    """
    from pyqtgraph.Qt import QtCore, QtWidgets

    changed = (QtCore.QEvent.Type.Resize, QtCore.QEvent.Type.LayoutRequest)

    class _Controls(QtWidgets.QWidget):
        def event(self, event: Any) -> bool:
            handled = super().event(event)
            layout = self.layout()
            # Folded away, this side has no width, and each text would wrap to a tall column: it
            # keeps the height it had. It is resized when it comes back.
            shown = layout is not None and self.width() >= layout.minimumSize().width()
            if event.type() in changed and shown:
                self.setMinimumHeight(layout.minimumHeightForWidth(self.width()))
            return handled

    return _Controls()


def _build_table() -> Any:
    """Return the empty table of the pairs, whose last column takes the width that is free."""
    from pyqtgraph.Qt import QtCore, QtWidgets

    class _PairTable(QtWidgets.QTableWidget):
        def fit_columns(self) -> None:
            """Give each column the width of its texts, and the last one the rest."""
            # An empty table has nothing to scroll to, also where its headers are cut.
            policy = QtCore.Qt.ScrollBarPolicy
            self.setHorizontalScrollBarPolicy(
                policy.ScrollBarAsNeeded if self.rowCount() else policy.ScrollBarAlwaysOff
            )
            self.resizeColumnsToContents()
            self.fill_width()

        def fill_width(self, *_args: object) -> None:
            # Not Qt's stretched last section: it is not stretched again after the columns are
            # resized, and it keeps its width when the table gets narrower.
            header, last = self.horizontalHeader(), self.columnCount() - 1
            others = header.length() - header.sectionSize(last)
            texts = max(self.sizeHintForColumn(last), header.sectionSizeHint(last))
            header.resizeSection(last, max(texts, self.viewport().width() - others))

        def resizeEvent(self, event: Any) -> None:  # noqa: N802 (Qt override)
            super().resizeEvent(event)
            self.fill_width()

        def minimumSizeHint(self) -> Any:  # noqa: N802 (Qt override)
            size = super().minimumSizeHint()
            height = self.horizontalHeader().sizeHint().height() + 2 * self.frameWidth()
            height += self.horizontalScrollBar().sizeHint().height()
            height += _MIN_ROWS * self.verticalHeader().defaultSectionSize()
            return QtCore.QSize(size.width(), max(size.height(), height))

    table = _PairTable(0, len(_COLUMNS))
    table.setAccessibleName("Bead pairs")
    table.setHorizontalHeaderLabels(_COLUMNS)
    table.verticalHeader().setVisible(False)
    table.setTabKeyNavigation(False)
    table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
    table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.ExtendedSelection)
    table.horizontalHeader().sectionResized.connect(table.fill_width)
    table.fit_columns()
    return table


@dataclasses.dataclass
class _Mapfile:
    """The map file the page writes: its path, and whether a fit may replace what is there."""

    path: str
    replace: bool


class MappingPage:
    """The window that makes, shows, revises and accepts one channel map.

    ``fit`` starts a [`MapCreateRequest`][tether.services.maps.MapCreateRequest] and returns
    whether it started; the caller gives its outcome to [`fit_finished`][
    tether.gui.mapping_page.MappingPage.fit_finished]. ``choose_output`` asks for the map file of
    a bead file, named after the path it gets, and returns its path and whether an existing file
    may be replaced, or ``None``.
    ``status`` shows one line in the main window, ``window`` is that window.

    ``project_path`` returns the open project, or ``None``, and ``run_write(label, work, done,
    background=False)`` runs ``work(project, guard)`` under its session lock, then
    ``done(result)``. ``curator`` returns the name of the person. ``use_map(source, path)`` sets
    the registration of the extraction page; without it, the page has no **Use in extraction**.

    Create this on the main thread, after the ``QApplication``; [`show`][
    tether.gui.mapping_page.MappingPage.show] shows it.
    """

    def __init__(
        self,
        *,
        fit: Callable[[MapCreateRequest], bool],
        choose_output: Callable[[str], tuple[str, bool] | None],
        status: Callable[[str], None],
        window: Any = None,
        project_path: Callable[[], Path | None] = lambda: None,
        run_write: Callable[..., bool] | None = None,
        curator: Callable[[], str | None] = lambda: None,
        use_map: Callable[[str, Path], object] | None = None,
    ) -> None:
        from tether.gui.task_service import TaskService

        self._fit = fit
        self._choose_output = choose_output
        self._status = status
        self._window = window
        self._project_path = project_path
        self._run_write = run_write
        self._curator = curator
        self._use_map = use_map
        self._tasks = TaskService(poll_ms=_POLL_MS)
        self._source = ""
        self._mapfile: _Mapfile | None = None
        self._image: Any = None
        self._image_of: tuple[tuple[int, int] | None, str] | None = None  # its frames
        self._frame_count: int | None = None  # of the bead file, None until it is read
        self._running: MapCreateRequest | None = None
        self._fitted: MapCreateRequest | None = None  # the request of the result on show
        self._result: MapCreateResult | None = None
        self._evidence: BeadEvidence | None = None
        self._names: list[str] = []  # the name of each pair of the evidence, by its row in it
        self._removed: set[str] = set()  # the names the next fit leaves out
        self._lost = 0  # how many removed pairs have no spot in the fit on show
        self._accepted_in: set[Path] = set()  # the projects that accepted the map on show
        #: The map files that no fit of this page may replace, each with the reason.
        self._kept: dict[Path, str] = {}
        self._gate_dialog: OverGateDialog | None = None
        self._build()

    # --- widgets ------------------------------------------------------------------

    def _build(self) -> None:
        from pyqtgraph.Qt import QtCore, QtWidgets

        from tether.gui import theme
        from tether.gui.indicators import BusyIndicator

        dialog = self._dialog = QtWidgets.QDialog(self._window)
        self._enter_guard = _ignore_stray_enter(dialog)
        dialog.setWindowTitle("Channel mapping")
        dialog.setAccessibleName("Channel mapping")
        dialog.setWindowFlag(QtCore.Qt.WindowType.WindowMaximizeButtonHint, True)
        column = QtWidgets.QVBoxLayout(dialog)
        splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Horizontal)
        column.addWidget(splitter, 1)
        controls = _build_controls()
        left = QtWidgets.QVBoxLayout(controls)
        left.setContentsMargins(0, 0, 0, 0)
        splitter.addWidget(controls)

        form = QtWidgets.QFormLayout()
        left.addLayout(form)
        self._source_label = QtWidgets.QLabel("None chosen")
        self._source_label.setAccessibleName("Bead file")
        self._source_label.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self._source_label.setWordWrap(True)
        choose = QtWidgets.QPushButton("&Choose…")
        choose.setAccessibleName("Choose the bead image or video")
        choose.clicked.connect(self.choose_bead_file)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(self._source_label, 1)
        row.addWidget(choose)
        form.addRow("Bead file", row)
        self._build_frames(form)
        self._channels = QtWidgets.QComboBox()
        for side, text in CHANNEL_TEXTS.items():
            self._channels.addItem(text, side)
        self._channels.setToolTip("Where the two channels are in the bead image.")
        self._channels.currentIndexChanged.connect(self._channels_changed)
        form.addRow("C&hannels", self._channels)
        self._method = QtWidgets.QComboBox()
        self._method.addItems(METHODS)
        self._method.setToolTip("How the bead spots are found.")
        self._method.currentIndexChanged.connect(self._settings_changed)
        form.addRow("Detection &method", self._method)
        self._threshold = QtWidgets.QLineEdit()
        self._threshold.setPlaceholderText("the method's own")
        self._threshold.setToolTip(
            "The share of the image's maximum that a spot must reach, from 0 to below 1. The "
            "wavelet method sets its own limit from the noise and does not use it."
        )
        self._threshold.textChanged.connect(self._settings_changed)
        form.addRow("Detection &threshold", self._threshold)
        self._steps_text = QtWidgets.QLineEdit()  # one line, however many steps there are
        self._steps_text.setAccessibleName("Default frame steps of the map")
        self._steps_text.setReadOnly(True)
        self._steps_button = QtWidgets.QPushButton("Chan&ge")
        self._steps_button.setCheckable(True)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(self._steps_text, 1)
        row.addWidget(self._steps_button)
        form.addRow("Default frame steps", row)

        self._fit_button = QtWidgets.QPushButton("&Fit")
        self._fit_button.clicked.connect(self.fit)
        self._busy = BusyIndicator()
        row = QtWidgets.QHBoxLayout()
        row.addWidget(self._fit_button)
        row.addWidget(self._busy)
        row.addStretch(1)
        left.addLayout(row)
        self._message = QtWidgets.QLabel(NO_FILE_TEXT)
        self._message.setAccessibleName("Mapping message")
        self._quality = QtWidgets.QLabel()
        self._quality.setAccessibleName("Quality record")
        for label in (self._message, self._quality):
            label.setWordWrap(True)
            label.setTextFormat(QtCore.Qt.TextFormat.PlainText)
            left.addWidget(label)

        table = self._table = _build_table()
        table.itemSelectionChanged.connect(self._show_selection)
        left.addWidget(table, 1)
        self._pair_buttons: list[Any] = []
        row = QtWidgets.QHBoxLayout()
        for text, slot in (
            ("&Remove pairs", self.remove_selected),
            ("&Put back", self.put_back_selected),
        ):
            button = QtWidgets.QPushButton(text)
            button.clicked.connect(slot)
            row.addWidget(button)
            self._pair_buttons.append(button)
        row.addStretch(1)
        left.addLayout(row)
        left.addWidget(self._build_steps(), 1)

        splitter.addWidget(self._build_view())
        splitter.setStretchFactor(1, 1)
        box = QtWidgets.QDialogButtonBox()
        role = QtWidgets.QDialogButtonBox.ButtonRole
        self._accept_button = box.addButton("&Accept map", role.ActionRole)
        self._accept_button.clicked.connect(self.accept)
        self._use_button: Any = None
        if self._use_map is not None:
            self._use_button = box.addButton("&Use in extraction", role.ActionRole)
            self._use_button.clicked.connect(self.use_in_extraction)
        box.addButton("C&lose", role.RejectRole).clicked.connect(dialog.reject)
        column.addWidget(box)
        # Each button of a dialog takes Return while it has the focus; this one takes it from the
        # fields too. Only a button that is in the dialog already can be its default.
        self._fit_button.setDefault(True)
        # Wide enough for each column of the table; the image takes the rest.
        splitter.setSizes([485, 690])
        dialog.resize(1190, 680)
        self.apply_theme(theme.current())
        theme.subscribe(self.apply_theme)

    def _build_frames(self, form: Any) -> None:
        """Build the row of a video's frames: the first, the last, and the projection (#2762)."""
        from pyqtgraph.Qt import QtCore, QtWidgets

        self._first_frame, self._last_frame = QtWidgets.QLineEdit(), QtWidgets.QLineEdit()
        self._first_frame.setAccessibleName("First frame of the video")
        self._last_frame.setAccessibleName("Last frame of the video")
        for field in (self._first_frame, self._last_frame):  # 5 digits in the smallest window too
            field.setMinimumWidth(field.fontMetrics().horizontalAdvance("0" * 7))
        self._projection = QtWidgets.QComboBox()
        for name, text in PROJECTION_TEXTS.items():
            self._projection.addItem(text, name)
        self._frames_tip = {
            self._first_frame: "The first frame of the video to use, counted from 1.",
            self._last_frame: "The last frame of the video to use. This frame is used too.",
            self._projection: "How the frames become one image: the largest value of each "
            "pixel, or its mean.",
        }
        row = QtWidgets.QHBoxLayout()
        row.addWidget(self._first_frame, 1)
        row.addWidget(QtWidgets.QLabel("to"))
        row.addWidget(self._last_frame, 1)
        label = QtWidgets.QLabel("Pro&jection")
        label.setBuddy(self._projection)
        row.addWidget(label)
        row.addWidget(self._projection)
        label = QtWidgets.QLabel("&Video frames")
        label.setBuddy(self._first_frame)
        form.addRow(label, row)
        self._frames_timer = QtCore.QTimer(self._dialog)
        self._frames_timer.setSingleShot(True)
        self._frames_timer.setInterval(_FRAMES_MS)
        self._frames_timer.timeout.connect(self._read_frames)
        self._set_frame_count(None)
        self._first_frame.textChanged.connect(self._frames_changed)
        self._last_frame.textChanged.connect(self._frames_changed)
        self._projection.currentIndexChanged.connect(self._frames_changed)

    def _build_steps(self) -> Any:
        """Build the control of the default frame steps, which takes the place of the pairs.

        It scrolls, so that no part of it is cut or covered in a small window (#1437).
        """
        from pyqtgraph.Qt import QtWidgets

        content = QtWidgets.QWidget()
        column = QtWidgets.QVBoxLayout(content)
        column.setContentsMargins(0, 0, 0, 0)
        note = QtWidgets.QLabel(_STEPS_TEXT)
        note.setWordWrap(True)
        column.addWidget(note)
        self._steps = StepsEditor(
            changed=self._steps_changed,
            say=self._say,
            targets={"frame_steps": "Whole frame, before the split"},
        )
        column.addWidget(self._steps.widget)
        column.addStretch(1)
        area = self._steps_area = QtWidgets.QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        area.setWidget(content)
        area.setMinimumHeight(_STEPS_HEIGHT)
        self._steps_button.toggled.connect(self._edit_steps)
        self._edit_steps(False)
        self._show_steps()
        return area

    def _edit_steps(self, on: bool) -> None:
        """**Change** and **Done**: show the default frame steps in the place of the pairs."""
        self._steps_button.setText("D&one" if on else "Chan&ge")
        self._steps_button.setAccessibleName(
            "Show the pairs again" if on else "Change the default frame steps of the map"
        )
        for part in (self._table, *self._pair_buttons):
            part.setVisible(not on)
        self._steps_area.setVisible(on)

    def _build_view(self) -> Any:
        import pyqtgraph as pg
        from pyqtgraph.Qt import QtCore, QtWidgets

        colors = map_service.EVIDENCE_COLORS
        self._graphics = pg.GraphicsLayoutWidget()
        self._graphics.setAccessibleName("Bead image with the spots and the pairs")
        self._graphics.setMinimumSize(320, 240)
        self._view = self._graphics.addViewBox(row=0, col=0, lockAspect=True)
        self._view.invertY(True)
        self._image_item = pg.ImageItem(axisOrder="row-major")
        # pyqtgraph paints pixel [row, col] over (col, row)-(col + 1, row + 1); a spot's (x, y)
        # is a pixel centre, so the image is moved to put each centre on its integer.
        self._image_item.setPos(-0.5, -0.5)
        self._view.addItem(self._image_item)
        self._whole = True  # whether the view shows the whole image, not a part a person chose
        self._view.sigResized.connect(self._view_resized)
        self._view.sigRangeChangedManually.connect(self._view_moved)
        # Under the dots, or a line hides the dot that it ends on.
        self._lines = pg.PlotCurveItem(pen=pg.mkPen(colors["residual"], width=2))
        self._view.addItem(self._lines, ignoreBounds=True)
        self._outlines: dict[str, tuple[Any, Any]] = {}
        self._spots: dict[str, Any] = {}
        self._pairs: dict[str, Any] = {}
        for channel in ("donor", "acceptor"):
            pen = pg.mkPen(colors[channel], width=1, style=QtCore.Qt.PenStyle.DashLine)
            outline = pg.PlotCurveItem(pen=pen)
            # Outside the image, so it covers no spot, and on the ground of the legend.
            name = pg.TextItem(channel, color=colors[channel], fill=colors["ground"])
            name.setVisible(False)  # until there is an image
            dots = pg.ScatterPlotItem(symbol="o", size=4, pen=None, brush=colors[channel])
            rings = pg.ScatterPlotItem(symbol="o", size=13, brush=None)
            rings.sigClicked.connect(self._pair_clicked)
            for item in (outline, name, dots, rings):
                self._view.addItem(item, ignoreBounds=True)
            self._outlines[channel] = (outline, name)
            self._spots[channel], self._pairs[channel] = dots, rings
        chosen = pg.mkPen(colors["text"])
        self._chosen = pg.ScatterPlotItem(symbol="s", size=20, brush=None, pen=chosen)
        self._view.addItem(self._chosen, ignoreBounds=True)
        side = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(side)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._graphics, 1)
        words = (
            ("donor", "● donor spot"),
            ("acceptor", "● acceptor spot"),
            ("removed", "× removed pair"),
            ("residual", f"━ residual, {map_service.RESIDUAL_SCALE:g} times as long"),
            ("text", "A ring marks a spot of a pair."),
        )
        # The colors are chosen for the dark image, so the legend sits on a dark ground too.
        legend = QtWidgets.QLabel(
            " &nbsp; ".join(
                f'<span style="color:{colors[key]}">{text}</span>' for key, text in words
            )
        )
        legend.setAccessibleName("Marks on the bead image")
        legend.setWordWrap(True)
        legend.setStyleSheet(f"background: {colors['ground']}; padding: 4px;")
        layout.addWidget(legend)
        self._whole_button = QtWidgets.QPushButton("Show &whole image")
        self._whole_button.setToolTip("Show the whole bead image again after a zoom or a drag.")
        self._whole_button.clicked.connect(self.show_whole_image)
        self._whole_button.setEnabled(False)  # no image yet
        row = QtWidgets.QHBoxLayout()
        row.addWidget(self._whole_button)
        row.addStretch(1)
        layout.addLayout(row)
        return side

    def apply_theme(self, active: Theme) -> None:
        """Set the background of the image view from ``active`` (a theme change)."""
        from tether.gui import theme

        theme.style_graphics(self._graphics, active)

    # --- the state a test reads ---------------------------------------------------

    @property
    def dialog(self) -> Any:
        """The ``QDialog`` of the page."""
        return self._dialog

    @property
    def channels(self) -> Any:
        """The **Channels** list; its data is the donor half."""
        return self._channels

    @property
    def first_frame(self) -> Any:
        """The field of a video's first frame, counted from 1; empty is the first one."""
        return self._first_frame

    @property
    def last_frame(self) -> Any:
        """The field of a video's last frame, which is used too; empty is the last one."""
        return self._last_frame

    @property
    def projection(self) -> Any:
        """The **Projection** list; its data is the name that the request takes."""
        return self._projection

    @property
    def method(self) -> Any:
        """The **Detection method** list."""
        return self._method

    @property
    def threshold(self) -> Any:
        """The **Detection threshold** field."""
        return self._threshold

    @property
    def steps(self) -> StepsEditor:
        """The control of the map's default frame steps (#1437)."""
        return self._steps

    @property
    def steps_button(self) -> Any:
        """**Change**, which shows the steps in the place of the pairs, and **Done** then."""
        return self._steps_button

    @property
    def table(self) -> Any:
        """The table of the pairs, the largest residual first."""
        return self._table

    @property
    def fit_button(self) -> Any:
        """The **Fit** button, **Fit again** once a fit ran."""
        return self._fit_button

    @property
    def whole_button(self) -> Any:
        """The **Show whole image** button."""
        return self._whole_button

    @property
    def accept_button(self) -> Any:
        """The **Accept map** button."""
        return self._accept_button

    @property
    def use_button(self) -> Any:
        """The **Use in extraction** button, or ``None``."""
        return self._use_button

    @property
    def message(self) -> str:
        """The message under **Fit**: what to do, what went wrong or what was recorded."""
        return self._message.text()

    @property
    def quality(self) -> str:
        """The quality record on show, ``""`` when no map is."""
        return self._quality.text()

    @property
    def gate_dialog(self) -> OverGateDialog | None:
        """The dialog that asks about a map over its gate, ``None`` when none waits."""
        return self._gate_dialog

    @property
    def busy(self) -> bool:
        """Whether a fit or the read of a bead image runs or waits, its outcome not applied."""
        return self._running is not None or self._tasks.busy or self._frames_timer.isActive()

    @property
    def marks(self) -> dict[str, int]:
        """How many of each mark the image shows, by ``donor``, ``pairs``, ``residuals`` …."""
        ends = self._lines.xData
        return {
            "donor": len(self._spots["donor"].data),
            "acceptor": len(self._spots["acceptor"].data),
            "pairs": len(self._pairs["donor"].data),
            "residuals": 0 if ends is None else len(ends) // 2,
            "chosen": len(self._chosen.data),
        }

    # --- the bead file and the settings -------------------------------------------

    def show(self) -> None:
        """Show the page, in front of the main window."""
        self._dialog.show()
        self._dialog.raise_()
        self._dialog.activateWindow()

    def choose_bead_file(self) -> None:
        """**Choose…**: ask for the bead file."""
        from pyqtgraph.Qt import QtWidgets

        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self._dialog,
            "Bead image or video",
            "",
            "Bead image or video (*.tif *.tiff);;All files (*)",
        )
        self.show()  # macOS brings the main window to the front when a file dialog closes
        if path:
            self.set_bead_file(path)

    def set_bead_file(self, path: str | PathLike[str]) -> bool:
        """Take ``path`` as the bead file, and show its image; return whether it was taken.

        The map on show is forgotten: a new bead file makes a new map, in a file of its own.
        """
        if self._refuse_while_running():
            return False
        self._source = str(path)
        self._source_label.setText(Path(path).name)
        self._source_label.setToolTip(self._source)
        self._mapfile = None
        self._fit_button.setText("&Fit")
        self._image = None
        self._set_frame_count(None)
        self._forget_pairs()
        self._say(f"Reading {Path(path).name}…")
        self._start_read(None, "max")
        return True

    def _start_read(self, frames: tuple[int, int] | None, projection: str) -> None:
        """Read the image of these frames in the background, in place of any earlier read."""
        self._tasks.abandon()
        self._tasks.start(
            _read_bead_file,
            self._source,
            frames,
            projection,
            context=(frames, projection),
            on_finished=self._image_read,
        )

    def _image_read(self, outcome: TaskOutcome) -> None:
        from tether.gui.tasks import TaskState

        done = outcome.state is TaskState.DONE
        if done and outcome.value[1] != self._frame_count:
            self._set_frame_count(outcome.value[1])
        if self._evidence is not None or outcome.context != self._asked_image():
            return  # a fit that ended first shows its own image, or other frames are chosen now
        if not done:
            self._say(f"This file gives no map: {outcome.error}")
            return
        first = self._image is None
        self._image, _count, problem = outcome.value
        self._image_of = outcome.context
        self._draw()
        if first:
            self.show_whole_image()
        if self._running is None:
            self._say(f"These frames give no map: {problem}." if problem else _CHECK_TEXT)

    def _set_frame_count(self, count: int | None) -> None:
        """Empty the fields of the frames, and turn them on for a video of ``count`` frames."""
        reason = NO_IMAGE_REASON if count is None else ONE_IMAGE_REASON if count == 1 else ""
        self._frame_count = count
        self._frames_timer.stop()
        for field, tip in self._frames_tip.items():
            field.blockSignals(True)
            if field is self._projection:
                field.setCurrentIndex(0)
            else:
                field.clear()
                number = 1 if field is self._first_frame else count
                field.setPlaceholderText("" if reason else str(number))
            field.blockSignals(False)
            field.setEnabled(not reason)
            field.setToolTip(reason_tooltip(reason or tip))
            field.setAccessibleDescription(reason)

    def _frames(self) -> tuple[int, int] | None | str:
        """Return the chosen frames as the request takes them, or why they are refused."""
        texts = (self._first_frame.text().strip(), self._last_frame.text().strip())
        count = self._frame_count
        if count is None or not any(texts):
            return None
        try:
            first, last = int(texts[0] or 1), int(texts[1] or count)
        except ValueError:
            first = last = 0
        if not 1 <= first <= last <= count:
            return (
                f"This video has {count} frames. Give a first and a last frame from 1 to {count}, "
                "the first one not after the last."
            )
        return None if (first, last) == (1, count) else (first - 1, last)

    def _asked_image(self) -> tuple[tuple[int, int] | None | str, str]:
        """Return the frames and the projection that the fields ask for."""
        return self._frames(), self._projection.currentData()

    def _frames_changed(self, *_args: object) -> None:
        self._settings_changed()
        if self._evidence is None:  # the image of a fit stays, with the spots found on it
            self._frames_timer.start()

    def _read_frames(self) -> None:
        """Show the image of the chosen frames, or say why there is none."""
        if self._evidence is not None or self._running is not None:
            return  # the image of the fit is on show, or comes
        frames, projection = self._asked_image()
        if isinstance(frames, str):
            self._say(frames)
        elif self._tasks.busy or self._image is None or (frames, projection) != self._image_of:
            self._start_read(frames, projection)
        else:
            self._say(_CHECK_TEXT)

    def _refresh_image(self) -> None:
        """Read the image again when it is not of the chosen frames and no fit explains it."""
        changed = self._asked_image() != self._image_of
        if self._evidence is None and self._frame_count is not None and changed:
            self._frames_timer.start()

    def _channels_changed(self, *_args: object) -> None:
        # A pair is named by its place in the donor channel, which is another part of the image
        # now: the pairs of the old layout mean nothing.
        self._forget_pairs()
        self._draw()
        if self._source and self._running is None:
            self._say(STALE_TEXT if self._mapfile is not None else "Click Fit to find the pairs.")

    def _steps_changed(self) -> None:
        self._show_steps()
        self._settings_changed()

    def _show_steps(self) -> None:
        self._steps_text.setText(self._steps.text() or "none")
        self._steps_text.setCursorPosition(0)

    def _settings_changed(self, *_args: object) -> None:
        if self._result is not None and self._running is None:
            if self._stale():
                self._say(STALE_TEXT)
            else:
                self._say_of_map("These are the settings of the map on show.")

    def _forget_pairs(self) -> None:
        self._result = self._fitted = self._evidence = None
        self._names = []
        self._removed = set()
        self._accepted_in = set()
        self._lost = 0
        self._quality.setText("")
        self._fill_table()
        self._draw()
        self._refresh_image()

    def request(self) -> MapCreateRequest | str:
        """Return the fit the page asks for, or why it is refused."""
        if not self._source:
            return NO_FILE_TEXT
        text = self._threshold.text().strip()
        try:
            threshold = float(text) if text else None
        except ValueError:
            threshold = math.nan
        if threshold is not None and not 0 <= threshold < 1:
            return f"Detection threshold must be a number from 0 to below 1, not {text!r}."
        method = self._method.currentText()
        if threshold is not None and method == METHODS[0]:
            return (
                "The wavelet method does not use a threshold. Choose another detection method, "
                "or clear Detection threshold."
            )
        steps = self._steps.text()
        try:
            read_steps(steps)
        except RequestRefused as exc:
            return f"Default frame steps: {exc}."
        frames = self._frames()
        if isinstance(frames, str):
            return frames
        start, stop = frames or (None, None)
        mapfile = self._mapfile or _Mapfile("", False)
        return MapCreateRequest(
            source=self._source,
            output=mapfile.path,
            overwrite=mapfile.replace,
            frame_start=start,
            frame_stop=stop,
            projection=self._projection.currentData(),
            donor_side=self._channels.currentData(),
            frame_steps=steps or None,
            detection_mode=method,
            detection_threshold=threshold,
            removed_pairs=tuple(sorted(self._removed)),
        )

    def _stale(self) -> bool:
        """Whether the page asks for another fit than the one on show."""
        asked = self.request()
        if isinstance(asked, str) or self._fitted is None:
            return True
        return (
            dataclasses.replace(asked, output=self._fitted.output, overwrite=self._fitted.overwrite)
            != self._fitted
        )

    # --- the fit ------------------------------------------------------------------

    def fit(self) -> bool:
        """**Fit**: find the spots and the pairs and fit the map; return whether it started.

        The first fit of a bead file asks for the map file. A fit again replaces that file and
        its report, until the map is accepted or given to the extraction page. That map stays as
        it is: the next fit asks for a file, and refuses the one of such a map. It also refuses
        the file of a map that the open project records as accepted.
        """
        if self._refuse_while_running():
            return False
        refusal = self.request()
        if isinstance(refusal, str):
            self._say(refusal)
            return False
        if self._mapfile is None:
            chosen = self._choose_output(self._output_name())
            self.show()  # the page says what comes next, and macOS can cover it
            if chosen is None:
                self._say("Nothing was fitted: the map needs a file name.")
                return False
            why = self._why_kept(Path(chosen[0]))
            if why is not None:
                button = self._fit_button.text().replace("&", "")
                self._say(
                    f"Nothing was fitted: {Path(chosen[0]).name} belongs to {why}. Click {button} "
                    "and choose another file name."
                )
                self._status(self.message)
                return False
            self._mapfile = _Mapfile(*chosen)
        request = self.request()
        if isinstance(request, str) or not self._fit(request):
            self._say("Not started: another channel-map command is running. Try again after it.")
            return False
        self._running = request
        self._say("Finding the spots and fitting the map…")
        self._busy.start("Fitting the channel map")
        return True

    def _output_name(self) -> str:
        """Return the bead file's path, with a number when its map file has a kept name."""
        source = Path(self._source)
        kept = {path.stem.lower() for path in self._kept}
        name, number = source.stem, 1
        while name.lower() in kept:
            number += 1
            name = f"{source.stem}-{number}"
        return str(source.with_stem(name))

    def _keep(self, path: Path, why: str) -> None:
        """Let no later fit replace the map file ``path``: the next one asks for a file."""
        self._mapfile = None
        self._kept[path] = why

    def _why_kept(self, path: Path) -> str | None:
        """Return whose map a map saved at ``path`` would replace, or ``None`` for no kept map."""
        report, _png = map_service.report_paths(path)
        for kept, why in self._kept.items():
            other, _png = map_service.report_paths(kept)
            # Two spellings can be one file, on a disk that ignores case or through a link.
            if report == other or (report.exists() and other.exists() and report.samefile(other)):
                return why
        project = self._project_path()
        if project is not None and map_service.is_accepted(project, path):
            self._keep(path, _accepted_text(project))  # accepted before Tether started
            return self._kept[path]
        return None

    def fit_finished(self, outcome: TaskOutcome) -> None:
        """Show the outcome of the fit that the page started; ignore any other command's."""
        from tether.gui.tasks import TaskState

        request, self._running = self._running, None
        if request is None or outcome.context is not request:
            self._running = request
            return
        self._busy.stop()
        self._fit_button.setText("&Fit again")
        assert self._mapfile is not None  # fit() named it before it started
        done = outcome.state is TaskState.DONE
        holder = outcome.value if done else getattr(outcome.error, "__cause__", None)
        evidence: BeadEvidence | None = getattr(holder, "evidence", None)
        lost: tuple[str, ...] = ()
        if evidence is not None:
            # The spot of a removed pair can move a little under another detection method: from
            # here on the pair has the name that it has in this fit.
            self._removed = set(map_service.current_names(evidence, self._removed)[0])
            asked, lost = map_service.current_names(evidence, request.removed_pairs)
            request = dataclasses.replace(request, removed_pairs=asked)
        if done:
            result: MapCreateResult = outcome.value
            self._mapfile.replace = True  # the file there is this page's own now
            self._result, self._fitted, self._accepted_in = result, request, set()
            self._lost = len(lost)
            self._quality.setText(quality_text(result, request.rms_gate))
            self._steps_button.setChecked(False)  # the pairs of this map are next to look at
            if self._stale():  # the settings changed while the fit ran
                self._say(STALE_TEXT)
            else:
                self._say_of_map(
                    "The map is over its gate. Remove the pairs with the largest residuals and "
                    "fit again, or accept the map with a flag."
                    if result.low_confidence
                    else "Check the pairs. Then accept the map, or change it and fit again."
                )
        else:
            text = failure_text(outcome.error)
            if self._result is not None:
                text += f" {self._result.path.name} still holds the last map."
            if evidence is None:
                self._mapfile = None  # the file or its folder may be the reason
                text += " The next fit asks for the map file again."
            self._result = self._fitted = None
            self._quality.setText("")
            self._say(text)
        if request.donor_side != self._channels.currentData():
            self._forget_pairs()  # the layout changed while the fit ran: these are its old pairs
            return
        first = self._image is None
        self._evidence = evidence
        if evidence is not None:
            self._image = evidence.image
            start, stop = request.frame_start, request.frame_stop
            frames = None if start is None or stop is None else (start, stop)
            self._image_of = (frames, request.projection)
        self._refresh_image()
        self._names = [] if evidence is None else map_service.pair_names(evidence)
        self._fill_table()
        self._draw()
        if first:
            self.show_whole_image()

    def _refuse_while_running(self) -> bool:
        if self._running is not None:
            self._say(_WAIT_TEXT)
        return self._running is not None

    def _say(self, text: str) -> None:
        self._message.setText(text)

    def _say_of_map(self, text: str) -> None:
        """Say ``text`` about the map on show, and which removed pairs its fit did not find."""
        self._say(f"{text} {_lost_text(self._lost)}" if self._lost else text)

    # --- the pairs ----------------------------------------------------------------

    def _state_text(self, index: int) -> str:
        assert self._evidence is not None
        used, wanted = bool(self._evidence.used[index]), self._names[index] not in self._removed
        if used == wanted:
            return _USED if used else _REMOVED
        return _USE_NEXT if wanted else _REMOVE_NEXT

    def _fill_table(self) -> None:
        """List the pairs, the largest residual first."""
        import numpy as np
        from pyqtgraph.Qt import QtCore, QtWidgets

        table, evidence = self._table, self._evidence
        table.blockSignals(True)
        table.setRowCount(0)
        if evidence is not None:
            residuals = evidence.residuals
            order = np.argsort(-np.nan_to_num(residuals), kind="stable")
            table.setRowCount(len(order))
            for row, index in enumerate(int(i) for i in order):
                donor, acceptor = evidence.donor_pairs[index], evidence.acceptor_pairs[index]
                residual = residuals[index]
                texts = (
                    str(index + 1),
                    f"{donor[0]:.1f}, {donor[1]:.1f}",
                    f"{acceptor[0]:.1f}, {acceptor[1]:.1f}",
                    f"{residual:.3f}" if math.isfinite(residual) else "no map",
                    self._state_text(index),
                )
                for col, text in enumerate(texts):
                    table.setItem(row, col, QtWidgets.QTableWidgetItem(text))
                table.item(row, 0).setData(QtCore.Qt.ItemDataRole.UserRole, index)
        table.fit_columns()
        table.scrollToTop()  # the largest residuals, also after a fit again
        table.blockSignals(False)

    def _index(self, row: int) -> int:
        from pyqtgraph.Qt import QtCore

        return int(self._table.item(row, 0).data(QtCore.Qt.ItemDataRole.UserRole))

    def selected_pairs(self) -> list[int]:
        """Return the numbers of the selected pairs, counted from 0, in ascending order."""
        rows = self._table.selectionModel().selectedRows()
        return sorted(self._index(row.row()) for row in rows)

    def select_pairs(self, indices: list[int]) -> None:
        """Select the pairs with these numbers, counted from 0, and no other."""
        from pyqtgraph.Qt import QtCore

        flag = QtCore.QItemSelectionModel.SelectionFlag
        self._table.clearSelection()
        for row in range(self._table.rowCount()):
            if self._index(row) in indices:
                cell = self._table.model().index(row, 0)
                self._table.selectionModel().select(cell, flag.Select | flag.Rows)
                self._table.scrollTo(cell)

    def remove_selected(self) -> None:
        """**Remove pairs**: leave the selected pairs out of the next fit."""
        self._mark(remove=True)

    def put_back_selected(self) -> None:
        """**Put back**: use the selected pairs in the next fit."""
        self._mark(remove=False)

    def _mark(self, *, remove: bool) -> None:
        if self._refuse_while_running():
            return
        chosen = self.selected_pairs()
        if not chosen:
            self._say("Select one or more pairs in the table or on the image first.")
            return
        names = {self._names[i] for i in chosen}
        self._removed = self._removed | names if remove else self._removed - names
        for row in range(self._table.rowCount()):
            self._table.item(row, len(_COLUMNS) - 1).setText(self._state_text(self._index(row)))
        self._table.fill_width()
        self._draw()
        if self._result is not None and not self._stale():
            self._say_of_map("These are the pairs of the map on show.")
        else:
            count = len(self._removed)
            pairs = (
                "No pair is" if not count else "1 pair is" if count == 1 else f"{count} pairs are"
            )
            self._say(f"{pairs} marked as removed. Click Fit again to see the result.")

    def _pair_clicked(self, _item: object, points: Any, *_event: object) -> None:
        if len(points):
            self.select_pairs([int(points[0].data())])

    # --- the image ----------------------------------------------------------------

    def show_whole_image(self) -> None:
        """**Show whole image**: show all of the image, with the names of the channels round it."""
        self._whole = True
        if self._image is None:
            return
        rows, cols = self._image.shape
        width, height = self._view.width(), self._view.height()
        name = max(item.textItem.boundingRect().height() for _line, item in self._outlines.values())
        # The margins are in pixels of the screen, so they are a share of the view.
        across = cols * _MARGIN / max(width - 2 * _MARGIN, 1.0)
        down = rows * (name + _MARGIN) / max(height - 2 * (name + _MARGIN), 1.0)
        self._view.setRange(
            xRange=(-0.5 - across, cols - 0.5 + across),
            yRange=(-0.5 - down, rows - 0.5 + down),
            padding=0,
        )

    def _view_moved(self, *_args: object) -> None:
        self._whole = False

    def _view_resized(self, *_args: object) -> None:
        if self._whole:  # the margin for the names is another share of the new size
            self.show_whole_image()

    def _draw(self) -> None:
        """Draw the image, the outlines of the channels, and the evidence when there is some."""
        import numpy as np
        import pyqtgraph as pg

        image, evidence = self._image, self._evidence
        self._whole_button.setEnabled(image is not None)
        if image is None:
            self._image_item.clear()
        else:
            low, high = np.percentile(image, [1, 99.5])
            self._image_item.setImage(image, levels=(float(low), float(max(high, low + 1e-9))))
        rects = None
        if image is not None:
            rects = map_service.channel_rectangles(self._channels.currentData(), *image.shape)
        for channel, (outline, name) in self._outlines.items():
            name.setVisible(rects is not None)
            if rects is None:
                outline.setData([], [])
                continue
            y1, x1, y2, x2 = rects[channel]
            left, top, right, bottom = x1 - 1.5, y1 - 1.5, x2 - 0.5, y2 - 0.5
            outline.setData([left, right, right, left, left], [top, top, bottom, bottom, top])
            # Above the image for the channel at its top, below it for the lower one of two.
            above = y1 == 1
            name.setAnchor((0, 1) if above else (0, 0))
            name.setPos(left, top if above else bottom)
        if evidence is None:
            for item in (*self._spots.values(), *self._pairs.values()):
                item.clear()
            self._lines.setData([], [])
            self._chosen.clear()
            return
        keep = np.array([name not in self._removed for name in self._names], dtype=bool)
        colors = map_service.EVIDENCE_COLORS
        removed = pg.mkPen(colors["removed"], width=2)
        for channel, spots, pairs in (
            ("donor", evidence.donor_spots, evidence.donor_pairs),
            ("acceptor", evidence.acceptor_spots, evidence.acceptor_pairs),
        ):
            self._spots[channel].setData(pos=evidence.in_frame(channel, spots))
            ring = pg.mkPen(colors[channel], width=1)
            self._pairs[channel].setData(
                pos=evidence.in_frame(channel, pairs),
                symbol=["o" if k else "x" for k in keep],
                pen=[ring if k else removed for k in keep],
                data=np.arange(len(keep)),
            )
        start, end = evidence.residual_lines(map_service.RESIDUAL_SCALE)
        drawn = keep & np.isfinite(end).all(axis=1)
        ends = np.stack([start[drawn], end[drawn]], axis=1).reshape(-1, 2)
        self._lines.setData(ends[:, 0], ends[:, 1], connect="pairs")
        self._show_selection()

    def _show_selection(self) -> None:
        """Mark the selected pairs on the image, in both channels."""
        import numpy as np

        evidence = self._evidence
        if evidence is None:
            self._chosen.clear()
            return
        chosen = self.selected_pairs()
        points = [
            evidence.in_frame("donor", evidence.donor_pairs[chosen]),
            evidence.in_frame("acceptor", evidence.acceptor_pairs[chosen]),
        ]
        self._chosen.setData(pos=np.concatenate(points))

    # --- accept -------------------------------------------------------------------

    def _map_on_show(self) -> MapCreateResult | None:
        """Return the map on show, or ``None`` after saying why it cannot be taken."""
        if self._refuse_while_running():
            return None
        if self._result is None:
            self._say(_NO_MAP_TEXT if self._source else NO_FILE_TEXT)
            return None
        if self._stale():
            self._say(STALE_TEXT)
            return None
        return self._result

    def accept(self) -> bool:
        """**Accept map**: record the acceptance; return whether it was recorded.

        A map over its gate asks first, and is recorded after **Accept with a flag**.
        """
        result = self._map_on_show()
        if result is None or self._gate_dialog is not None:
            return False
        project = self._project_path()
        if project is None or self._run_write is None:
            self._say(NO_PROJECT_TEXT)
            return False
        if project in self._accepted_in:
            self._say(f"This map is accepted already in {project.name}.")
            return False
        if not result.low_confidence:
            return self._record(result)
        assert self._fitted is not None and result.evidence is not None  # a fit of this page
        from tether.services.extract import OverGateRefused

        refused = OverGateRefused(result.rms_residual, self._fitted.rms_gate, result.n_pairs)
        self._gate_dialog = OverGateDialog(
            refused,
            str(result.path),
            on_choice=lambda choice, tmap: self._answer_gate(choice, tmap, project),
            words=map_words(result.path.name),
            parent=self._dialog,
        )
        self._gate_dialog.open()
        return False

    def _answer_gate(self, choice: OverGateChoice, tmap: str | None, asked: Path) -> None:
        """Carry out the answer on a map over its gate, asked with the project ``asked`` open."""
        self._gate_dialog = None
        self.show()  # the main window can be in front after the dialog
        if choice is OverGateChoice.ACCEPT and self._result is not None:
            project = self._project_path()  # an extraction that ends opens its own project
            if project is None:
                self._say(NO_PROJECT_TEXT)
            elif project != asked:
                self._say(
                    f"Not accepted: the question was about {asked.name}, and {project.name} is "
                    f"open now. Click Accept map again to accept the map in {project.name}."
                )
            else:
                self._record(self._result)
        elif choice is OverGateChoice.IMPORT_TMAP and tmap and self._use_map is not None:
            self._use_map("tmap", Path(tmap))
            self._say(f"Not accepted. The extraction page uses {Path(tmap).name} instead.")
        else:
            self._say("Not accepted. Change the settings or remove pairs, then fit again.")

    def _record(self, result: MapCreateResult) -> bool:
        assert self._run_write is not None
        by = self._curator()

        def work(project: Any, guard: Callable[[], None]) -> Any:
            return map_service.accept_map(
                project, result.path, map_id=result.map_id, by=by, write_guard=guard
            )

        # One small row, written in place: it runs now, not on the background service.
        if self._run_write("Accept map", work, self._recorded, background=False):
            return True
        self._say("Not accepted. The status bar of the main window says why.")
        return False

    def _recorded(self, approval: Any) -> None:
        assert self._result is not None
        project = self._project_path()
        assert project is not None  # the write that ends here was in it
        self._keep(self._result.path, _accepted_text(project))  # the evidence of the record
        self._accepted_in.add(project)
        when = approval.timestamp[:16].replace("T", " ")
        text = f"Accepted by {approval.actor} on {when} UTC, recorded in {project.name}."
        if self._use_map is not None:
            self._use_map("map-file", self._result.path)
            text += " The extraction page uses this map."
        self._say(text)
        self._status(f"Channel map {self._result.path.name}: {text}")

    def use_in_extraction(self) -> bool:
        """**Use in extraction**: give the map to the extraction page, accepted or not."""
        result = self._map_on_show()
        if result is None or self._use_map is None:
            return False
        self._use_map("map-file", result.path)
        self._keep(
            result.path,
            self._kept.get(result.path, "a map that you gave to the extraction page"),
        )
        self._say(f"The extraction page uses {result.path.name}.")
        return True

    def close(self) -> None:
        """Close the page for good; a running fit still ends, and its outcome is not shown."""
        from tether.gui import theme

        if self._gate_dialog is not None:
            self._gate_dialog.dismiss()
            self._gate_dialog = None
        self._frames_timer.stop()
        self._tasks.abandon()
        self._tasks.shutdown()
        theme.unsubscribe(self.apply_theme)
        self._dialog.close()
        self._dialog.deleteLater()
