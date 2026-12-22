---
description: "How to select one of the eight themes and the trace colors of the Tether application window, and the checks the colors passed."
---

<!--
SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
SPDX-License-Identifier: GPL-3.0-or-later
-->

# Application window themes and trace colors

**Who this page is for.** Anyone who wants to change the theme or the trace colors of the
Tether application window. Also anyone who wants to know the trace colors and how they were
checked. It assumes you can
open the Tether application window. It does not assume you know Qt or color science.

The Tether application window has eight themes, four light and four dark, and two sets of
trace colors. This page tells you how to select a theme and a set of trace colors. It also records the
trace colors and how they were checked.

## Select a theme

At the start, Tether uses the light or dark scheme of your operating system. When the
operating system changes its scheme, the application window changes too.

To select a theme yourself, use **View → Theme**:

| Item | Result |
|---|---|
| System | The application window follows the operating system. This is the default. |
| Light | The application window is always light. |
| Dark | The application window is always dark. |
| Catppuccin Latte, Everforest Light, Rosé Pine Dawn | The application window is light, in the colors of that palette. |
| Gruvbox Dark, Kanagawa Wave, Tokyo Night | The application window is dark, in the colors of that palette. |

The application window, the plots and the movie viewer change immediately. You do not have to start
Tether again. Tether keeps your selection for the next session, and you can also change it in
**Edit → Preferences…**. In that window, a picture shows each theme when you point at its name in
the list. The application window changes only when you select the name.

If the operating system does not report a scheme, the System item gives the light theme.

![The Tether application window in the light theme, with a synthetic demonstration trace](../assets/gui/theme-light.png)

![The Tether application window in the dark theme, with the same synthetic demonstration trace](../assets/gui/theme-dark.png)

The two pictures show a synthetic trace, not measured data, in the default trace colors. They
were made on Linux with the offscreen Qt platform.

## Select the trace colors

The donor, acceptor, FRET, total and idealized lines have their own colors. A new
installation uses a set that persons with a red-green color-vision deficiency can tell apart:
green donor, magenta acceptor, blue FRET. To use the classic green and red set, use
**View → Trace colors**:

| Item | Result |
|---|---|
| Color-blind safe (default) | Green donor, magenta acceptor, blue FRET. The set passes the color-vision check below. |
| Classic green and red | Green donor, red acceptor, blue FRET, as in older versions of Tether. |

