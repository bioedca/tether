---
description: "The approved design of the Tether documentation site: the colors, the type, the shapes, the motifs, the parts of a page and the videos."
---

# Design of the documentation site

**Who this page is for.** Anyone who changes the look of the Tether documentation site: its
colors, fonts, page parts or videos. It assumes you know the [Brand](../brand.md) page. It needs
no access to `bioedca/tether`.

This page records the approved design of the documentation site. The maintainer approved the
design on 2026-11-28. The site gets the design in steps, and each step has its own issue. A part
of the design is in use only after its issue is closed. Until then, the site keeps the look that
it has today.

The design is for Zensical. It uses style tokens and few template
overrides. Today, MkDocs with the Material theme builds the site.
[ADR-0161](../adr/0161-zensical-builds-the-documentation-site.md) records the decision to move
the site to Zensical.

## Rules that do not change

- The colors are the five brand colors and the gray scale of the brand kit
  (`src/tether/gui/assets/brand/tokens.json`).
- A reader can tell a link, a warning and the current page without color.
- All fonts, images and videos come from the site. No page asks a different host for a file.
- The mark keeps its shape. The small mark replaces it at 32 px and smaller.
- The mark is never on a picture of the application or on a figure of data.
- Each text color has a contrast of 7:1 or more with its ground.

The design is monochrome. It has no accent color and no state color.

## Colors

| Token | Light scheme | Dark scheme | Use |
|---|---|---|---|
| Page | `#fbfbfa` | `#14171b` | The ground of each page. |
| Tile | `#f2f4f5` | `#1f2327` | Reader statement, code blocks, tiles, table heads, pictures, videos. |
| Text | `#121417` (17.8:1 on the page) | `#f2f4f5` (16.3:1) | Body text, headings, links. A link has an underline. |
| Muted text | `#4b535a` (7.6:1 on the page, 7.1:1 on a tile) | `#b6bdc2` (9.5:1 on the page, 8.3:1 on a tile) | Labels, captions, sidebar items that are not current. |
| Line | `#d5dadd` | `#2b3036` | Thin borders and the line of the sidebar. |
| Strong line | `#b6bdc2` | `#4b535a` | The rule of a note. A note also has an icon and a label. |
| Strong | `#121417` | `#f2f4f5` | Buttons, dots, step numbers, the rule of a warning. |
| Text on strong | `#fbfbfa` | `#0d0f12` | The text of a button and the number in a dot. |
| Ink band | `#121417` | `#0d0f12` | Header, home banner, footer. |
| Text on the ink band | `#f2f4f5` (16.7:1) | `#f2f4f5` (17.4:1) | Header text and banner text. |
| Muted text on the ink band | `#b6bdc2` (9.7:1) | `#b6bdc2` (10.1:1) | Footer text and the banner lead. |
| Line on the ink band | `#343a40` | `#2b3036` | The lower edge of the header. |
| Inline code ground | The text color at 9 % | The text color at 9 % | The ground of code in a sentence. |

The header is ink in the light scheme and ground in the dark scheme. In the dark scheme, a tile
is lighter than the page.

## Type

| Token | Value | Use |
|---|---|---|
| Heading font | Red Hat Display 500 | Page title 2.15 em, section 1.42 em, subsection 1.14 em, home banner 2.7 em. |
| Label | Red Hat Display 700, 0.74 em, capitals, letter space 0.17 em | Page-type label, reader statement label, callout label. |
| Body font | Red Hat Text 400, 400 italic and 700 | 17 px, line height 1.7, a line of 41 em at most. |
| Code font | Red Hat Mono 400 | 0.87 em. |
| Companion fonts | Source Sans 3 400 and 600, Source Code Pro 400 | Only for the characters that the Red Hat fonts do not have. |

The font files come from the site. Italic text uses Red Hat Text Italic. The companion fonts give
the characters that the Red Hat fonts do not have, such as α, γ and →.

## Shape and space

| Token | Value | Use |
|---|---|---|
| Small corner | 10 px | Code blocks, tables, sidebar items. |
| Tile corner | 18 px | Tiles, the reader statement, pictures, videos. |
| Full corner | Half of the height | Buttons, the search field, the version menu. |
| Space unit | 18 px | Each margin and each padding is a multiple of the unit. |

## Motifs

All motifs come from mark 42a.

- **Beam row:** the nine dots of the mark, below each page title. The beam-row rule of the brand
  kit stays as the section rule.
- **Dot on a line:** a filled dot shows the current page on the line of the sidebar. A second dot
  shows the current section on the line of the page index.
- **Step dots:** the number of a step is in a filled dot.
- **Pixel grid:** the home banner shows the mark on the pixel grid, as the start page of the
  application does.
- **Application icons:** the interface icons of the application show beside the how-to guides in
  the sidebar and in the six stages of the home page.

## Parts of a page

