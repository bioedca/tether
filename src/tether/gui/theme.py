# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The window themes from one set of colour tokens (#675, #1936, PRD §7.3).

This is the only module under [`tether.gui`][] that holds colour values. Every
other GUI module asks it for a colour by **name**, so the themes differ only in the
tokens read here, and ``tests/test_gui_theme.py`` proves that no other module carries
a fixed colour.

Three sources feed it:

* the brand tokens in ``assets/brand/tokens.json`` (#671) — the window, text, border,
  selection and plot tokens of the ``light`` and ``dark`` themes, and their ``accept``/
  ``reject``/``caution``/``info`` state tokens;
* one file per palette theme (#1936), ``assets/themes/<name>.json`` — the same tokens in
  the style of a known editor palette, with the palette's name, source and licence. A file
  holds only declared tokens ([`COLOR_TOKENS`][], [`STATE_TOKENS`][]): a theme changes
  colours and never the style of one widget. ``palette.adjusted`` names each token that was
  moved from the palette's own colour to reach the contrast floors, with that colour;
* the **data colours** below ([`TRACE_PALETTES`][]), which are not brand colours and
  so are not in ``tokens.json``. ``safe`` is the colour-blind-safe set and the default
  (#636); ``classic`` keeps the older green/red/blue convention as a preference.

How the theme reaches the window:

* [`install`][] gives the ``QApplication`` the Fusion style, a ``QPalette`` and one
  short style sheet, loads Red Hat Display for headings, and follows the operating
  system's light/dark scheme (``QStyleHints.colorSchemeChanged``) while the mode is
  ``"system"``.
* [`set_mode`][] is what **View → Theme** and **Edit → Preferences…** call, with one of
  [`MODES`][]. The shell stores the choice in ``preferences.json`` (#1923).
* A palette theme is light or dark ([`Theme.base`][tether.gui.theme.Theme.base]). Its base
  gives the icons, the brand art, the napari theme and the data colours, so the trace
  colours of a palette theme are those of ``light`` or ``dark``.
* [`set_trace_palette`][] is what **View → Trace colors** calls (``safe``/``classic``).
  The shell stores that choice in the settings store and applies it at the next start
  (#636, ADR-0123); this module itself reads and writes no file.
* Plots and the napari viewer are not drawn from the ``QPalette``, so each dock
  [`subscribe`][]\\ s and re-colours itself; [`style_graphics`][] does the
  pyqtgraph part and [`figure_colors`][] the Matplotlib part (ADR-0174).

Qt is imported lazily inside the functions that need it, so importing this module
costs no Qt, matching the rest of [`tether.gui`][].
"""

from __future__ import annotations

import json
import logging
import re
import weakref
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from functools import cache
from importlib import resources
from types import MappingProxyType
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # pragma: no cover - typing only
    from pyqtgraph.Qt import QtCore, QtGui, QtWidgets

__all__ = [
    "BRAND_ART",
    "COLOR_TOKENS",
    "DEFAULT_TRACE_PALETTE",
    "ICON_NAMES",
    "MODES",
    "PALETTE_THEMES",
    "STATE_TOKENS",
    "THEME_BASES",
    "THEME_NAMES",
    "TRACE_PALETTES",
    "TRACE_TOKENS",
    "TRANSPARENT",
    "Theme",
    "brand_pixmap",
    "contrast_ratio",
    "current",
    "figure_colors",
    "focus_button_class",
    "heading_font",
    "icon",
    "icon_renders",
    "install",
    "load_fonts",
    "missing_icons",
    "mode",
    "mode_labels",
    "preview_pixmap",
    "relative_luminance",
    "rgba",
    "set_mode",
    "set_trace_palette",
    "show_checked",
    "show_focus",
    "style_graphics",
    "subscribe",
    "system_theme_name",
    "theme",
    "trace_palette",
    "unsubscribe",
]

_log = logging.getLogger(__name__)

#: The two brand themes, and what every theme is one of: light or dark.
THEME_BASES = ("light", "dark")
#: The palette themes (#1936) and the base of each. ``assets/themes/<name>.json`` holds the
#: tokens of each one.
PALETTE_THEMES: Mapping[str, str] = MappingProxyType(
    {
        "catppuccin-latte": "light",
        "everforest-light": "light",
        "rose-pine-dawn": "light",
        "gruvbox-dark": "dark",
        "kanagawa-wave": "dark",
        "tokyo-night": "dark",
    }
)
THEME_NAMES = (*THEME_BASES, *PALETTE_THEMES)
#: The items of **View → Theme**, in order. ``system`` follows the operating system.
MODES = ("system", *THEME_NAMES)
#: The window and plot tokens every theme sets, and the only ones it may set.
COLOR_TOKENS = (
    "window",
    "surface",
    "text",
    "text-muted",
    "border",
    "selection",
    "selection-text",
    "plot-background",
    "plot-axis",
    "plot-grid",
)
#: The state tokens every theme sets, and the only ones it may set.
STATE_TOKENS = ("accept", "reject", "caution", "info")
TRACE_TOKENS = ("donor", "acceptor", "fret", "total", "idealized")

#: No colour. A named value rather than a literal so other modules hold no colour.
TRANSPARENT = "transparent"

# --- data colours (not brand colours, so not in tokens.json) ----------------------
# Each value reaches 3 : 1 against its theme's plot-background (WCAG 2.x, the
# non-text contrast floor); tests/test_gui_theme.py checks it.


def _palette_row(*values: str) -> Mapping[str, str]:
    return MappingProxyType(dict(zip(TRACE_TOKENS, values, strict=True)))


def _by_theme(**rows: Mapping[str, str]) -> Mapping[str, Mapping[str, str]]:
    """The ``light`` and ``dark`` rows, and the row of its base for each palette theme."""
    return MappingProxyType(rows | {name: rows[base] for name, base in PALETTE_THEMES.items()})


#: ``{palette: {theme: {token: "#rrggbb"}}}``, tokens in `TRACE_TOKENS` order.
TRACE_PALETTES: Mapping[str, Mapping[str, Mapping[str, str]]] = MappingProxyType(
    {
        # The colours Tether drew before #675 (PRD §7.3, Appendix C D1): donor green
        # (0, 170, 0), acceptor red (220, 45, 45), FRET blue (40, 90, 220), total
        # grey (140, 140, 140). Only the idealized line changes: the old near-black
        # (20, 20, 20) was invisible on a dark plot (#617), so it is ink on light and
        # chalk on dark. Not colour-blind safe (green against red), so since #636 it is
        # the preference and not the default.
        "classic": _by_theme(
            light=_palette_row("#00aa00", "#dc2d2d", "#285adc", "#8c8c8c", "#121417"),
            dark=_palette_row("#00aa00", "#dc2d2d", "#285adc", "#8c8c8c", "#f2f4f5"),
        ),
        # Light: Paul Tol's "bright" set (green, purple, blue; values as published in
        # tol-colors 2.2.0, colorsets.bright). Dark: the Okabe-Ito set (bluish green,
        # reddish purple, sky blue; Wong 2011, doi:10.1038/nmeth.1618; bokeh 3.6.3
        # palettes.Colorblind8). Total and idealized are brand neutrals. The totals
        # proposed in #675 (#68717a light, #8d969c dark) failed the colour-vision check
        # against the acceptor (CIEDE2000 2.0 and 2.5 under simulated deuteranopia), so
        # they were moved to neutral-700 and neutral-200; see docs/reference/gui-theme.md.
        "safe": _by_theme(
            light=_palette_row("#228833", "#aa3377", "#4477aa", "#343a40", "#121417"),
            dark=_palette_row("#009e73", "#cc79a7", "#56b4e9", "#d5dadd", "#f2f4f5"),
        ),
    }
)
#: The palette a new installation draws (#636): the colour-blind-safe set.
DEFAULT_TRACE_PALETTE = "safe"


@cache
def _tokens() -> dict[str, Any]:
    path = resources.files("tether.gui") / "assets" / "brand" / "tokens.json"
    return json.loads(path.read_text(encoding="utf-8"))


_THEME_DIR = resources.files("tether.gui") / "assets" / "themes"
_HEX_COLOUR = re.compile(r"#[0-9a-f]{6}")


@cache
def _palette_theme(name: str) -> dict[str, Any]:
    return _checked(name, json.loads((_THEME_DIR / f"{name}.json").read_text(encoding="utf-8")))


def _checked(name: str, data: dict[str, Any]) -> dict[str, Any]:
    """Return ``data`` when it sets exactly the declared tokens; else raise `ValueError`."""
    if set(data) != {"title", "palette", "colors", "state"}:
        raise ValueError(f"theme file {name!r} has the keys {sorted(data)}")
    for group, declared in (("colors", COLOR_TOKENS), ("state", STATE_TOKENS)):
        tokens = data[group]
        if undeclared := sorted(set(tokens) - set(declared)):
            raise ValueError(f"theme file {name!r} sets undeclared {group} tokens: {undeclared}")
        if missing := sorted(set(declared) - set(tokens)):
            raise ValueError(f"theme file {name!r} does not set the {group} tokens: {missing}")
        for token, value in tokens.items():
            if not isinstance(value, str) or not _HEX_COLOUR.fullmatch(value):
                raise ValueError(f"theme file {name!r}: {token!r} is not #rrggbb: {value!r}")
    return data


@dataclass(frozen=True)
class Theme:
    """One resolved theme: its ``name``, its ``base`` and its colours by token (Qt-free).

    ``base`` is ``"light"`` or ``"dark"``. What exists in those two forms only (the icons,
    the brand art, napari's own themes) is chosen by ``base`` and never by ``name``.
    """

    name: str
    base: str
    colors: Mapping[str, str]
    states: Mapping[str, str]
    traces: Mapping[str, Mapping[str, str]]
    trace_palette: str = DEFAULT_TRACE_PALETTE

    def color(self, token: str) -> str:
        """The ``#rrggbb`` value of a window or plot token (``"text"``, ``"plot-axis"``…)."""
        return self.colors[token]

    def state(self, token: str) -> str:
        """The value of a state token: ``accept``, ``reject``, ``caution`` or ``info``."""
        return self.states[token]

    def trace(self, token: str, palette: str | None = None) -> str:
        """The data colour of ``token`` ([`TRACE_TOKENS`][]) in the active palette."""
        return self.traces[palette or self.trace_palette][token]


def theme(name: str, *, trace_palette: str = DEFAULT_TRACE_PALETTE) -> Theme:
    """Build the [`Theme`][] called ``name``, one of [`THEME_NAMES`][]."""
    if name not in THEME_NAMES:
        raise ValueError(f"theme must be one of {THEME_NAMES}, got {name!r}")
    if trace_palette not in TRACE_PALETTES:
        raise ValueError(f"trace palette must be one of {tuple(TRACE_PALETTES)}")
    if name in PALETTE_THEMES:
        data = _palette_theme(name)
        colors, states = data["colors"], data["state"]
    else:
        tokens = _tokens()
        colors, states = tokens[name], tokens["state"][name]
    return Theme(
        name=name,
        base=PALETTE_THEMES.get(name, name),
        colors=MappingProxyType(dict(colors)),
        states=MappingProxyType(dict(states)),
        traces=MappingProxyType({p: TRACE_PALETTES[p][name] for p in TRACE_PALETTES}),
        trace_palette=trace_palette,
    )


def mode_labels() -> tuple[tuple[str, str], ...]:
    """``(mode, label)`` for each of [`MODES`][], in order: the text a chooser shows."""
    brand = {"system": "System", "light": "Light", "dark": "Dark"}
    return tuple((m, brand.get(m) or _palette_theme(m)["title"]) for m in MODES)


# --- colour arithmetic (WCAG 2.x) -------------------------------------------------


def rgba(value: str, alpha: int = 255) -> tuple[int, int, int, int]:
    """``#rrggbb`` as an ``(r, g, b, alpha)`` tuple, the form pyqtgraph brushes take."""
    text = value.lstrip("#")
    return (int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16), int(alpha))


def relative_luminance(value: str) -> float:
    """WCAG 2.x relative luminance of an sRGB ``#rrggbb`` colour (0 black … 1 white)."""

    def channel(c: int) -> float:
        s = c / 255.0
        return s / 12.92 if s <= 0.04045 else ((s + 0.055) / 1.055) ** 2.4

    r, g, b, _ = rgba(value)
    return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)


def contrast_ratio(first: str, second: str) -> float:
    """WCAG 2.x contrast ratio of two colours, from 1 (same) to 21 (black on white)."""
    hi, lo = sorted((relative_luminance(first), relative_luminance(second)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


# --- session state ----------------------------------------------------------------

_state: dict[str, Any] = {
    "mode": "system",
    "trace_palette": DEFAULT_TRACE_PALETTE,
    "app": None,
    # The (theme name, trace palette) last applied and announced to subscribers.
    "applied": None,
}
_subscribers: list[Callable[[], Callable[[Theme], None] | None]] = []
#: Where the heading font files are read from (a test points it at an empty folder).
_FONT_DIR = resources.files("tether.gui") / "assets" / "brand" / "fonts"
_FONT_FILES = ("RedHatDisplay-Regular.ttf", "RedHatDisplay-Medium.ttf", "RedHatDisplay-Bold.ttf")
_fonts: dict[str, Any] = {}


def mode() -> str:
    """The selected mode, one of [`MODES`][]: ``"system"`` or the name of a theme."""
    return str(_state["mode"])


def trace_palette() -> str:
    """The selected trace palette: ``"safe"`` (the default) or ``"classic"``."""
    return str(_state["trace_palette"])


def system_theme_name() -> str:
    """``"dark"`` when the operating system reports a dark scheme, else ``"light"``.

    ``QStyleHints.colorScheme`` (Qt 6.5+) answers ``Unknown`` where the platform does
    not say (the offscreen platform, some Linux desktops); that falls back to light.
    """
    from pyqtgraph.Qt import QtCore, QtGui

    app = QtGui.QGuiApplication.instance()
    if app is None:
        return "light"
    scheme = app.styleHints().colorScheme()
    return "dark" if scheme == QtCore.Qt.ColorScheme.Dark else "light"


def current() -> Theme:
    """The active [`Theme`][], resolved from [`mode`][]."""
    selected = mode()
    return theme(
        system_theme_name() if selected == "system" else selected,
        trace_palette=trace_palette(),
    )


def subscribe(callback: Callable[[Theme], None]) -> None:
    """Call ``callback(theme)`` after each change of the active theme.

    A bound method is held by weak reference, so subscribing does not keep a dock
    alive; still [`unsubscribe`][] in ``close()``. A plain function is held strongly.
    """

    def strong() -> Callable[[Theme], None]:
        return callback

    bound = hasattr(callback, "__self__")
    _subscribers.append(weakref.WeakMethod(callback) if bound else strong)  # type: ignore[arg-type]


def unsubscribe(callback: Callable[[Theme], None]) -> None:
    """Stop calling ``callback``; a callback that was never subscribed is ignored."""
    _subscribers[:] = [ref for ref in _subscribers if ref() not in (None, callback)]


def _notify(active: Theme) -> None:
    for ref in list(_subscribers):
        callback = ref()
        if callback is None:
            _subscribers.remove(ref)
            continue
        try:
            callback(active)
        except RuntimeError as exc:  # its Qt widget was deleted without unsubscribe
            if "already deleted" not in str(exc):
                raise
            _subscribers.remove(ref)


def set_mode(selected: str) -> Theme:
    """Select ``"system"`` or a theme of [`THEME_NAMES`][] and re-colour every open window."""
    if selected not in MODES:
        raise ValueError(f"theme mode must be one of {MODES}, got {selected!r}")
    _state["mode"] = selected
    return _refresh()


def set_trace_palette(name: str) -> Theme:
    """Select the trace palette ``"safe"`` or ``"classic"`` and re-colour every open plot.

    Only the data colours change: subscribers are called with the new [`Theme`][], and
    the window palette stays as it is. Storing the choice is the caller's part.
    """
    if name not in TRACE_PALETTES:
        raise ValueError(f"trace palette must be one of {tuple(TRACE_PALETTES)}, got {name!r}")
    _state["trace_palette"] = name
    return _refresh()


def _refresh() -> Theme:
    active = current()
    key = (active.name, active.trace_palette)
    if key != _state["applied"]:
        if _state["app"] is not None and (_state["applied"] or (None,))[0] != active.name:
            _apply(active)
        _state["applied"] = key
        _notify(active)
    return active


def install(app: Any | None = None) -> Theme:
    """Give the ``QApplication`` the active theme; safe to call more than once.

    Sets the Fusion style (so the three operating systems draw one window), the
    palette and style sheet of [`current`][], loads the heading font, and connects
    ``QStyleHints.colorSchemeChanged`` so the ``"system"`` mode follows the OS.
    """
    from pyqtgraph.Qt import QtWidgets

    app = app or QtWidgets.QApplication.instance()
    if app is None:
        raise RuntimeError("theme.install() needs a QApplication")
    active = current()
    if _state["app"] is not app:
        _state["app"] = app
        app.setStyle("Fusion")
        load_fonts()
        app.styleHints().colorSchemeChanged.connect(_on_system_scheme_changed)
        _apply(active)
        _state["applied"] = (active.name, active.trace_palette)
        _notify(active)
    return active


def _on_system_scheme_changed(*_args: object) -> None:
    if mode() == "system":
        _refresh()
    else:  # the frame of a check box depends on the scheme in each theme
        _apply(current())


def _apply(active: Theme) -> None:
    app = _state["app"]
    app.setPalette(_palette(active))
    for kind, palette in _option_palettes(active, system_theme_name() == "dark").items():
        app.setPalette(palette, kind)
    app.setStyleSheet(_style_sheet(active))
    _draw_links_again(app)


def _draw_links_again(app: Any) -> None:
    """Give the links of each open label the link color of the theme in force.

    A ``QLabel`` keeps the link color its text was first drawn with, and setting the same
    text again does nothing. So the text is cleared first (#2302, #2391). A label that Qt
    draws as plain text is left alone, also when its text holds ``<a ``.
    """
    from pyqtgraph.Qt import QtCore, QtGui, QtWidgets

    formats = QtCore.Qt.TextFormat
    for widget in app.allWidgets():
        if not isinstance(widget, QtWidgets.QLabel):
            continue
        text, text_format = widget.text(), widget.textFormat()
        if "<a " not in text or text_format == formats.PlainText:
            continue
        if text_format == formats.AutoText and not QtGui.Qt.mightBeRichText(text):
            continue
        widget.clear()
        widget.setText(text)


def _palette(active: Theme) -> QtGui.QPalette:
    from pyqtgraph.Qt import QtGui

    role = QtGui.QPalette.ColorRole
    group = QtGui.QPalette.ColorGroup
    c = active.color
    roles = {
        role.Window: c("window"),
        role.WindowText: c("text"),
        role.Base: c("surface"),
        role.AlternateBase: c("window"),
        role.Text: c("text"),
        role.Button: c("surface"),
        role.ButtonText: c("text"),
        role.ToolTipBase: c("surface"),
        role.ToolTipText: c("text"),
        role.PlaceholderText: c("text-muted"),
        role.Highlight: c("selection"),
        role.HighlightedText: c("selection-text"),
        role.Accent: c("selection"),  # Q3: no accent colour; ink marks the selection
        role.Link: active.state("info"),
        role.LinkVisited: active.state("info"),
        role.Light: c("surface"),
        role.Midlight: c("window"),
        role.Mid: c("border"),
        role.Dark: c("border"),
        role.Shadow: c("border"),
    }
    palette = QtGui.QPalette()
    for r, value in roles.items():
        palette.setColor(r, QtGui.QColor(value))
    for r in (role.WindowText, role.Text, role.ButtonText):
        palette.setColor(group.Disabled, r, QtGui.QColor(c("text-muted")))
    return palette


def _option_palettes(active: Theme, dark_system: bool) -> dict[str, QtGui.QPalette]:
    """The palette of each widget class that shows an option to choose (#2500).

    Fusion has no color role for the ring of a radio button or the frame of a check box. It
    makes both from ``Window``, darker: almost black on black in a dark theme. Inside the
    window, these classes draw only that and the line around a menu with ``Window``. So in a
    dark theme the role holds the color from which Fusion makes an edge in ``text-muted``, or
    halfway from there to the window for a disabled option.

    When the operating system has a dark scheme (``dark_system``), Fusion draws the frame of a
    check box much lighter, in each theme, and in a light theme it is then lost on the window.
    The palette takes that back. In ``qfusionstyle.cpp`` of Qt 6.11 a ring is
    ``window.darker(150)`` and a frame ``window.darker(140).lighter(110)``, or ``lighter(240)``
    with a dark scheme.
    """
    from pyqtgraph.Qt import QtGui

    group = QtGui.QPalette.ColorGroup
    window, muted = QtGui.QColor(active.color("window")), QtGui.QColor(active.color("text-muted"))
    both = zip(muted.getRgb(), window.getRgb(), strict=True)
    halfway = QtGui.QColor(*((a + b) // 2 for a, b in both))
    dark = active.base == "dark"
    frame = window.darker(140).lighter(110)
    palettes = {}
    for kind in ("QRadioButton", "QCheckBox", "QMenu"):
        palette = palettes[kind] = _palette(active)
        for g in (group.Active, group.Inactive, group.Disabled):
            edge = (halfway if g == group.Disabled else muted) if dark else frame
            if kind == "QRadioButton":
                source = edge.lighter(150) if dark else window
            elif dark_system:
                source = edge.darker(172)
            else:
                source = edge.lighter(127) if dark else window
            palette.setColor(g, QtGui.QPalette.ColorRole.Window, source)
    return palettes


def _style_sheet(active: Theme) -> str:
    # Short on purpose (#675): the palette does most of the work. A widget opts in to
    # a state colour with the dynamic property ``tetherRole``.
    caution, reject = active.state("caution"), active.state("reject")
    return (
        f'QLabel[tetherRole="caution"] {{ color: {caution}; border: 1px solid {caution}; '
        "padding: 6px; }\n"
        f'QLabel[tetherRole="error"] {{ color: {reject}; }}\n'
    )


#: The width, in logical pixels, of the line that the buttons below draw.
_FOCUS_LINE = 1.5


@cache
def focus_button_class() -> type[QtWidgets.QPushButton]:
    """Return a ``QPushButton`` class that draws a line around its focus (#2510).

    Fusion shows the keyboard focus of a push button by the color of its frame. A flat
    button has no frame, and the frame of a default button has that color already, so
    neither of them changes. A button of this class also draws a line in the text color
    just inside its edge. It does so only while Qt itself would show the focus: after the
    keyboard moved it, and not after a click. Its size stays the same.
    """
    from pyqtgraph.Qt import QtWidgets

    state = QtWidgets.QStyle.StateFlag
    shown = state.State_HasFocus | state.State_KeyboardFocusChange

    class FocusButton(QtWidgets.QPushButton):
        def paintEvent(self, event: QtGui.QPaintEvent) -> None:  # noqa: N802 - Qt override
            super().paintEvent(event)
            option = QtWidgets.QStyleOptionButton()
            self.initStyleOption(option)
            if option.state & shown != shown:
                return
            _draw_focus(self, option.palette.buttonText(), inset=1)  # its frame stays visible

    return FocusButton


def _draw_focus(widget: QtWidgets.QWidget, ink: QtGui.QBrush, *, inset: float = 0) -> None:
    """Draw the line of the focus around *widget*, *inset* pixels inside its edge."""
    from pyqtgraph.Qt import QtCore, QtGui

    painter = QtGui.QPainter(widget)
    try:
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        painter.setPen(QtGui.QPen(ink, _FOCUS_LINE))
        edge = _FOCUS_LINE / 2 + inset
        area = QtCore.QRectF(widget.rect()).adjusted(edge, edge, -edge, -edge)
        painter.drawRoundedRect(area, 2, 2)
    finally:
        painter.end()


def show_focus(button: QtWidgets.QAbstractButton) -> None:
    """Draw a line around *button* while it has the keyboard focus (#2534).

    It is for a button that cannot be of the class of [`focus_button_class`][], such as a tool
    button that Qt makes for a tool bar. The line lies on the button as a child widget, so it
    also shows where a style sheet draws the button with no mark for the focus. The button
    keeps its look and its size. The line shows only while Qt itself would show the focus.
    """
    _focus_line_class()(button)


@cache
def _focus_line_class() -> type[QtWidgets.QWidget]:
    from pyqtgraph.Qt import QtCore, QtWidgets

    kinds = QtCore.QEvent.Type
    attribute = QtCore.Qt.WidgetAttribute

    class FocusLine(QtWidgets.QWidget):
        def __init__(self, button: QtWidgets.QAbstractButton) -> None:
            super().__init__(button)
            self.setAttribute(attribute.WA_TransparentForMouseEvents)
            self.setAttribute(attribute.WA_NoSystemBackground)
            self.hide()
            button.installEventFilter(self)

        def eventFilter(self, button: Any, event: Any) -> bool:  # noqa: N802 - Qt override
            kind = event.type()
            if kind in (kinds.FocusIn, kinds.Resize):
                self.setGeometry(button.rect())
                self.setVisible(button.hasFocus())
            elif kind == kinds.FocusOut:
                self.hide()
            return False

        def paintEvent(self, _event: QtGui.QPaintEvent) -> None:  # noqa: N802 - Qt override
            if self.window().testAttribute(attribute.WA_KeyboardFocusChange):
                _draw_focus(self, self.parentWidget().palette().buttonText())

    return FocusLine


#: The height of the bar of a chosen button, then its distance from the bottom and the sides.
_CHECKED_BAR = (2, 2, 5)


def show_checked(page: QtWidgets.QWidget) -> None:
    """Mark each push button of *page* that stays down while it is chosen (#2591).

    Fusion shows a chosen push button only by a face that is a little darker, and in a dark
    theme nobody can see that. So such a button also gets a bar in the text color, below its
    text and inside the frame that shows the focus. Its size, its text and the mark of its
    focus stay the same. A button that is made later gets no bar.
    """
    from pyqtgraph.Qt import QtWidgets

    for button in page.findChildren(QtWidgets.QPushButton):
        if button.isCheckable():
            button.installEventFilter(_checked_bar_class()(button))


@cache
def _checked_bar_class() -> type[QtCore.QObject]:
    from pyqtgraph.Qt import QtCore, QtGui

    class CheckedBar(QtCore.QObject):
        # Not a child widget as the line of the focus is: a screen reader would find it.
        def eventFilter(self, button: Any, event: Any) -> bool:  # noqa: N802 - Qt override
            if event.type() != QtCore.QEvent.Type.Paint or not button.isChecked():
                return False
            button.event(event)  # the button draws itself first
            height, below, side = _CHECKED_BAR
            area = button.rect().adjusted(side, button.height() - below - height, -side, -below)
            painter = QtGui.QPainter(button)
            painter.fillRect(area, button.palette().buttonText())
            painter.end()
            return True

    return CheckedBar


# --- the heading font -------------------------------------------------------------


def load_fonts() -> str | None:
    """Register Red Hat Display with Qt once; return its family, or ``None``.

    A file that is missing or that Qt refuses leaves the heading font at the system
    font, logged in one line; the application starts normally either way.
    """
    if "family" in _fonts:
        return _fonts["family"]
    from pyqtgraph.Qt import QtGui

    family: str | None = None
    failed: list[str] = []
    for name in _FONT_FILES:
        try:
            data = (_FONT_DIR / name).read_bytes()
        except OSError:
            failed.append(name)
            continue
        font_id = QtGui.QFontDatabase.addApplicationFontFromData(data)
        families = QtGui.QFontDatabase.applicationFontFamilies(font_id) if font_id >= 0 else []
        if families:
            family = families[0]
        else:
            failed.append(name)
    if failed:
        # One missing weight would leave Qt to fake it from another, so any failure
        # gives the system font, as the warning and the docs say.
        family = None
        _log.warning(
            "Red Hat Display not fully loaded (%s); headings use the system font",
            ", ".join(failed),
        )
    _fonts["family"] = family
    return family


def heading_font(point_size: float | None = None) -> QtGui.QFont:
    """The font for titles and headings: Red Hat Display Medium, else the system font.

    Body text, tables and numbers keep the system font; Red Hat Display is a display
    face (#675, Q4).
    """
    from pyqtgraph.Qt import QtGui

    font = QtGui.QFont(QtGui.QGuiApplication.font())
    family = load_fonts()
    if family is not None:
        font.setFamilies([family])
    font.setWeight(QtGui.QFont.Weight.Medium)
    if point_size is not None:
        font.setPointSizeF(point_size)
    elif font.pointSizeF() > 0:  # -1 when the system font is set in pixels
        font.setPointSizeF(font.pointSizeF() + 1.0)
    return font


# --- pyqtgraph --------------------------------------------------------------------


def style_graphics(graphics: Any, active: Theme | None = None) -> None:
    """Colour a pyqtgraph widget and every plot in it from ``active``.

    ``graphics`` is a ``GraphicsLayoutWidget``, or a ``PlotWidget`` with its one plot.

    Sets the background, the axis lines and labels (``plot-axis``), the grid lines
    (``plot-grid``, at full opacity so the token is the colour seen), the title and
    the legend text. pyqtgraph 0.14 draws the grid with the axis tick pen.
    """
    import pyqtgraph as pg

    active = active or current()
    axis, grid, text = active.color("plot-axis"), active.color("plot-grid"), active.color("text")
    graphics.setBackground(active.color("plot-background"))
    single = isinstance(graphics, pg.PlotWidget)
    for item in [graphics.getPlotItem()] if single else list(graphics.ci.items):
        if not isinstance(item, pg.PlotItem):
            continue
        for name in ("left", "bottom", "right", "top"):
            ax = item.getAxis(name)
            ax.setPen(axis)
            ax.setTextPen(axis)
            if ax.grid is not False:
                ax.setGrid(255)
            ax.setTickPen(grid if ax.grid is not False else axis)
        item.titleLabel.setAttr("color", text)
        if item.titleLabel.text:
            item.titleLabel.setText(item.titleLabel.text)
        if item.legend is not None:
            item.legend.setLabelTextColor(text)
            for _sample, label in item.legend.items:  # setLabelTextColor only stores it
                label.setText(label.text)


#: Where ``tether.analysis.interval_plot`` says which mark of an interval an artist is. The name is
#: written here too, because the GUI takes no new import from the core (ADR-0100).
_INTERVAL_MARK_ATTR = "_tether_interval_mark"
#: The marks of an interval over replicates in a dark theme (#2619): the least contrast to the
#: paper, and the greatest opacity. The caps keep the band weaker than the lines, and the lines
#: weaker than the curve of the series (an opacity of 0.8 or 1), also for a layer color that is
#: itself hard to see on dark paper. The histogram of one series has no curve, but a fill of 0.7.
_DARK_INTERVAL_MARKS: Mapping[str, tuple[float, float]] = MappingProxyType(
    {"band": (1.44, 0.5), "replicate": (2.15, 0.79)}
)
#: The greatest opacity of a replicate line on that fill.
_UNDER_A_FILL = 0.69


@contextmanager
def figure_colors(figure: Any, active: Theme | None = None) -> Iterator[None]:
    """Lend a Matplotlib ``Figure`` the colours of ``active`` for one draw (ADR-0174).

    Only the paper and the ink change: white faces and edges take ``plot-background``, and
    black text, lines and edges take ``text``. In a light theme only the margin takes
    ``plot-background``: the plot area stays white, because the fourth series colour has a
    contrast of 3.06 on white and less than 3 on the plot background of each light theme.

    A data colour stays the one an export writes. So does what lies on the data and not on
    the paper: every mark over a heat map, and a row of markers with no line, such as the
    peaks on the anticorrelation events. In a dark theme the band and the replicate lines of an
    interval keep their colour too, and are less transparent, so that they are as easy to see
    as on white (#2619).

    The figure has its own colours back when the block ends, so a file saved from it at any
    other time is the same in every theme.
    """
    active = active or current()
    paper, ink = active.color("plot-background"), active.color("text")
    before = _artists(figure)
    undo = _swap_colors(figure, [figure.patch], {"white": paper})
    dark = {"white": paper} if active.base == "dark" else {}
    undo += _swap_colors(figure, before, {"black": ink, **dark})
    if active.base == "dark":
        undo += _strengthen_intervals(before, paper)
    try:
        yield
    finally:
        for setter, value in undo:
            setter(value)
        # An axis makes the ticks it still needs while it draws, as copies of its first one.
        known = {id(artist) for artist in before}
        made = [artist for artist in _artists(figure) if id(artist) not in known]
        _swap_colors(figure, made, {ink: "black"})


def _artists(figure: Any) -> list[Any]:
    """Every artist of ``figure``, with the ticks that an axis keeps and does not need now.

    ``findobj`` leaves those ticks out, and the layout of a later draw can need them (#2705).
    """
    from matplotlib.axis import Axis

    found = figure.findobj()
    ticks = [t for a in found if isinstance(a, Axis) for t in (*a.majorTicks, *a.minorTicks)]
    known = {id(artist) for artist in found}
    return found + [a for tick in ticks if id(tick) not in known for a in tick.findobj()]


def _strengthen_intervals(
    artists: Iterable[Any], paper: str
) -> list[tuple[Callable[[Any], None], Any]]:
    """Make the marks of an interval less transparent; return the calls that undo it."""
    from matplotlib.colors import to_hex
    from matplotlib.lines import Line2D
    from matplotlib.patches import StepPatch

    artists = list(artists)
    filled = {id(a.axes) for a in artists if isinstance(a, StepPatch) and a.get_fill()}
    undo: list[tuple[Callable[[Any], None], Any]] = []
    for artist in artists:
        kind = getattr(artist, _INTERVAL_MARK_ATTR, None)
        if kind is None:
            continue
        if kind == "band":
            (color,) = artist.get_facecolor()
        else:  # a line on a survival, and an outline on a histogram
            color = artist.get_color() if isinstance(artist, Line2D) else artist.get_edgecolor()
        least, most = _DARK_INTERVAL_MARKS[kind]
        if id(artist.axes) in filled:
            most = min(most, _UNDER_A_FILL)
        alpha = artist.get_alpha()
        undo.append((artist.set_alpha, alpha))
        artist.set_alpha(_dark_alpha(to_hex(color), alpha, paper, least, most))
    return undo


def _dark_alpha(color: str, alpha: float, paper: str, least: float, most: float) -> float:
    """Return the opacity at which ``color`` is as easy to see on ``paper`` as on white.

    It is the smallest one, in steps of 0.01 from ``alpha`` to ``most``, that gives the contrast
    that ``alpha`` gives on white, and ``least`` or more.
    """

    def contrast(opacity: float, ground: str) -> float:
        pairs = zip(rgba(color)[:3], rgba(ground)[:3], strict=True)
        drawn = "".join(f"{round(opacity * c + (1 - opacity) * g):02x}" for c, g in pairs)
        return contrast_ratio(f"#{drawn}", ground)

    # A renderer rounds each channel its own way, which moves a contrast by less than 1%.
    wanted = 1.01 * max(least, contrast(alpha, "#ffffff"))
    steps = (k / 100 for k in range(round(100 * alpha), round(100 * most)))
    return next((step for step in steps if contrast(step, paper) >= wanted), most)


def _swap_colors(
    figure: Any, artists: Iterable[Any], swaps: Mapping[str, str]
) -> list[tuple[Callable[[Any], None], Any]]:
    """Give ``artists`` the colours ``swaps`` names; return the calls that undo it."""
    from matplotlib.collections import Collection, QuadMesh
    from matplotlib.colors import to_rgb, to_rgba_array
    from matplotlib.image import AxesImage
    from matplotlib.lines import Line2D
    from matplotlib.patches import Patch
    from matplotlib.text import Text

    properties = {
        Text: ("color",),
        Line2D: ("color", "markerfacecolor", "markeredgecolor"),
        Patch: ("facecolor", "edgecolor"),
        Collection: ("facecolor", "edgecolor"),
    }
    on_data: set[int] = set()
    for ax in figure.axes:
        if any(isinstance(child, (QuadMesh, AxesImage)) for child in ax.get_children()):
            on_data.update(map(id, (*ax.lines, *ax.texts, *ax.patches, *ax.collections)))
        on_data.update(id(line) for line in ax.lines if line.get_linestyle() == "None")
    table = [(to_rgb(old), to_rgb(new)) for old, new in swaps.items()]
    undo: list[tuple[Callable[[Any], None], Any]] = []
    for artist in artists:
        if id(artist) in on_data:
            continue
        names = next((n for kind, n in properties.items() if isinstance(artist, kind)), ())
        for name in names:
            value = getattr(artist, f"get_{name}")()
            colors = to_rgba_array(value)
            changed = colors.copy()
            for old, new in table:
                seen = (colors[:, 3] > 0) & (abs(colors[:, :3] - old) < 1e-6).all(axis=1)
                changed[seen, :3] = new
            if (changed != colors).any():
                setter = getattr(artist, f"set_{name}")
                undo.append((setter, value))
                setter(changed if isinstance(artist, Collection) else tuple(changed[0]))
    return undo


# --- interface icons (#677) -------------------------------------------------------

#: The interface icons of the brand kit (#671), one SVG file per theme base in
#: ``assets/brand/icons/<base>/<name>.svg``: eleven section and action icons and the
#: busy mark. Each is ink on a light theme and chalk on a dark theme (Q3).
ICON_NAMES = (
    "project",
    "import",
    "movie",
    "extract",
    "correct",
    "curate",
    "idealize",
    "analyze",
    "conditions",
    "export",
    "hand-off",
    "busy",
)
_ICON_DIR = resources.files("tether.gui") / "assets" / "brand" / "icons"


def icon(name: str, active: Theme | None = None) -> QtGui.QIcon:
    """The interface icon ``name`` ([`ICON_NAMES`][]) for ``active`` (default: current).

    The icon does not follow a later change of theme by itself: a widget that shows
    one [`subscribe`][]\\ s and sets it again, as the shell's menus do. An icon is
    never the only sign of a function; every menu item keeps its text.
    """
    from pyqtgraph.Qt import QtGui

    if name not in ICON_NAMES:
        raise ValueError(f"icon must be one of {ICON_NAMES}, got {name!r}")
    active = active or current()
    return QtGui.QIcon(str(_ICON_DIR / active.base / f"{name}.svg"))


def icon_renders(qicon: QtGui.QIcon, size: int = 24) -> bool:
    """True when ``qicon`` draws at least one visible pixel at ``size`` px.

    ``QIcon.isNull`` is not enough: an icon made from a file name is not null even
    when no Qt plugin can read the file. Without the SVG plugins (``qsvgicon``,
    ``qsvg``) the pixmap comes back empty, and this returns False.
    """
    from pyqtgraph.Qt import QtCore

    if qicon.isNull():
        return False
    image = qicon.pixmap(QtCore.QSize(size, size)).toImage()
    return any(
        image.pixelColor(x, y).alpha() > 0
        for y in range(image.height())
        for x in range(image.width())
    )


def missing_icons() -> list[str]:
    """``theme/name`` of every interface icon that does not render; empty when all do.

    Needs a ``QGuiApplication``. The installer smoke test calls it in the installed
    environment, which proves that the bundle carries Qt's SVG plugins (#677).
    """
    return [
        f"{theme_name}/{icon_name}"
        for theme_name in THEME_BASES
        for icon_name in ICON_NAMES
        if not icon_renders(icon(icon_name, theme(theme_name)))
    ]


#: The brand drawings a window may show, one SVG per base (``<name>-<base>.svg``).
BRAND_ART = ("start-art", "tile")
_BRAND_DIR = resources.files("tether.gui") / "assets" / "brand"


def brand_pixmap(
    name: str,
    width: int,
    active: Theme | None = None,
    *,
    device_pixel_ratio: float = 1.0,
) -> QtGui.QPixmap:
    """The brand drawing ``name`` ([`BRAND_ART`][]) of ``active``, ``width`` px wide (#689).

    The height follows the drawing's view box. The pixmap is drawn at
    ``device_pixel_ratio`` times the size and carries that ratio, so it stays sharp on
    a high-density screen. Like [`icon`][], it does not follow a later change of
    theme by itself. An unreadable drawing gives a null pixmap, never an exception.
    """
    from pyqtgraph.Qt import QtCore, QtGui, QtSvg

    if name not in BRAND_ART:
        raise ValueError(f"brand art must be one of {BRAND_ART}, got {name!r}")
    active = active or current()
    try:
        data = (_BRAND_DIR / f"{name}-{active.base}.svg").read_bytes()
    except OSError:
        return QtGui.QPixmap()
    renderer = QtSvg.QSvgRenderer(QtCore.QByteArray(data))
    view = renderer.viewBoxF()
    if not renderer.isValid() or view.width() <= 0 or width <= 0:
        return QtGui.QPixmap()
    height = width * view.height() / view.width()
    pixmap = QtGui.QPixmap(
        max(1, round(width * device_pixel_ratio)), max(1, round(height * device_pixel_ratio))
    )
    pixmap.fill(QtGui.QColor(TRANSPARENT))
    painter = QtGui.QPainter(pixmap)
    try:
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        renderer.render(painter)
    finally:
        painter.end()
    pixmap.setDevicePixelRatio(device_pixel_ratio)
    return pixmap


# --- the preview of a theme (#1936) -----------------------------------------------

#: The levels of the preview's two-state sketch, donor and FRET, as fractions of a plot's
#: height from its bottom, one per step. It is a drawing, not data; the acceptor mirrors
#: the donor.
_PREVIEW_STEPS = (0.3, 0.75, 0.75, 0.3, 0.75, 0.3, 0.3, 0.75)


def preview_pixmap(
    active: Theme,
    title: str,
    width: int = 320,
    height: int = 110,
    *,
    device_pixel_ratio: float = 1.0,
) -> QtGui.QPixmap:
    """A small picture of a window in ``active``, for a theme chooser (#1936).

    The left part shows ``title`` and the text, muted-text, selection and state tokens on the
    window and surface colours. The right part shows two plots with the donor, acceptor, FRET
    and idealized colours. Drawing it changes neither the session's theme nor a window.
    """
    from pyqtgraph.Qt import QtCore, QtGui

    ratio = device_pixel_ratio
    pixmap = QtGui.QPixmap(max(1, round(width * ratio)), max(1, round(height * ratio)))
    pixmap.setDevicePixelRatio(ratio)
    pixmap.fill(QtGui.QColor(active.color("window")))
    painter = QtGui.QPainter(pixmap)
    try:
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        _paint_preview(painter, active, title, QtCore.QRectF(0, 0, width, height))
    finally:
        painter.end()
    return pixmap


def _paint_preview(painter: QtGui.QPainter, active: Theme, title: str, area: Any) -> None:
    from pyqtgraph.Qt import QtCore, QtGui

    def pen(value: str, thickness: float = 1.0) -> QtGui.QPen:
        return QtGui.QPen(QtGui.QColor(value), thickness)

    font = QtGui.QFont(QtGui.QGuiApplication.font())
    font.setPixelSize(max(8, round(area.height() * 0.115)))
    painter.setFont(font)
    margin = 8.0
    inner = area.adjusted(margin, margin, -margin, -margin)
    panel = QtCore.QRectF(inner.left(), inner.top(), inner.width() * 0.45, inner.height())
    row = panel.height() / 5
    pad = 6.0

    painter.setPen(pen(active.color("border")))
    painter.setBrush(QtGui.QColor(active.color("surface")))
    painter.drawRect(panel)
    lines = (
        (title, "text", False),
        ("Selected", "selection-text", True),
        ("Not selected", "text", False),
        ("Details", "text-muted", False),
    )
    for index, (text, token, selected) in enumerate(lines):
        cell = QtCore.QRectF(panel.left(), panel.top() + index * row, panel.width(), row)
        if selected:
            painter.fillRect(cell, QtGui.QColor(active.color("selection")))
        painter.setPen(pen(active.color(token)))
        painter.drawText(
            cell.adjusted(pad, 0, -pad, 0),
            int(QtCore.Qt.AlignmentFlag.AlignVCenter | QtCore.Qt.AlignmentFlag.AlignLeft),
            painter.fontMetrics().elidedText(
                text, QtCore.Qt.TextElideMode.ElideRight, int(cell.width() - 2 * pad)
            ),
        )
    painter.setPen(QtCore.Qt.PenStyle.NoPen)
    dot = row * 0.45
    for index, state in enumerate(STATE_TOKENS):
        painter.setBrush(QtGui.QColor(active.state(state)))
        left = panel.left() + pad + index * dot * 1.8
        painter.drawEllipse(QtCore.QRectF(left, panel.top() + 4 * row + dot / 2, dot, dot))

    plots = QtCore.QRectF(panel.right() + margin, inner.top(), 0, inner.height())
    plots.setRight(inner.right())
    gap = margin / 2
    upper = QtCore.QRectF(plots.topLeft(), plots.bottomRight())
    upper.setHeight((plots.height() - gap) / 2)
    lower = upper.translated(0, upper.height() + gap)
    mirrored = tuple(1.05 - level for level in _PREVIEW_STEPS)
    for plot, curves in (
        (upper, (("donor", _PREVIEW_STEPS, 1.5), ("acceptor", mirrored, 1.5))),
        (lower, (("fret", _PREVIEW_STEPS, 3.5), ("idealized", _PREVIEW_STEPS, 1.0))),
    ):
        painter.fillRect(plot, QtGui.QColor(active.color("plot-background")))
        painter.setPen(pen(active.color("plot-grid")))
        painter.drawLine(
            QtCore.QPointF(plot.left(), plot.center().y()),
            QtCore.QPointF(plot.right(), plot.center().y()),
        )
        painter.setPen(pen(active.color("plot-axis")))
        painter.drawLine(plot.topLeft(), plot.bottomLeft())
        painter.drawLine(plot.bottomLeft(), plot.bottomRight())
        step = plot.width() / len(_PREVIEW_STEPS)
        painter.setBrush(QtCore.Qt.BrushStyle.NoBrush)
        for token, levels, thickness in curves:
            points = [
                QtCore.QPointF(plot.left() + (i + side) * step, plot.bottom() - v * plot.height())
                for i, v in enumerate(levels)
                for side in (0, 1)
            ]
            painter.setPen(pen(active.trace(token), thickness))
            painter.drawPolyline(points)