The plots and the movie viewer change immediately. Tether keeps your selection for the next
session, in the settings file outside the install folder
([Settings Tether keeps outside the install folder](../install.md#settings-tether-keeps-outside-the-install-folder)).
If Tether cannot write that file, your selection holds until you close Tether and the status
bar says that it was not kept.

The trace colors do not change the figures that Tether exports or any data. Each theme has
its own value of each color (see [Trace colors](#trace-colors)). A theme named after a palette
uses the trace colors of Light or Dark.

## What the theme changes

- **The application window.** Tether uses the Qt Fusion style on all operating systems, with the colors
  of the theme. In Light and Dark the selected item is ink or chalk, because the brand has no
  accent color. In the other themes it has a color of the palette.
- **The plots.** The background, the axes, the grid and the labels of each plot take the
  colors of the theme. No plot has a black background in the light theme.
- **The Analyze preview.** The background, the text and the axes of the figure take the colors
  of the theme. The colors of the data do not change. In a light theme, the plot area stays white
  ([ADR-0174](../adr/0174-the-analyze-preview-is-drawn-in-the-colors-of-the-window-theme-and-an-export-is-not.md)).
- **The movie viewer.** The napari viewer uses its own `light` or `dark` theme. The area around
  the image has the window color of the Tether theme.
- **Section titles.** Section titles use Red Hat Display. Body text, tables and numbers
  use the system font. If Tether cannot load the font files, it uses the system font
  and writes one line in the log.

The theme does not change the figures that Tether exports. Exported figures are made
with Matplotlib and have no brand element ([ADR-0044](../adr/0044-matplotlib-base-plot-export-backend.md)).

The colors of Light and Dark are the tokens in `src/tether/gui/assets/brand/tokens.json`
(see [Brand](../brand.md)). Each other theme has one file in `src/tether/gui/assets/themes/`
(see [Themes from editor palettes](#themes-from-editor-palettes)). The module
`tether.gui.theme` is the only module in `src/tether/gui` that contains a color value. A test makes sure of this.

## Themes from editor palettes

Six themes use the colors of known editor palettes
([#1936](https://github.com/bioedca/tether/issues/1936)). Tether read the colors from the npm
package `tm-themes`, version 1.12.13. Each palette has the MIT license.

| Theme | Base | Palette project |
|---|---|---|
| Catppuccin Latte | Light | [catppuccin/vscode](https://github.com/catppuccin/vscode) |
| Everforest Light | Light | [sainnhe/everforest-vscode](https://github.com/sainnhe/everforest-vscode) |
| Rosé Pine Dawn | Light | [rose-pine/vscode](https://github.com/rose-pine/vscode) |
| Gruvbox Dark | Dark | [jdinhify/vscode-theme-gruvbox](https://github.com/jdinhify/vscode-theme-gruvbox) |
| Kanagawa Wave | Dark | [paccodes/kanagawa-vscode-theme](https://github.com/paccodes/kanagawa-vscode-theme) |
| Tokyo Night | Dark | [tokyo-night/tokyo-night-vscode-theme](https://github.com/tokyo-night/tokyo-night-vscode-theme) |

Some palette colors have too little contrast for text. Tether made these colors darker or lighter
until the text had a contrast of 4.5 : 1. The plot backgrounds changed too, until each trace color
had a contrast of 3 : 1. The theme file names each changed color and its first value. The file
`NOTICE.txt` beside the theme files has the copyright and license of each palette.

The palettes have no trace colors of their own. A theme with a light base uses the trace colors of
Light, and a theme with a dark base uses those of Dark. Thus the color-vision check below is the
same for each theme.

## Icons and progress cues

The interface icons come from the brand kit ([Brand](../brand.md)). Each icon has a light
version (ink) and a dark version (chalk), and the icons change with the theme.

**Menus.** These menu items show an icon beside their text:

| Menu item | Icon |
|---|---|
| File → Open project | project |
| Curation → Assign category | curate |
| Hand-off → Hand to tMAVEN | hand-off |
| Hand-off → Import return leg | import |
| Import → Deep-LASI bundle | import |
| Conditions → Conditions… | conditions |

An icon is never the only sign of a function. Each menu item keeps its text.

The **File**, **View** and **Help** menus show in every section. Each other menu shows only in
its own section:

| Section | Menus |
|---|---|
| Prepare | Import |
| Curate and correct | Curation, Hand-off, Conditions, Corrections, Idealize |
| Analyze | none: the page is the plot builder |

**Busy indicator.** When a task runs and does not give a percentage, the right end of the
status bar shows the busy indicator and the name of the task, for example `Correction pass`.
The three wavefronts of the mark light in sequence, from
the surface to the molecule. The indicator stops when the task stops.

If your operating system asks for reduced motion, the wavefronts do not move. The
indicator then shows the still mark and the name of the task. Tether reads this setting
each time a task starts:

| Operating system | Setting |
|---|---|
| Windows | Animation effects is off (Windows 11: Settings → Accessibility → Visual effects) |
| macOS | Reduce motion is on (System Settings → Accessibility → Display) |
| Linux (GNOME) | Animations are off (`org.gnome.desktop.interface enable-animations` is false) |

On a Linux desktop other than GNOME, Tether cannot read the setting, and the wavefronts
move.

**Progress row.** The progress row is a row of beam dots for a task that gives a
percentage. The dots fill from left to right, and the percentage is beside the row.
Assistive technology reads the row as a progress bar with its value. The whole-project fit,
**Idealize → Idealize project…** (`Idealizing project`), gives a percentage: one step for
each state count it fits. It also shows **Cancel**
([#625](https://github.com/bioedca/tether/issues/625)).

![The menus with their icons, the busy indicator and the progress row in the light theme](../assets/gui/indicators-light.png)

![The menus with their icons, the busy indicator and the progress row in the dark theme](../assets/gui/indicators-dark.png)

The two pictures were made on Linux with the offscreen Qt platform.

## Trace colors

The colors of data are not brand colors. Tether has two sets of trace colors. Each set
has one value for each theme.

- **Safe** is a set for persons with a color-vision deficiency. It is the default
  ([#636](https://github.com/bioedca/tether/issues/636)).
- **Classic** is the set that Tether used before: green donor, red acceptor, blue FRET,
  gray total. You can select it in **View → Trace colors**. The idealized line is now ink
  on light and chalk on dark. Before, it was near-black on a black plot and you could not
  see it ([#617](https://github.com/bioedca/tether/issues/617)).

| Token | Classic, light | Classic, dark | Safe, light | Safe, dark |
|---|---|---|---|---|
| Donor | `#00aa00` (3.0 : 1) | `#00aa00` (6.2 : 1) | `#228833` (4.4 : 1) | `#009e73` (5.6 : 1) |
| Acceptor | `#dc2d2d` (4.6 : 1) | `#dc2d2d` (4.1 : 1) | `#aa3377` (5.9 : 1) | `#cc79a7` (6.3 : 1) |
| FRET | `#285adc` (5.7 : 1) | `#285adc` (3.3 : 1) | `#4477aa` (4.5 : 1) | `#56b4e9` (8.3 : 1) |
| Total | `#8c8c8c` (3.2 : 1) | `#8c8c8c` (5.7 : 1) | `#343a40` (11.1 : 1) | `#d5dadd` (13.6 : 1) |
| Idealized | `#121417` (17.8 : 1) | `#f2f4f5` (17.4 : 1) | `#121417` (17.8 : 1) | `#f2f4f5` (17.4 : 1) |

The ratio is the WCAG 2.x contrast against the plot background of the theme (`#fbfbfa`
light, `#0d0f12` dark). In each theme, each trace color has a contrast of 3 : 1 or more. Each
text color of the application window has a contrast of 4.5 : 1 or more.

### Sources of the safe set

- **Light:** donor, acceptor and FRET are green, purple and blue of Paul Tol's "bright"
  set. The values are from the `tol-colors` package, version 2.2.0, `colorsets.bright`.
- **Dark:** donor, acceptor and FRET are bluish green, reddish purple and sky blue of the
  Okabe–Ito set. The values agree with Wong, B. (2011), *Points of view: Color
  blindness*, Nature Methods 8, 441, [doi:10.1038/nmeth.1618](https://doi.org/10.1038/nmeth.1618),
  and with the `Colorblind8` palette of the `bokeh` package, version 3.6.3.
- **Total and idealized:** brand neutrals (`neutral-700` and ink on light,
  `neutral-200` and chalk on dark).

### Color-vision check of the safe set

The test [`tests/test_gui_theme.py`](https://github.com/bioedca/tether/blob/main/tests/test_gui_theme.py) simulates protanopia, deuteranopia and tritanopia.
It uses the model of Machado, Oliveira and Fernandes (2009), IEEE TVCG 15(6), 1291–1298,
[doi:10.1109/TVCG.2009.113](https://doi.org/10.1109/TVCG.2009.113), at severity 1.0. The
matrices agree with `colorspacious` 1.1.2. Then the test calculates the CIEDE2000 color
difference (Sharma, Wu and Dalal 2005, [doi:10.1002/col.20070](https://doi.org/10.1002/col.20070))
between each two colors in one plot: donor, acceptor and total in the intensity plot, and
FRET and the idealized line in the FRET plot.

Each pair must have a difference of 10 or more. Palettailor uses the same limit for
categorical colors (Lu et al. 2021, [doi:10.1109/TVCG.2020.3030406](https://doi.org/10.1109/TVCG.2020.3030406)).
This limit is a design decision of Tether, not a law of perception.

The smallest difference for each vision type:

| Vision | Safe, light | Safe, dark |
|---|---|---|
| Normal | 28.7 (acceptor and total) | 26.5 (FRET and idealized) |
| Protanopia | 14.8 (acceptor and total) | 23.6 (FRET and idealized) |
| Deuteranopia | 17.1 (acceptor and total) | 15.9 (donor and acceptor) |
| Tritanopia | 25.4 (acceptor and total) | 26.4 (acceptor and total) |

The first proposal for the total color was `#68717a` (light) and `#8d969c` (dark). These
colors failed the check: with deuteranopia, the total and the acceptor had a difference of
2.0 (light) and 2.5 (dark). Thus the total color changed to `#343a40` and `#d5dadd`. A test
keeps this result.

The classic set does not pass this check. With deuteranopia, the green donor and the red
acceptor have a difference of 5.0. This is why the safe set is the default and the classic
set is only an option ([#636](https://github.com/bioedca/tether/issues/636)).
