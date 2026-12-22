# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The message log of the window (#627): the Messages panel, sticky warnings and the log file.

Every message the window gives goes through one [`MessageCenter`][]. It

* keeps the session's messages, each with its time and its [`Level`][], and shows them in the
  **Messages** panel ([`MessagesPanel`][]), where **Copy** puts them on the clipboard as text;
* shows the newest message in the status bar, always: a later message replaces an earlier
  warning or error there (#1925). A warning or an error stays *held* until the user presses
  **Dismiss**: while a later line covers it, **Show warning** beside **Dismiss** opens it in
  the panel, and a held message that offers an action (**Add categories…**) keeps its button.
  A plain result line can offer one too (**Open folder**, #1979): its button lasts as long as
  the line is the latest;
* elides a message longer than the status bar with ``…`` and opens it whole in the panel
  on a click; the panel wraps long text and shows each affected file of a message as an
  entry of its own;
* writes the same lines to a rotating log file, ``tether.log`` in [`log_folder_path`][].
  The log holds the text of each message as the status bar shows it and nothing else: no
  trace data and no file contents. A path is in it only where a message shows that path.

A caller that names no level gets the one [`classify`][] reads from the text, so the window's
existing messages need no change: the message conventions of the shell (``"<action> failed:
<reason>"``, ``"<action> unavailable: <reason>"``) carry the level already.

Qt is imported only when a [`MessageCenter`][] or a [`MessagesPanel`][] is built, so importing
this module costs no Qt, matching the rest of [`tether.gui`][].
"""

from __future__ import annotations

import contextlib
import datetime as dt
import logging
import os
import re
import weakref
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

__all__ = [
    "LOG_DIR_ENV",
    "LOG_FILE_NAME",
    "Level",
    "Message",
    "MessageCenter",
    "MessagesPanel",
    "classify",
    "log_folder_path",
    "post",
]

#: An environment variable that moves the log folder (the tests point it at a temporary one).
LOG_DIR_ENV = "TETHER_LOG_DIR"
#: The name of the log file in the log folder; its rotated copies add ``.1`` to ``.3``.
LOG_FILE_NAME = "tether.log"
_LOG_MAX_BYTES = 1_000_000
_LOG_BACKUPS = 3
# The panel keeps the most recent messages of the session; the log file keeps them all.
_HISTORY_LIMIT = 2000

# Words of the part before the first ": " that give a level (see classify).
_ERROR_MARKS = re.compile(r"\b(failed|could not)\b")
_WARNING_MARKS = re.compile(r"\b(unavailable|refused|not|became read-only|lost)\b")


class Level(StrEnum):
    """How serious a message is."""

    INFO = "info"
    WARNING = "warning"
    ERROR = "error"

    @property
    def label(self) -> str:
        """The name the panel shows: ``Information``, ``Warning`` or ``Error``."""
        return {"info": "Information", "warning": "Warning", "error": "Error"}[self.value]


@dataclass(frozen=True)
class Message:
    """One message of the session.

    Attributes
    ----------
    time : datetime.datetime
        When it was given, in local time with its UTC offset.
    level : Level
        How serious it is.
    text : str
        The text, as the status bar shows it.
    details : tuple of str
        One entry per affected file (or other item) the message is about, such as each
        movie an **Add movies** refused, each with its reason (#1925). The panel shows them
        under the message. Empty for most messages.
    """

    time: dt.datetime
    level: Level
    text: str
    details: tuple[str, ...] = ()

    def as_text(self) -> str:
        """Return the lines for the clipboard and the log: time, level, text, then each detail.

        A line break in the text (an exception's message may hold one) becomes a space, so
        every line of the log and of a copy starts with its time and level. Each detail is a
        line of its own after the text, with the same time and level and a ``  - `` mark.
        """
        stamp = self.time.isoformat(timespec="seconds")
        head = f"{stamp} {self.level.value.upper()}"
        lines = [f"{head} {' '.join(self.text.splitlines())}"]
        lines += [f"{head}   - {' '.join(d.splitlines())}" for d in self.details]
        return "\n".join(lines)


def classify(text: str) -> Level:
    """Return the level of a message that names none, read from the text before its reason.

    That part, up to the first ``": "``, names the action and what happened to it; the reason
    after it may quote any text (an exception, a file name), so it is not read. A message with
    no reason is information unless it opens with ``could not``: the rest of such a line names
    things (a file, a molecule) whose names may hold any word, as in
    ``"Opened failed.tether"``. In the part that is read, ``failed``
    and ``could not`` give [`Level.ERROR`][]; ``unavailable``, ``refused``, ``not`` (as in
    ``"Channel map not made"``), ``became read-only`` and ``lost`` give [`Level.WARNING`][],
    each as a whole word; anything else is
    [`Level.INFO`][]. A cancel the user asked for is information.

    Examples
    --------
    >>> from tether.gui.messages import classify
    >>> [classify(t).value for t in ("Open project failed: no such file", "Closed a.tether")]
    ['error', 'info']
    >>> classify("Idealize unavailable: wait for it to finish (it failed before)").value
    'warning'
    """
    folded = text.casefold()
    if ": " not in folded:
        return Level.ERROR if folded.startswith("could not") else Level.INFO
    head = folded.split(": ", 1)[0]
    if _ERROR_MARKS.search(head):
        return Level.ERROR
    if _WARNING_MARKS.search(head):
        return Level.WARNING
    return Level.INFO


def log_folder_path() -> Path | None:
    """Return the folder of the log file: the per-user application data folder plus ``logs``.

    ``$TETHER_LOG_DIR`` replaces it when set. ``None`` when Qt names no such folder. The
    folder may not exist yet; the first message creates it.
    """
    override = os.environ.get(LOG_DIR_ENV)
    if override:
        return Path(override)
    from pyqtgraph.Qt import QtCore

    location = QtCore.QStandardPaths.writableLocation(
        QtCore.QStandardPaths.StandardLocation.AppLocalDataLocation
    )
    return Path(location) / "logs" if location else None


class _LogFile(RotatingFileHandler):
    """The rotating log file; a write that fails turns it off instead of printing to stderr."""

    failed = False

    def handleError(self, record: logging.LogRecord) -> None:  # noqa: N802 - logging override
        self.failed = True


# Each window's center, so code that holds only the window (the update notice) can post.
_CENTERS: weakref.WeakKeyDictionary[Any, MessageCenter] = weakref.WeakKeyDictionary()


def post(
    window: Any, text: str, level: Level | None = None, *, details: Sequence[str] = ()
) -> None:
    """Give ``text`` through the [`MessageCenter`][] of ``window``, else its status bar.

    ``details`` are the affected files of the message ([`Message`][]); a window with no
    center shows ``text`` alone.
    """
    center = _CENTERS.get(window)
    if center is None:
        window.statusBar().showMessage(text)
    else:
        center.post(text, level, details=details)


#: The room Qt keeps between the status-bar message and the bar's edge or its first
#: permanent widget (QStatusBarPrivate::messageRect in Qt 6).
_MESSAGE_LEFT = 6
_MESSAGE_RIGHT = 12
_MESSAGE_GAP = 2


class MessageCenter:
    """The messages of one window: history, status bar, held warnings and the log file.

    Build it on the main thread, after the ``QApplication``. It adds three buttons to the
    status bar: the action the latest line or a held message offers (**Open folder**,
    **Add categories…**), **Show warning**, shown while a later line covers a held warning or
    error, and **Dismiss**, shown while one is held.

    Parameters
    ----------
    window : QMainWindow
        The window whose status bar shows the messages.
    log_folder : pathlib.Path or None, optional
        The folder of the log file. The default is [`log_folder_path`][]; ``None`` there
        writes no log.
    """

    _DEFAULT = object()

    def __init__(self, window: Any, *, log_folder: Any = _DEFAULT) -> None:
        from pyqtgraph.Qt import QtWidgets

        self._window = window
        self._status_bar = window.statusBar()
        self._history: list[Message] = []
        # The warnings and errors given since the last Dismiss, oldest first (#1925).
        self._held: list[Message] = []
        self._action: tuple[Message, str, Callable[[], object]] | None = None
        # The action of the latest line, when that line is a plain result (#1979).
        self._offer: tuple[Message, str, Callable[[], object]] | None = None
        self._listeners: list[Any] = []
        self._viewer: Callable[[Message], None] | None = None
        self._shown = ""
        folder = log_folder_path() if log_folder is MessageCenter._DEFAULT else log_folder
        self._log_folder: Path | None = folder
        self._log: _LogFile | None = None
        # Push buttons, not tool buttons: a focused push button keeps Space and Enter from
        # the curation keys (#832), so Space on one never accepts a molecule.
        self._action_button = QtWidgets.QPushButton()
        self._action_button.clicked.connect(self._run_action)
        self._action_button.setVisible(False)
        self._show = QtWidgets.QPushButton()
        self._show.setAccessibleName("Show the held warning in the Messages panel")
        self._show.setToolTip("Open the Messages panel at the warning or error a later line covers")
        self._show.clicked.connect(self._show_held)
        self._show.setVisible(False)
        self._dismiss = QtWidgets.QPushButton()
        self._dismiss.setText("Dismiss")
        self._dismiss.setAccessibleName("Dismiss the warning")
        self._dismiss.setToolTip("Dismiss the warning or error in the status bar")
        self._dismiss.clicked.connect(self.acknowledge)
        self._dismiss.setVisible(False)
        for button in (self._action_button, self._show, self._dismiss):
            self._status_bar.addPermanentWidget(button)
        # A menu's status tip clears the status bar when the pointer leaves an item; while a
        # warning is held the line comes back then, so opening a menu does not hide it.
        self._status_bar.messageChanged.connect(self._on_message_changed)
        # A resize elides the line again; a click on it opens it whole in the panel.
        self._filter = _status_bar_filter(self)
        self._status_bar.installEventFilter(self._filter)
        _CENTERS[window] = self

    # --- reading -------------------------------------------------------------

    @property
    def history(self) -> list[Message]:
        """The session's messages, oldest first (at most the latest 2000)."""
        return list(self._history)

    @property
    def latest(self) -> Message | None:
        """The latest message, else ``None``. The status bar shows it."""
        return self._history[-1] if self._history else None

    @property
    def sticky(self) -> Message | None:
        """The latest warning or error held until it is dismissed, else ``None``.

        A later message replaces it in the status bar (#1925); it stays in the panel, and
        **Show warning** opens it there.
        """
        return self._held[-1] if self._held else None

    @property
    def held(self) -> list[Message]:
        """Every warning and error given since the last **Dismiss**, oldest first."""
        return list(self._held)

    @property
    def dismiss_button(self) -> Any:
        """The status-bar **Dismiss** button."""
        return self._dismiss

    @property
    def show_button(self) -> Any:
        """The status-bar **Show warning** button, shown while a later line covers one."""
        return self._show

    @property
    def action_button(self) -> Any:
        """The button of the action the latest line offers, else of a held message's."""
        return self._action_button

    @property
    def shown_text(self) -> str:
        """The line the status bar shows now: the latest message, elided to fit the bar."""
        return self._status_bar.currentMessage()

    @property
    def log_file(self) -> Path | None:
        """The log file, or ``None`` when no log is written."""
        return None if self._log_folder is None else self._log_folder / LOG_FILE_NAME

    def subscribe(self, listener: Any) -> None:
        """Call ``listener(message)`` for each new message (the panel does)."""
        self._listeners.append(listener)

    def set_viewer(self, viewer: Callable[[Message], None]) -> None:
        """Open a message whole with ``viewer(message)`` (the panel's ``reveal`` does)."""
        self._viewer = viewer

    def reveal(self, message: Message | None = None) -> bool:
        """Open ``message`` (default the latest) in the Messages panel; False with no panel."""
        message = message or self.latest
        if message is None or self._viewer is None:
            return False
        self._viewer(message)
        return True

    # --- writing -------------------------------------------------------------

    def post(
        self,
        text: str,
        level: Level | None = None,
        *,
        details: Sequence[str] = (),
        action: tuple[str, Callable[[], object]] | None = None,
    ) -> Message:
        """Keep, show and log one message.

        Parameters
        ----------
        text : str
            The message, as the status bar shows it.
        level : Level, optional
            Its level. The default is ``None``, the level [`classify`][] reads from ``text``.
        details : sequence of str, optional
            One entry per affected file, shown under the message in the panel (#1925).
        action : tuple of (str, callable), optional
            The label and the callback of an action that answers the message, such as
            ``("Add categories…", open_editor)``. The button of a warning or an error stays
            in the status bar while the message is held, and pressing it dismisses the
            message. The button of an info line goes when it is pressed or when a later
            message replaces the line (#1979); the action of a held message shows again then.

        Returns
        -------
        Message
            The message as kept.
        """
        message = Message(
            dt.datetime.now().astimezone(), level or classify(text), text, tuple(details)
        )
        self._history.append(message)
        del self._history[:-_HISTORY_LIMIT]
        self._offer = None
        if message.level is not Level.INFO:
            self._held.append(message)
            del self._held[:-_HISTORY_LIMIT]
            if action is not None:
                self._action = (message, *action)
        elif action is not None:
            self._offer = (message, *action)
        self._sync()
        self._write(message)
        for listener in list(self._listeners):
            listener(message)
        return message

    def acknowledge(self) -> None:
        """Release every held warning and error, and the action one of them offers."""
        if not self._held:
            return
        self._held.clear()
        self._action = None
        self._sync()

    def close(self) -> None:
        """Close the log file when the window closes.

        Messages posted to this center later are still shown and kept; code that holds only
        the window ([`post`][tether.gui.messages.post]) reaches its status bar directly.
        """
        _CENTERS.pop(self._window, None)
        self._close_log()

    def _close_log(self) -> None:
        log, self._log, self._log_folder = self._log, None, None
        if log is not None:
            # Closing a log that failed (a full disk) can fail again on the flush; the log is
            # off either way, and the message still reaches the panel (Codex review on PR #1274).
            with contextlib.suppress(OSError, ValueError):
                log.close()

    def _sync(self) -> None:
        """Show the latest line and the buttons that the held messages call for."""
        held = bool(self._held)
        latest = self.latest
        covered = held and latest is not self._held[-1]
        if covered:
            self._show.setText(_show_text(self._held))
        self._show.setVisible(covered)
        self._dismiss.setVisible(held)
        offered = self._offer or self._action
        if offered is not None:
            message, label, _run = offered
            self._action_button.setText(label)
            self._action_button.setAccessibleName(label.rstrip("…").rstrip("."))
            self._action_button.setToolTip(f"{label.rstrip('…')}: {message.text}")
        self._action_button.setVisible(offered is not None)
        self._show_latest()

    def _show_latest(self) -> None:
        """Show the latest message, elided with ``…`` when the bar is too narrow for it."""
        latest = self.latest
        text = "" if latest is None else " ".join(latest.text.splitlines())
        shown = self._elided(text)
        self._status_bar.setToolTip(text if shown != text else "")
        self._shown = shown
        if self._status_bar.currentMessage() != shown:
            self._status_bar.showMessage(shown)

    def _refit(self) -> None:
        """Elide the latest line again for a new width, unless another line replaced it."""
        if self._status_bar.currentMessage() == self._shown:
            self._show_latest()

    def _elided(self, text: str) -> str:
        """``text`` elided on the right to the room of the status-bar message.

        A bar not on the screen (a window never shown, as in the headless tests) has no
        width of its own yet, so its text is not elided.
        """
        bar = self._status_bar
        if not text or not bar.isVisible():
            return text
        from pyqtgraph.Qt import QtCore, QtGui

        width = self.message_width()
        return QtGui.QFontMetrics(bar.font()).elidedText(
            text, QtCore.Qt.TextElideMode.ElideRight, max(width, 0)
        )

    def message_width(self) -> int:
        """Return the width, in pixels, that the status bar leaves for its message.

        Qt draws the message from a margin at the left to the first permanent widget shown
        (or the size grip), and clips what does not fit; this is that room.
        """
        from pyqtgraph.Qt import QtCore, QtWidgets

        bar = self._status_bar
        rtl = bar.layoutDirection() == QtCore.Qt.LayoutDirection.RightToLeft
        left, right = _MESSAGE_LEFT, bar.width() - _MESSAGE_RIGHT
        children = bar.findChildren(
            QtWidgets.QWidget, options=QtCore.Qt.FindChildOption.FindDirectChildrenOnly
        )
        for child in children:
            if not child.isVisible() or child.isWindow():
                continue
            box = child.geometry()
            if rtl:
                left = max(left, box.right() + 1 + _MESSAGE_GAP)
            else:
                right = min(right, box.left() - _MESSAGE_GAP)
        return right - left

    def _run_action(self) -> None:
        if self._offer is not None:
            action, self._offer = self._offer, None
        else:
            action, self._action = self._action, None
        if action is not None:
            message, _label, run = action
            if message in self._held:
                self._held.remove(message)
            self._sync()
            run()

    def _show_held(self) -> None:
        if self._held:
            self.reveal(self._held[-1])

    def _on_message_changed(self, text: str) -> None:
        if not text and self._held:
            from pyqtgraph.Qt import QtCore

            QtCore.QTimer.singleShot(0, self._status_bar, self._show_held_line)

    def _show_held_line(self) -> None:
        if self._held and not self._status_bar.currentMessage():
            self._show_latest()

    def _write(self, message: Message) -> None:
        if self._log_folder is None:
            return
        if self._log is None:
            try:
                self._log_folder.mkdir(parents=True, exist_ok=True)
                self._log = _LogFile(
                    self._log_folder / LOG_FILE_NAME,
                    maxBytes=_LOG_MAX_BYTES,
                    backupCount=_LOG_BACKUPS,
                    encoding="utf-8",
                    # A path holding a byte the file system's encoding cannot decode reaches
                    # Python as a lone surrogate; it is written escaped, not as a log failure.
                    errors="backslashreplace",
                )
            except OSError:
                self._log_folder = None
                return
        record = logging.makeLogRecord({"msg": message.as_text(), "levelno": logging.INFO})
        self._log.handle(record)
        if self._log.failed:
            # A log that cannot be written (a full disk, another copy of Tether rotating the
            # same file) is turned off for the session; the panel still keeps the latest messages,
            # and the window stays routed here (Codex review on PR #1274).
            self._close_log()


class MessagesPanel:
    """The **Messages** panel: the session's messages with time and level, and **Copy**.

    The text wraps, so a long message reads whole, and each affected file of a message
    ([`Message.details`][tether.gui.messages.Message]) is an entry of its own under it
    (#1925). **Copy** puts the selected messages on the clipboard, or every message when none
    is selected, as [`Message.as_text`][tether.gui.messages.Message.as_text] lines.

    Parameters
    ----------
    center : MessageCenter
        The messages to show; the panel follows the new ones, and opens one that the status
        bar asks it to ([`MessageCenter.reveal`][tether.gui.messages.MessageCenter.reveal]).
    """

    def __init__(self, center: MessageCenter) -> None:
        from pyqtgraph.Qt import QtCore, QtWidgets

        self._center = center
        self._messages: list[Message] = []
        self._items: list[Any] = []
        self.widget = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(self.widget)
        layout.setContentsMargins(4, 4, 4, 4)
        self._table = QtWidgets.QTreeWidget()
        self._table.setAccessibleName("Messages")
        self._table.setRootIsDecorated(False)
        # Rows of their own height, so a long message wraps onto lines of its own (#1925).
        self._table.setUniformRowHeights(False)
        self._table.setWordWrap(True)
        self._table.setTextElideMode(QtCore.Qt.TextElideMode.ElideNone)
        # QTreeView sizes a row from text one line wide, so the text column's rows are
        # sized here for the width that column has, and again when it changes.
        self._table.setItemDelegateForColumn(_TEXT_COLUMN, _wrapping_delegate(self._table))
        self._table.setHeaderLabels(["Time", "Level", "Message"])
        header = self._table.header()
        header.setStretchLastSection(True)
        for column in (0, 1):
            header.setSectionResizeMode(column, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        header.sectionResized.connect(self._on_section_resized)
        self._table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.ExtendedSelection)
        self._copy = QtWidgets.QPushButton("Copy")
        self._copy.setToolTip("Copy the selected messages, or all of them, as text")
        self._copy.clicked.connect(self.copy)
        buttons = QtWidgets.QHBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(self._copy)
        layout.addWidget(self._table)
        layout.addLayout(buttons)
        for message in center.history:
            self._add(message)
        center.subscribe(self._add)
        center.set_viewer(self.reveal)

    @property
    def table(self) -> Any:
        """The ``QTreeWidget`` of messages, one row each: time, level, text.

        Each detail of a message is a child row under it, its text in the third column.
        """
        return self._table

    @property
    def copy_button(self) -> Any:
        """The **Copy** button."""
        return self._copy

    def item_of(self, message: Message) -> Any | None:
        """Return the row of ``message``, or ``None`` when the panel no longer keeps it."""
        for index in range(len(self._messages) - 1, -1, -1):
            if self._messages[index] is message:
                return self._items[index]
        return None

    def reveal(self, message: Message) -> None:
        """Show the panel's dock, and select and scroll to ``message`` with its details."""
        from pyqtgraph.Qt import QtWidgets

        item = self.item_of(message)
        parent = self.widget.parentWidget()
        while parent is not None and not isinstance(parent, QtWidgets.QDockWidget):
            parent = parent.parentWidget()
        if parent is not None:
            parent.show()
            parent.raise_()
        if item is None:
            return
        self._table.clearSelection()
        item.setExpanded(True)
        self._table.setCurrentItem(item)
        item.setSelected(True)
        last = item.child(item.childCount() - 1) if item.childCount() else item
        self._table.scrollToItem(last)
        self._table.scrollToItem(item)
        self._table.setFocus()

    def _on_section_resized(self, column: int, _old: int, _new: int) -> None:
        if column == _TEXT_COLUMN:
            self._table.scheduleDelayedItemsLayout()

    def copied_text(self) -> str:
        """Return the text **Copy** puts on the clipboard now.

        A selected detail row copies its whole message, once.
        """
        rows: set[int] = set()
        for item in self._table.selectedItems():
            top = item if item.parent() is None else item.parent()
            rows.add(self._table.indexOfTopLevelItem(top))
        chosen = [self._messages[r] for r in sorted(rows) if r >= 0] if rows else self._messages
        return "\n".join(message.as_text() for message in chosen)

    def copy(self) -> str:
        """Put [`copied_text`][tether.gui.messages.MessagesPanel.copied_text] on the clipboard."""
        from pyqtgraph.Qt import QtWidgets

        text = self.copied_text()
        QtWidgets.QApplication.clipboard().setText(text)
        return text

    def _add(self, message: Message) -> None:
        from pyqtgraph.Qt import QtWidgets

        # QTreeWidgetItem text is plain text, so a message that quotes user data (a molecule
        # key, a file name) is never read as markup.
        item = QtWidgets.QTreeWidgetItem(
            [message.time.strftime("%H:%M:%S"), message.level.label, message.text]
        )
        item.setToolTip(2, message.text)
        for detail in message.details:
            child = QtWidgets.QTreeWidgetItem(item, ["", "", detail])
            child.setToolTip(2, detail)
        self._table.addTopLevelItem(item)
        item.setExpanded(True)
        self._messages.append(message)
        self._items.append(item)
        while len(self._messages) > _HISTORY_LIMIT:
            # The oldest row goes, unless a warning or an error is held there: Show warning
            # must still find it (Codex review on PR #2053).
            held = {id(m) for m in self._center.held}
            index = next((i for i, m in enumerate(self._messages) if id(m) not in held), 0)
            self._table.takeTopLevelItem(index)
            self._messages.pop(index)
            self._items.pop(index)
        self._table.scrollToItem(item)


def _show_text(held: Sequence[Message]) -> str:
    """Return the label of **Show warning** for the ``held`` messages."""
    levels = {message.level for message in held}
    noun = "warning" if levels == {Level.WARNING} else "error" if levels == {Level.ERROR} else ""
    if len(held) == 1:
        return f"Show {noun}"
    return f"Show {len(held)} {noun}s" if noun else f"Show {len(held)} warnings and errors"


#: The column of the Messages panel that holds the text of a message or of a detail.
_TEXT_COLUMN = 2


def _wrapping_delegate(view: Any) -> Any:
    """Build a delegate whose rows are as tall as their text wrapped to the column."""
    from pyqtgraph.Qt import QtCore, QtWidgets

    class _Wrapping(QtWidgets.QStyledItemDelegate):
        def sizeHint(self, option: Any, index: Any) -> Any:  # noqa: N802 - Qt override
            size = super().sizeHint(option, index)
            text = index.data(QtCore.Qt.ItemDataRole.DisplayRole) or ""
            style = view.style()
            margin = style.pixelMetric(QtWidgets.QStyle.PixelMetric.PM_FocusFrameHMargin) + 1
            width = max(view.columnWidth(index.column()) - 2 * margin, 1)
            box = option.fontMetrics.boundingRect(
                QtCore.QRect(0, 0, width, 1 << 20), QtCore.Qt.TextFlag.TextWordWrap, text
            )
            size.setHeight(max(size.height(), box.height() + 2 * margin))
            return size

    return _Wrapping(view)


def _status_bar_filter(center: MessageCenter) -> Any:
    """Build the status-bar filter: elide again on a resize, reveal on a click."""
    from pyqtgraph.Qt import QtCore

    class _Filter(QtCore.QObject):
        def eventFilter(self, watched: Any, event: Any) -> bool:  # noqa: N802 - Qt override
            kind = event.type()
            if kind in (
                QtCore.QEvent.Type.Resize,
                QtCore.QEvent.Type.Show,
                QtCore.QEvent.Type.LayoutRequest,
            ):
                # A permanent widget that grows (a busy indicator that starts to show its
                # progress) asks for a layout without resizing the bar; the widgets take
                # their places in that layout pass, so the line is refitted after it.
                QtCore.QTimer.singleShot(0, watched, center._refit)
            elif (
                kind == QtCore.QEvent.Type.MouseButtonRelease
                and event.button() == QtCore.Qt.MouseButton.LeftButton
                and watched.childAt(event.position().toPoint()) is None
                and watched.currentMessage()
            ):
                center.reveal()
            return False

    return _Filter(center._status_bar)
