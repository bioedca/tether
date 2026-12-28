# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The message log of the window (#627): the Messages panel, sticky warnings and the log file.

Every message the window gives goes through one [`MessageCenter`][]. It

* keeps the session's messages, each with its time and its [`Level`][], and shows them in the
  **Messages** panel ([`MessagesPanel`][]), where **Copy** puts them on the clipboard as text;
* shows the newest message in the status bar: a later message replaces an earlier warning or
  error there (#1925). Only a message posted *behind the line* does not: the bar then keeps its
  line and the button of it, as the result of an action stays when the ranker's fit ends after
  it (#2514). A warning or an error stays *held* until the user presses **Dismiss**: while
  another line is in the bar, **Show warning** beside **Dismiss** opens it in the panel, and a
  held message that offers an action (**Add categories…**) keeps its button. A plain result
  line can offer one too (**Open folder**, #1979): its button lasts as long as the bar shows
  the line;
* elides a message longer than the status bar with ``…`` and opens it whole in the panel
  on a click; the panel wraps long text and shows each affected file of a message as an
  entry of its own;
* writes the same lines to a rotating log file, ``tether.log`` in [`log_folder_path`][].
  The log holds the text and the details of each message, and of each refusal that a page or a
  dialog shows, and nothing else: no trace data and no file contents. A path is in it only
  where a message or its details name that path.

A refusal has one shape and one helper (#1924): a [`RefusalMessage`][] says what happened, why,
and what to do next, in the user's words, and [`show_refusal`][] shows it in the place the page
defines ([`Place`][]) and writes it whole to the log, with its technical details. A page with no
data shows an [`EmptyState`][]: a line of text and at most one action. The rule for the words is
in the contributor guide (``docs/maintainers/writing-style.md``, rule 11).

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
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass
from enum import StrEnum
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

__all__ = [
    "LOG_DIR_ENV",
    "LOG_FILE_NAME",
    "EmptyState",
    "Level",
    "Message",
    "MessageCenter",
    "MessagesPanel",
    "Place",
    "RefusalMessage",
    "classify",
    "log_folder_path",
    "post",
    "show_refusal",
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


# --- refusals and empty states (#1924) ----------------------------------------------------


def _sentence(part: str) -> str:
    """``part`` as a sentence of its own: a capital first, and a mark at the end."""
    part = part.strip()
    return part[:1].upper() + part[1:] + ("" if part.endswith((".", "!", "?")) else ".")


@dataclass(frozen=True)
class RefusalMessage:
    """A refusal in three parts, in the user's words (rule 11 of the writing guide).

    Attributes
    ----------
    what : str
        What happened, as a sentence: ``"Tether cannot find the sidecar."``
    why : str
        The cause, in words the user knows.
    todo : str
        What to do next, as an instruction: ``"press Compute now to compute them"``.
    details : tuple of str
        The technical cause (an exception, a function name, an identifier). It goes to the
        log, to the Messages panel and to the details of a dialog, never into the message.

    Raises
    ------
    ValueError
        One of the three parts is empty.

    Examples
    --------
    >>> from tether.gui.messages import RefusalMessage
    >>> refusal = RefusalMessage(
    ...     "No model loaded", "the project has no feature values", "press Compute now"
    ... )
    >>> refusal.line
    'No model loaded. The project has no feature values. Press Compute now.'
    >>> print(refusal.text)
    No model loaded.
    Why: the project has no feature values.
    What to do: press Compute now.
    """

    what: str
    why: str
    todo: str
    details: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        """Refuse a message that leaves one of its three parts out."""
        if not all(part.strip() for part in (self.what, self.why, self.todo)):
            raise ValueError("a refusal says what happened, why, and what to do next")

    @property
    def text(self) -> str:
        """The three parts, each on a line of its own, for a page or a dialog."""
        return f"{_sentence(self.what)}\n{self.reason}"

    @property
    def reason(self) -> str:
        """The lines after the first: why, and what to do."""
        why, todo = (part.strip() for part in (self.why, self.todo))
        ends = ["" if part.endswith((".", "!", "?")) else "." for part in (why, todo)]
        return f"Why: {why}{ends[0]}\nWhat to do: {todo}{ends[1]}"

    @property
    def line(self) -> str:
        """The three parts on one line, for the status bar."""
        return " ".join(_sentence(part) for part in (self.what, self.why, self.todo))


class Place(StrEnum):
    """Where a page shows a refusal ([`show_refusal`][]).

    ``INLINE`` is a label of the page or of the dialog, beside the control that refused.
    ``BANNER`` is the message line of the window, where a warning is held until the user
    presses **Dismiss**. ``DIALOG`` is a message box, for an action that the user started and
    that has no place of its own on the page.
    """

    INLINE = "inline"
    BANNER = "banner"
    DIALOG = "dialog"


def _center_of(widget: Any) -> MessageCenter | None:
    """Return the center of the window that ``widget`` is in, through a dialog's parent."""
    while widget is not None:
        center = _CENTERS.get(widget)
        if center is not None:
            return center
        widget = widget.parentWidget()
    return None


def show_refusal(
    refusal: RefusalMessage,
    place: Place,
    target: Any,
    *,
    level: Level = Level.WARNING,
    source: str = "",
) -> Any:
    """Show ``refusal`` in ``place`` and write it whole, with its details, to the log.

    Parameters
    ----------
    refusal : RefusalMessage
        The three parts and the technical details.
    place : Place
        Where the page shows it.
    target : QWidget
        The ``QLabel`` for ``INLINE``, the window for ``BANNER``, the parent for ``DIALOG``.
        The log is that of the window the target is in.
    level : Level, optional
        How serious it is. ``INFO`` keeps a banner from being held until **Dismiss**.
    source : str, optional
        The action or the dock that refused, put before a banner's line: ``"Ranker"``.

    Returns
    -------
    QMessageBox or None
        The open box for ``DIALOG`` (it does not block), else ``None``.
    """
    if place is Place.BANNER:
        line = f"{source}: {refusal.line}" if source else refusal.line
        post(target, line, level, details=refusal.details)
        return None
    from pyqtgraph.Qt import QtCore, QtWidgets

    box = None
    if place is Place.INLINE:
        if target.text() == refusal.text:
            return None  # a page that checks its choice again shows, and logs, a refusal once
        target.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        target.setWordWrap(True)
        target.setText(refusal.text)
    else:
        box = QtWidgets.QMessageBox(target)
        box.setAttribute(QtCore.Qt.WidgetAttribute.WA_DeleteOnClose)
        icons = QtWidgets.QMessageBox.Icon
        box.setIcon(
            {Level.INFO: icons.Information, Level.WARNING: icons.Warning}.get(level, icons.Critical)
        )
        box.setWindowTitle("Tether")
        box.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        box.setText(_sentence(refusal.what))
        box.setInformativeText(refusal.reason)
        if refusal.details:
            box.setDetailedText("\n".join(refusal.details))
        box.open()
    center = _center_of(target)
    if center is not None:
        center.log(refusal.line, level, details=refusal.details)
    return box


class EmptyState:
    """What a page shows when it has no data: a line of text and at most one action (#1924).

    [`widget`][] is hidden until [`show`][tether.gui.messages.EmptyState.show] gives a text.

    Parameters
    ----------
    name : str
        The accessible name of the text, such as ``"Ranker feature values"``.
    action : tuple of (str, callable or None), optional
        The label and the callback of the action that fills the page, such as
        ``("Compute now", compute)``. With ``None`` as the callback, the page connects
        [`button`][] itself.
    action_name, action_tip : str, optional
        The accessible name and the tooltip of the button. The default name is its label.
    takes_focus : bool, optional
        ``False`` keeps the button out of the focus chain, on a page whose keys act on a trace.
    """

    def __init__(
        self,
        name: str,
        action: tuple[str, Callable[[], object] | None] | None = None,
        *,
        action_name: str = "",
        action_tip: str = "",
        takes_focus: bool = True,
    ) -> None:
        from pyqtgraph.Qt import QtCore, QtWidgets

        self._widget = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(self._widget)
        layout.setContentsMargins(0, 0, 0, 0)
        self._label = QtWidgets.QLabel("")
        self._label.setAccessibleName(name)
        self._label.setWordWrap(True)
        self._label.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        layout.addWidget(self._label)
        self._button: Any | None = None
        if action is not None:
            text, run = action
            self._button = QtWidgets.QPushButton(text)
            self._button.setAccessibleName(action_name or text.rstrip("…"))
            self._button.setToolTip(action_tip)
            if not takes_focus:
                self._button.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
            if run is not None:
                self._button.clicked.connect(lambda: run())
            layout.addWidget(self._button, alignment=QtCore.Qt.AlignmentFlag.AlignLeft)
        self._widget.setVisible(False)

    @property
    def widget(self) -> Any:
        """The ``QWidget`` the page puts where its data goes."""
        return self._widget

    @property
    def button(self) -> Any | None:
        """The button of the action, or ``None`` for an empty state with none."""
        return self._button

    @property
    def text(self) -> str | None:
        """The text shown, or ``None`` while the empty state is hidden."""
        return None if self._widget.isHidden() else self._label.text()

    def show(self, text: str, *, offer: bool = True) -> None:
        """Show ``text``, with the action unless ``offer`` is ``False``."""
        self._label.setText(text)
        if self._button is not None:
            self._button.setVisible(offer)
        self._widget.setVisible(True)

    def hide(self) -> None:
        """Hide the text and the action: the page has data."""
        self._widget.setVisible(False)
        self._label.setText("")
        if self._button is not None:
            self._button.setVisible(False)


#: The room Qt keeps between the status-bar message and the bar's edge or its first
#: permanent widget (QStatusBarPrivate::messageRect in Qt 6).
_MESSAGE_LEFT = 6
_MESSAGE_RIGHT = 12
_MESSAGE_GAP = 2


class MessageCenter:
    """The messages of one window: history, status bar, held warnings and the log file.

    Build it on the main thread, after the ``QApplication``. It adds three buttons to the
    status bar: the action the shown line or a held message offers (**Open folder**,
    **Add categories…**), **Show warning**, shown while another line covers a held warning or
    error, and **Dismiss**, shown while one is held. A button that hides while it has the
    focus gives it back to the control that had it before, or to the main one when Tab moved
    the focus to the button (#2504).

    Parameters
    ----------
    window : QMainWindow
        The window whose status bar shows the messages.
    main_controls : callable, optional
        Returns the controls to try, the main one first, when a button that has the focus hides
        and the control that had it before is gone or hidden. The default is ``None``: Qt then
        chooses the next control.
    log_folder : pathlib.Path or None, optional
        The folder of the log file. The default is [`log_folder_path`][]; ``None`` there
        writes no log.
    """

    _DEFAULT = object()

    def __init__(
        self,
        window: Any,
        *,
        main_controls: Callable[[], Iterable[Any]] | None = None,
        log_folder: Any = _DEFAULT,
    ) -> None:
        from pyqtgraph.Qt import QtWidgets

        self._window = window
        self._status_bar = window.statusBar()
        self._history: list[Message] = []
        # The line of the status bar, and whether a new message leaves it there (#2514).
        self._line: Message | None = None
        self._line_stays = False
        # The warnings and errors given since the last Dismiss, oldest first (#1925).
        self._held: list[Message] = []
        self._action: tuple[Message, str, Callable[[], object]] | None = None
        # The action of the shown line, when that line is a plain result (#1979).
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
        self._buttons = (self._action_button, self._show, self._dismiss)
        for button in self._buttons:
            self._status_bar.addPermanentWidget(button)
        # The control where the person last was, held weakly; whether another window gave the
        # focus to the one that has it now; and whether Tab took it to a button (#2504).
        self._origin: Callable[[], Any] = lambda: None
        self._given = False
        self._tabbed = False
        self._main_controls = main_controls or (lambda: ())
        _follow_focus(self)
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
        """The message the status bar shows, else ``None``.

        It is the latest one posted outside
        [`behind_the_line`][tether.gui.messages.MessageCenter.behind_the_line].
        """
        return self._line

    @property
    def sticky(self) -> Message | None:
        """The latest warning or error held until it is dismissed, else ``None``.

        Another line can be in the status bar instead (#1925); it stays in the panel, and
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
        """The status-bar **Show warning** button, shown while another line covers one."""
        return self._show

    @property
    def action_button(self) -> Any:
        """The button of the action the shown line offers, else of a held message's."""
        return self._action_button

    @property
    def shown_text(self) -> str:
        """The line the status bar shows now, elided to fit the bar."""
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
        behind = self._line_stays and self._line is not None
        if not behind:
            self._line, self._offer = message, None
        if message.level is not Level.INFO:
            self._held.append(message)
            del self._held[:-_HISTORY_LIMIT]
            if action is not None:
                self._action = (message, *action)
        elif action is not None and not behind:
            self._offer = (message, *action)
        self._sync()
        self._write(message)
        for listener in list(self._listeners):
            listener(message)
        return message

    @contextlib.contextmanager
    def behind_the_line(self, keep: bool = True) -> Iterator[None]:
        """Let the status bar keep its line, and the button of it, while messages are posted.

        The panel and the log file get each message posted inside the ``with`` block as
        always, and a warning or an error is held until **Dismiss** (#2514). An action that an
        info message offers is not shown, as its line is not. With ``keep`` False, the block
        changes nothing.
        """
        before, self._line_stays = self._line_stays, keep
        try:
            yield
        finally:
            self._line_stays = before

    def show_newest(self) -> None:
        """Show the newest message in the status bar, also one posted behind its line."""
        if self._history and self._history[-1] is not self._line:
            self._line, self._offer = self._history[-1], None
            self._sync()

    def acknowledge(self) -> None:
        """Release every held warning and error, and the action one of them offers."""
        if not self._held:
            return
        self._held.clear()
        self._action = None
        self._sync()

    def log(self, text: str, level: Level, *, details: Sequence[str] = ()) -> None:
        """Write a line to the log file alone, for text that a page shows itself (#1924)."""
        self._write(Message(dt.datetime.now().astimezone(), level, text, tuple(details)))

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
        """Show the line and the buttons that the held messages call for."""
        held = bool(self._held)
        latest = self.latest
        covered = held and latest is not self._held[-1]
        offered = self._offer or self._action
        for button, stays in zip(self._buttons, (offered is not None, covered, held), strict=True):
            if not stays and self._window.focusWidget() is button:
                self._give_focus_back(button)
        if covered:
            self._show.setText(_show_text(self._held))
        self._show.setVisible(covered)
        self._dismiss.setVisible(held)
        if offered is not None:
            message, label, _run = offered
            self._action_button.setText(label)
            self._action_button.setAccessibleName(label.rstrip("…").rstrip("."))
            self._action_button.setToolTip(f"{label.rstrip('…')}: {message.text}")
        self._action_button.setVisible(offered is not None)
        self._show_latest()

    def _note_focus(self, old: Any, new: Any, tabbed: bool) -> bool:
        """Keep the control where the person was before one of the buttons took the focus.

        A click on a button from a floating dock first makes this window active, and Qt gives
        the focus to the control that had it last there. The person was not at that control
        until they use it. Return whether that is to be watched for.
        """
        from pyqtgraph.Qt import QtCore, isQObjectAlive

        tool = QtCore.Qt.WindowType.Tool  # the window of a floating dock
        if old is not None and old in self._buttons:
            return False
        # A dialog that closes gives the focus back, and is not a place to return to.
        window = None if old is None or self._given else old.window()
        if window is not None and (window is self._window or window.windowType() == tool):
            self._origin = weakref.ref(old)
        self._given = False
        if new is None:
            return False
        if new in self._buttons:
            self._tabbed = tabbed
            return False
        origin = self._origin()
        if origin is not None and isQObjectAlive(origin):
            moved = old is None or old.window() is not new.window()
            self._given = moved and origin.window().windowType() == tool
        return self._given

    def _give_focus_back(self, button: Any) -> None:
        """Move the focus off ``button``, which is about to hide (#2504).

        Left to itself, Qt gives it to the next control in the Tab order. That is the section
        bar, where Space opens a section. After Tab, the control before is only the neighbour
        of the button in that order, and not where the person was, so the main control is first.
        """
        from pyqtgraph.Qt import QtWidgets

        def usable() -> Iterator[Any]:
            groups = [[self._origin()], self._main_controls()]
            for group in reversed(groups) if self._tabbed else groups:
                yield from filter(self._takes_focus, group)

        # In a floating dock or a dialog now: the button is only where this window was left.
        current = QtWidgets.QApplication.focusWidget()
        elsewhere = current is not None and current.window() is not self._window
        control = current if elsewhere else next(usable(), None)
        if control is None:
            return
        control.setFocus()
        if control.window() is self._window:
            return
        # A desktop can refuse to activate the other window (Sway does by default). A control
        # of this window has the keys until then.
        here = next((c for c in usable() if c.window() is self._window), None)
        if here is not None:
            here.setFocus()
        if elsewhere:
            control.setFocus()
        if current is not None:
            control.window().activateWindow()

    def _takes_focus(self, control: Any | None) -> bool:
        """Whether ``control`` still exists, is in sight and is enabled."""
        from pyqtgraph.Qt import isQObjectAlive

        if control is None or not isQObjectAlive(control):
            return False
        if not (control.isVisible() and control.isEnabled()):
            return False
        # Qt moves a dock whose tab is not in front out of the window, and calls it visible.
        part = control
        while part.parentWidget() is not None and not part.parentWidget().isWindow():
            part = part.parentWidget()
        place = part.geometry()
        return part.isWindow() or (place.right() >= 0 and place.bottom() >= 0)

    def _show_latest(self) -> None:
        """Show the line, elided with ``…`` when the bar is too narrow for it."""
        latest = self.latest
        text = "" if latest is None else " ".join(latest.text.splitlines())
        shown = self._elided(text)
        self._status_bar.setToolTip(text if shown != text else "")
        self._shown = shown
        if self._status_bar.currentMessage() != shown:
            self._status_bar.showMessage(shown)

    def _refit(self) -> None:
        """Elide the line again for a new width, unless another line replaced it."""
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

    The panel opens at its newest message, or at the one it was opened on (#2277).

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
        self._opened_on: Message | None = None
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
        self._filter = _opening_filter(self)
        self._table.installEventFilter(self._filter)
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
        self._scroll_to(item)
        self._opened_on = message
        self._table.setFocus()

    def _scroll_to(self, item: Any) -> None:
        """Bring the row ``item`` into view, with its details where they fit."""
        last = item.child(item.childCount() - 1) if item.childCount() else item
        self._table.scrollToItem(last)
        self._table.scrollToItem(item)

    def _settle(self) -> None:
        """Scroll the panel that just opened to its message: the one asked for, or the newest."""
        item = None if self._opened_on is None else self.item_of(self._opened_on)
        if item is None and self._items:
            item = self._items[-1]
        if item is not None:
            self._scroll_to(item)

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


def _opening_filter(panel: MessagesPanel) -> Any:
    """Build the filter of the panel's table: scroll to a message once the panel has opened.

    The rows of a hidden table have no lasting places, so a scroll made then is lost (#2277).
    """
    from pyqtgraph.Qt import QtCore

    held = weakref.ref(panel)  # weak, as in _status_bar_filter (#2095)
    # The rows take their places while the panel is shown, so the scroll waits for that.
    opening, closing = QtCore.QTimer(panel.table), QtCore.QTimer(panel.table)
    opening.setSingleShot(True)
    closing.setSingleShot(True)
    opening.timeout.connect(panel._settle)

    class _Filter(QtCore.QObject):
        def eventFilter(self, _watched: Any, event: Any) -> bool:  # noqa: N802 - Qt override
            kind = event.type()
            if event.spontaneous():  # the whole window was minimized or restored
                return False
            if kind == QtCore.QEvent.Type.Hide:
                closing.start()
            elif kind == QtCore.QEvent.Type.Show:
                # A dock that floats, or docks again, hides and shows at once: the panel was
                # not closed, and it stays where the person scrolled it.
                if closing.isActive():
                    closing.stop()
                else:
                    shown = held()
                    if shown is not None:
                        shown._opened_on = None  # reveal names its message after this
                    opening.start()
            return False

    return _Filter(panel.table)


def _follow_focus(center: MessageCenter) -> None:
    """Tell ``center`` of each move of the focus, for as long as its status bar exists."""
    from pyqtgraph.Qt import QtCore, QtWidgets, isQObjectAlive

    held = weakref.ref(center)  # weak, as in the status-bar filter
    tab = (QtCore.Qt.FocusReason.TabFocusReason, QtCore.Qt.FocusReason.BacktabFocusReason)
    kinds = QtCore.QEvent.Type
    # The curation keys take a press before a control sees it, but not the event ahead of it.
    use = (kinds.ShortcutOverride, kinds.KeyPress, kinds.MouseButtonPress)

    class _Follower(QtCore.QObject):
        tabbed = False
        watched: Any = None

        def eventFilter(self, watched: Any, event: Any) -> bool:  # noqa: N802 - Qt override
            shown, kind = held(), event.type()
            if shown is None:
                return False
            if watched in shown._buttons:
                # Only this event has the reason. A button gets it before the signal comes.
                if kind == kinds.FocusIn:
                    self.tabbed = event.reason() in tab
            elif kind in use:
                shown._given = False
                self.watch(None)
            return False

        def watch(self, control: Any | None) -> None:
            """See the keys and clicks of ``control``, and of no other one."""
            last = None if self.watched is None else self.watched()
            self.watched = None if control is None else weakref.ref(control)
            for part, act in ((last, "removeEventFilter"), (control, "installEventFilter")):
                if part is None or not isQObjectAlive(part):
                    continue
                getattr(part, act)(self)
                if isinstance(part, QtWidgets.QAbstractScrollArea):
                    getattr(part.viewport(), act)(self)  # it gets the clicks

        @QtCore.Slot(QtWidgets.QWidget, QtWidgets.QWidget)
        def follow(self, old: Any, new: Any) -> None:
            shown = held()
            if shown is not None:
                self.watch(new if shown._note_focus(old, new, self.tabbed) else None)

    follower = _Follower(center._status_bar)
    for button in center._buttons:
        button.installEventFilter(follower)
    QtWidgets.QApplication.instance().focusChanged.connect(follower.follow)


def _status_bar_filter(center: MessageCenter) -> Any:
    """Build the status-bar filter: elide again on a resize, reveal on a click."""
    from pyqtgraph.Qt import QtCore

    # Weak: a class that reaches its own object is never freed (#2095). A timer of the bar, and
    # not ``QTimer.singleShot``: a single shot whose bar is deleted first keeps its slot for good.
    held = weakref.ref(center)
    refit = QtCore.QTimer(center._status_bar)
    refit.setSingleShot(True)
    refit.timeout.connect(center._refit)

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
                refit.start()
            elif (
                kind == QtCore.QEvent.Type.MouseButtonRelease
                and event.button() == QtCore.Qt.MouseButton.LeftButton
                and watched.childAt(event.position().toPoint()) is None
                and watched.currentMessage()
            ):
                shown = held()
                if shown is not None:
                    shown.reveal()
            return False

    return _Filter(center._status_bar)
