---
description: "How the project makes a demo video: the procedure, the rule for external services, what the picture must not show, and the file layout."
---

# Making the demo videos

**Who this page is for.** Anyone who writes, records or reviews a demo video of the documentation
site. It assumes that you know the application and the
[writing style guide](writing-style.md). You need write access to `bioedca/tether` to merge a
script. Users do not need this page.

[ADR-0184](../adr/0184-the-demo-videos-are-recorded-from-merged-scripts-on-the-maintainer-s-machines.md)
records the decisions, their reasons and the facts behind them.
[Design of the documentation site](site-design.md#videos) gives the look of a video.

The tools are not in the repository yet. Each tool issue adds its commands to this page.

## The recording machine

The Mac mini of the maintainer records and renders each video. The video of the tMAVEN hand-off is
the one exception. It is recorded on izel, a Linux laptop of the maintainer.

| Machine | Recorder | Before the first recording |
|---|---|---|
| Mac mini | FFmpeg, with its AVFoundation input | The maintainer permits screen recording in the settings of macOS. |
| izel | wf-recorder, in a private Sway session | The maintainer installs wf-recorder. |

Use the tMAVEN environment of izel as it is. Do not change it.
Use OBS only for a step that an agent cannot do.

The recordings, the sound and the final files stay in the folder for the recordings. Do not write
the path of that folder in the repository, an issue or a pull request.

## Make a video

Two pull requests make one video. The first one has the script, and the second one has the result.

!!! warning

    Merge the script before you make the narration. The text goes to an external service, and only
    merged text is public.

1. Write the narration script and the step list of the video. Take the text from the pages of the
   site.
2. Ask the maintainer to approve the script and the step list. The merge of this first pull
   request is the approval.
3. Make the narration from the merged script. Do it in the place that holds the ElevenLabs key.
4. Record the application on the recording machine from the step list. Record one time for each
   color scheme.
5. Add the cards, the step titles and the zooms. Then export the two final files.
6. Make the captions, the chapters and the transcript from the script.
7. Check each final file against [What the picture must not show](#what-the-picture-must-not-show).
8. Ask the maintainer to watch the final video in the folder that the merge card names. The merge
   of the second pull request is the approval.

Each final file has 1920 x 1080 pixels and 30 frames per second. Write the Tether version, the
commit and the operating system of the recording in the second pull request.

## Render the cards, the step titles and the zooms

`scripts/video/render_video.py` makes the picture of a video with
[Hyperframes](https://github.com/heygen-com/hyperframes) 0.10.86, license Apache-2.0. The npm lock
file in `scripts/video/hyperframes/` pins that version. The tool needs Node.js 22.19 or later,
FFmpeg and Python 3.11 or later.

Install Hyperframes and its browser one time, in the folder of the repository. They take about
500 MB, and all of it is in the folder `scripts/video/hyperframes/`. The browser is Chrome
Headless Shell 158.0.8127.107.

```sh
(
  cd scripts/video/hyperframes
  mkdir -p .cache/home
  export HOME="$PWD/.cache/home" HYPERFRAMES_CACHE_DIR="$PWD/.cache"
  export HYPERFRAMES_NO_TELEMETRY=1 HYPERFRAMES_NO_UPDATE_CHECK=1
  npm ci
  npx --no-install hyperframes browser ensure --force
)
```

The variable `HOME` keeps the npm cache and the settings of Hyperframes in that folder too. The
parentheses keep the variables out of your shell.

Then run one of these commands in the same folder. `<recordings>` is the folder that has one folder
for each video. The files of a video are in `<recordings>/<video>/`.

```sh
python scripts/video/render_video.py <video> <recordings>
python scripts/video/render_video.py trial <recordings>
```

The first command reads `recording-light.mp4`, `record-light.json`, `recording-dark.mp4` and
`record-dark.json` in `<recordings>/<video>/`. It writes `render-light.mp4`, `render-dark.mp4` and
`starts.json` in the same folder. `starts.json` gives the start
of each step in the finished video. The second command makes a test video with each part, from
two pictures of the window.

The tool turns off the usage reports and the update check of Hyperframes for each render. It also
turns off each installation. The render makes no request to a different computer.

### The texts of the cards

`docs/videos/sources/<video>/video.json` has the texts of the two cards. The
[sample](https://github.com/bioedca/tether/blob/main/docs/videos/sources/sample/video.json) has
each key.

| Key | Card | Text |
|---|---|---|
| `section` | Title | The section of the application. |
| `title` | Title | The title of the video, 60 characters at most. |
| `data_lines` | Title | One to three lines about the data. The usual line is "Synthetic demo data". |
| `next_video` | Closing | The title of the next video. Leave it out for the last video. |
| `citation` | Closing | The citation of Tether. |
| `license` | Closing | The license of the video. |

The Tether version on the title card comes from the record of the recording. The step titles, the
key terms and the names of the controls come from the step list.

The tool stops when a text is too long or when Red Hat Display does not have a character. That
font has no Greek letter and no arrow. Write "gamma" and not the letter.

### The places in the picture

- The step title and the key terms are above the picture of the application. They do not hide a
  control.
- A recording of 1824 x 856 pixels shows at its own size. A different size is scaled.
- The lowest 120 pixels are free for the captions. On a card, the lowest 220 pixels are free.
- A zoom shows for 2 seconds or more.

## The rule for external services

- Send a script to ElevenLabs only after its pull request is merged.
- Send no uncommitted text and no laboratory data to an external service.
- Render on the recording machine only. Do not use the cloud render of Hyperframes.
- Turn off the usage reports and the update check of Hyperframes for each render.
- Do not write the ElevenLabs key in a command line, a file, a log or a comment.

There is one exception. The one test request of
[issue #1580](https://github.com/bioedca/tether/issues/1580) sends the terms of the new
pronunciation dictionary before they are merged. The terms are public words.

These conditions hold for each request to ElevenLabs:

- The account has a paid plan.
- The model is not a beta model.
- The setting "Improve the models for everyone" of the account is off.
- The maintainer has read the current terms of the service.
- The terms permit a public video with the license CC BY 4.0.

## What the picture must not show

- A private path, an account name or the name of a computer.
- A notification, the desktop, or a window of a different program.
- Laboratory data, or the name of a real construct, person or laboratory.
- The mark on a picture of the application.

Three windows of other programs are exceptions. Each one is permitted only in a video whose step
list names it:

- a terminal,
- the installer of Tether,
- the window of tMAVEN.

On macOS, the menus of Tether are in the menu bar of the screen. A step that shows a menu can show
the menus of Tether there. It must not show the other parts of the menu bar.

### The one exception for the data

The video of the Deep-LASI import has a second part with public traces. They come from
[Zenodo record 7561162](https://zenodo.org/records/7561162). This is the only laboratory data that
a video can show. The video gives these three things:

- the citation, which names the authors of the traces:
  [doi:10.1038/s41467-023-42272-9](https://doi.org/10.1038/s41467-023-42272-9),
- the license of the traces, CC BY 4.0,
- a line that says that the traces were converted to text.

The first part of the same video uses synthetic files. The video says that Deep-LASI did not write
them.

## The file layout

In this table, `<video>` is the short name of one video.

| Folder | Content | On the site |
|---|---|---|
| `scripts/video/` | The code of the tools: the Hyperframes project, the narration tool, and the recording and export tools. | No |
| `docs/videos/sources/<video>/` | The sources of one video: the script, the step list and the data file. | No |
| `docs/videos/sources/` | The pronunciation dictionary. | No |
| `docs/videos/<video>/` | The files that a reader gets: the captions, the chapters and the transcript. | Yes |

The line `videos/sources/` of `exclude_docs` in `mkdocs.yml` keeps the sources off the site.

- Put only Markdown files, or files below `docs/`, in the pull request of a script. Such a pull
  request needs no metered review.
- One script pull request is an exception. The one of
  [issue #1596](https://github.com/bioedca/tether/issues/1596) also has code, so it gets a
  Greptile review.
- Do not commit a video file or a sound file to ordinary Git.

[Issue #1585](https://github.com/bioedca/tether/issues/1585) decides where the two final files of
a video are. The first video gives the sizes for that decision.

## When a page changes

1. Read the step list of each video of the page.
2. If the change makes a video wrong, mark the video as stale. The site then shows a notice.
3. Open an issue to record the video again.

The change of the page does not wait for the new video.