| Part | Design |
|---|---|
| Header | An ink band with the small lockup, the two group tabs, the search field, the version menu, the scheme switch and the repository link. |
| Sidebar | The sections of the current group. A line and a dot show the current page. A current item is on a tile. |
| Page index | "On this page", with a line and a dot for the current section. |
| Breadcrumb, previous and next | A breadcrumb above the title. Two tiles at the end of a page for the previous page and the next page. |
| Page-type label | A label above the title: Tutorial, How-to guide, Reference or Explanation. |
| Reader statement | A tile below the title, with the label "Who this page is for". |
| Callout | A vertical line, an icon and a label. A note has a thin line. A warning has a line of 4 px in the strong color. |
| Code block | A tile with the language and a copy control. |
| Table | A thin border, round corners and a head on a tile. A reference page with a wide table has no page index. |
| Tabs in the text | A row of names with a line below the current name. |
| Picture | A picture and its caption on a tile. A picture can have a light file and a dark file. |
| Home page | An ink banner with the tagline, two buttons and the mark on the pixel grid. Then the overview video, the three questions, the six stages and the citation. Then the four sections that stay from the page of today, as plain text. |
| Search panel | A panel in the middle of the page, with the title, the path and one line of text for each result. |
| Version menu | A menu in the header. A notice below the header shows on a version that is not the latest. |
| Footer | An ink band with the copyright line and the AI-use line. |

The two navigation groups stay: "Using Tether" and "Project & maintainers". Each group is a tab
in the header row. The sidebar shows only the sections of the current group. The home page has
no sidebar.

The home page shows the three questions of a new reader first. The six stages come after them.
Four sections of the home page of today stay below the citation:

- "Where each feature runs today",
- "For contributors",
- "Support Tether",
- "License".

The list "Where to go next" goes away.

## Search panel

The search panel is the search of Zensical. This section records what that search can do in
Zensical 0.1.4 with zensical-ui 0.0.44, the versions in `requirements-docs.txt`. The search of
Zensical 0.1.6 with zensical-ui 0.0.45 has the same settings and the same search script.

### How the search sorts the results

Each heading of a page is one result. The API reference gives 6,053 of the 8,303 results of the
index. The search compares two results in this sequence:

1. The field that has the search word. A title counts most, then the navigation path, then the
   text.
2. The number of search words that are near each other in the result.
3. The position of the word in the field. A field that starts with the word comes first.
4. The number of matches.
5. The order of the index. The index has the pages of the top folder first, then each folder in
   alphabetical order, so `api/` comes before `how-to/`.

The name of an API object often starts with the search word, as `GammaSummary` does. The title of
a guide often has the word near its end, as "Correct a dataset for leakage (α) and gamma (γ)"
does. Thus the API objects come first.

### What you can set

| Setting | What it does | Effect on the order |
|---|---|---|
| `enabled` of the `search` plugin | Turns the search on or off. | None. |
| `separator` of the `search` plugin | Sets the characters that split the text into words. | Small. |
| `search.exclude` in the front matter | Removes the page from the search. | Large, because it removes pages. |
| `{ data-search-exclude }` after a heading | Removes the section from the search. | Large, because it removes sections. |
| `tags` in the front matter | Gives the page a tag. The search panel shows a filter for each tag. | None. A reader who selects a tag sees only the pages with that tag. |

The search takes its language from `theme.language`. Zensical ignores the other options of the
MkDocs search plugin, such as `lang`, `pipeline` and `fields`. Zensical has no setting that gives
a page more weight in the order.

### Trial of the settings

A trial on 2026-12-08 searched for five words on a build of `main`. The table gives the position of
the first result from a guide. A guide is a how-to guide, the tutorial or the install page.

| Word | Default settings | `_` removed from `separator` | API reference excluded | Tag "Guide" selected |
|---|---|---|---|---|
| gamma | 51 of 218 | 48 of 208 | 6 of 113 | 1 of 17 |
| leakage | 28 of 199 | 20 of 190 | 11 of 138 | 1 of 14 |
| extract | 1 of 728 | 1 of 714 | 1 of 453 | 1 of 32 |
| install | 2 of 356 | 2 of 353 | 2 of 255 | 1 of 30 |
| export | 2 of 409 | 2 of 399 | 2 of 286 | 1 of 32 |

No setting puts the guides first and keeps each page in the search. The site keeps the default
settings. On 2026-12-08 the maintainer chose to tag the guides with "Guide", so that a reader can
filter the search to them. [Issue #1831](https://github.com/bioedca/tether/issues/1831) adds the
tags.

## Videos

- **Video block:** the player of the browser is on a tile. Below it are the title, the duration
  and the Tether version that the video shows. Then come a line that opens the transcript and a
  link to the demo data. A last line says that the voice is synthetic.
- **Place:** each video is at the start of its task in a guide. The top of the guide lists its
  videos. The overview video is below the banner of the home page.
- **Transcript:** the transcript of a video is closed. A line below the video opens it.
- **Stale notice:** a video that shows an older version of a page has a notice above it.
- **Two files:** each video has a light file and a dark file. The page shows the file for its
  color scheme.
- **Title card:** two seconds. It shows the small lockup, the section, the title, the Tether
  version and the words "Synthetic demo data". The lowest part of the card stays free, because
  the controls of the player show there.
- **Step title:** a burned-in title at the top left names each step. The bottom of the picture
  stays free for the captions.
- **Zoom:** the picture zooms to one control. A ring shows the control, and a label gives its
  name as the application writes it.
- **Closing card:** the next video, the citation and the license. No music.
- **On a phone, upright:** the video stays at the top of the screen while its task is in view.
  Large buttons go to the previous step and the next step. A switch selects a stop after each
  step. The captions are on when a video starts.
- **On a phone, sideways:** the screen shows the video and a narrow column with the step buttons
  and the switch.
