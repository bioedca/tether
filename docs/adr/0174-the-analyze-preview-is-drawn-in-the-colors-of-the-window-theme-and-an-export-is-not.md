<!--
SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
SPDX-License-Identifier: GPL-3.0-or-later
-->

# 0174 — The Analyze preview is drawn in the colors of the window theme, and an export is not

- **Status:** accepted; supersedes the white preview of
  [ADR-0124](0124-the-plot-builder-s-composition-unit-renderer-and-staleness-and-frame-time-policies.md)
  and [ADR-0145](0145-the-analyze-section-is-the-plot-builder-and-the-histogram-dock-is-retired.md); their other
  decisions govern unchanged
- **Date:** 2026-12-22
- **Deciders:** bioedca (Decision Desk card `d1-1936-matplotlib-preview` of 2026-12-22, answer
  "Theme the preview, new ADR",
  [record](https://github.com/bioedca/tether/issues/1982#issuecomment-7932664493); the record
  itself is approved on its own card at the pull request's head)
- **PRD anchor:** §7.7 FR-PLOT ("One renderer"), §7.9 FR-EXPORT, §7.3 (the window themes)
- **Milestone:** none (Sprint D1, charter [#1982](https://github.com/bioedca/tether/issues/1982))
- **Issue:** [#1936](https://github.com/bioedca/tether/issues/1936)

## Context and problem statement

ADR-0124 chose one Matplotlib `Figure` for the preview and the export, so that what is exported
is what was seen. ADR-0145 accepted the consequence that the preview keeps the export's white
background in the dark theme. #1936 brings the themes to four light and four dark ones, and asks
that the Matplotlib preview follow the theme. A white sheet in a dark window is the largest bright
area of the application.

The renderers of `tether.analysis.plot_export` use fixed colors. Text, axes and model curves
are black, the background is white, and marks over a dark heat map are white. A dark background
alone would hide the text. How does the preview take the theme's colors while a file stays as it is?

## Decision drivers

- An exported file is the same, byte for byte, in every theme. A theme is a choice about a
  window and never a parameter of a figure.
- The numbers, the layout, the series colors and the text are the same on the screen and in the
  file. There is still one `Figure` and one renderer.
- Text reaches a contrast of 4.5 : 1 and each series color 3 : 1 (WCAG 2.x, 1.4.3 and 1.4.11),
  the floors that every theme meets.

## Considered options

1. **Lend the figure the theme's colors for each draw on the screen** (chosen).
2. **Give each renderer a theme argument.** The figure on the canvas then has the theme's colors,
   so an export must draw a second figure. That is the two drawings ADR-0124 refused, and sixteen
   renderers and their golden values change.
3. **Set Matplotlib's `rcParams` while a renderer runs.** The renderers name black and white in
   their calls, which `rcParams` does not change, and the figure again has the theme's colors.
4. **Keep the white preview.** It was offered on the card and not chosen.

## Decision outcome

Chosen: **1**.

- `tether.gui.theme.figure_colors` is a context manager. The preview's canvas enters it in
  `draw()`. It changes the colors, lets Matplotlib draw, and gives the figure its own colors back.
  `Figure.savefig` does not call the canvas's `draw()`, so no export passes through it.
- **Only the paper and the ink change.** White faces and edges take the theme's `plot-background`.
  Black text, lines and edges take its `text`. No other color changes.
- **What lies on the data keeps its color**: every mark over a heat map, and a row of markers with
  no line, such as the peaks on the anticorrelation events. There the data and not the paper is
  the background.
- **In a light theme the plot area stays white**, and the margin takes the theme. The fourth series
  color, `#cc79a7`, has a contrast of 3.06 on white and of 2.95 to 2.97 on the plot backgrounds of
  the light themes, and the data colors do not change.
- A change of the theme draws the same figure again. It does not compute the plot again.

"What is exported is what was seen" (ADR-0124) now means the same figure: the same data, series
colors, text and layout. It no longer includes the color of the background and of the text.

### What an exported file keeps

Black text on an opaque white background, in every theme, with the same provenance record. The
theme is not in the record, because it changes nothing in the file.

### Consequences

- Good: the page follows all eight themes, and no renderer, export or golden value changes.
- Trade-off: the preview is no longer a proof of the printed background. The guide of the Analyze
  section says so.
- Trade-off: a renderer that draws a gray mark on the paper must choose a gray that is clear on
  both backgrounds. The two grays in use, `0.4` and `0.5`, have a contrast of 3 : 1 or more in
  each theme.
- Trade-off: a heat map keeps its own colors, so the light end of a map is a bright area in a dark
  theme.
- A new black or white mark on the paper needs no work. A new kind of mark on the data does, and it
  belongs in `figure_colors`.

## More information

- Code: `src/tether/gui/theme.py` (`figure_colors`), `src/tether/gui/analysis_section.py` (the
  canvas). Tests: `tests/test_gui_theme.py` and `tests/test_analysis_section.py`. For each of the
  sixteen plots, one of them compares the exported file before and after a draw in a dark theme.
- Checked with Matplotlib 3.11.0, the version of the base lock.
- Number: reserved with `claim.py reserve-adr`.
