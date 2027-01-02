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

Each tool issue adds its commands to this page. A tool that has no section here is not in the
repository yet.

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

## Record the steps and export a file

The tools need Python 3.11 or later and FFmpeg with FFprobe. The recording also needs the
environment of Tether. `<recordings>` is the folder for the recordings.

### Write the step list

The step list of a video is `docs/videos/sources/<video>/steps.toml`. Write each control name as the
application writes it. Use the accessible name of a control that has only a picture.
The [sample list](https://github.com/bioedca/tether/blob/main/docs/videos/sources/sample/steps.toml)
has three steps. An unknown key is an error.

| Key of the file | Meaning |
|---|---|
| `version` | The version of the format. It is `1`. |
| `project` | The project that is open when the recording starts. It is a file name of the demo data. Without this key, no project is open. |
| `windows` | The permitted windows of other programs that the video shows: `terminal`, `installer` or `tmaven`. |
| `[[step]]` | One table for each step, in order. |

| Key of a step | Meaning |
|---|---|
| `id` | The name of the step for the tools: lower-case letters, digits and hyphens. |
| `title` | The step title in the picture, and the title of the chapter. It has at most 60 characters. The narration script has the same titles in the same order. |
| `actions` | What the agent does, in order. The next table gives the actions. |
| `expect` | The result that shows after the actions. One item is `{ text = "..." }` or `{ control = "...", state = "..." }`. The states are `shown`, `gone`, `enabled`, `disabled`, `checked` and `unchecked`. |
| `window` | The window of the step. Without this key, it is the window of Tether. |
| `seconds` | The shortest time of the step, from 2 to 120. Without this key, it is 4. |
| `zoom` | The control of the zoom, as `{ control = "..." }`. |
| `terms` | The key terms that the picture shows. |

| `do` of an action | `control` | `value` |
|---|---|---|
| `click` | A button, a tab, a check box, or a cell of a list. `at = [x, y]` gives a place inside it, from 0 to 1. | None |
| `menu` | The path of a menu entry, such as `View > Trace colors > Classic green and red`. | None |
| `choose` | A drop-down list. | The entry |
| `type` | A field. The text replaces its content. | The text |
| `key` | None | A key, such as `Right` or `Ctrl+Z` |

### Prepare the recording

1. Check out the commit that the video shows. The working copy must have no changes.
2. Get the tags with `git fetch --tags`. The version on the title card comes from them.
3. Put the demo data into one folder. Keep the times of the files.
4. On the Mac mini, permit screen recording for the program that starts the run.
5. Unlock the screen, and do not use the machine during the run.

The run prepares the application itself, in the same way for each recording:

| Setting | Value |
|---|---|
| Size of the window | 1824 x 856 pixels, without the title bar |
| Color scheme | The one of `--scheme` |
| Trace colors | **Color-blind safe** |
| Folder | `/tmp/tether-demo`, with a copy of the demo data. The run makes it and removes it. After a run that was killed, remove it by hand. |
| Curator name | `Demo` |
| Hints, update check, last project | Off |

The run has its own home folder inside that folder. So it does not read or change the settings of
the user.

### Record

Run the command one time for each color scheme. Use the same commit for the two recordings, because
the two files of a video show one Tether version:

```sh
python scripts/video/record.py docs/videos/sources/<video>/steps.toml \
  --scheme light --data <demo data> --out <recordings>
```

With `--recorder wf-recorder`, also give the name of its screen with `--source`.

An agent starts the run and reads its result. The run then does these steps:

1. It opens Tether and starts the recorder on the window only.
2. It does the actions of each step with a drawn pointer. The real pointer is not in the picture.
3. It compares the window with `expect`. If the result is different, the run stops.
4. It looks for private names in each text of the window. If it finds one, the run stops.
5. It cuts the recording to the steps and writes the record.

A step takes `seconds`, or its sound and 0.5 seconds if that is longer. So each step has the same
length in the two color schemes. The run stops when the result does not show in that time. It also
stops when a different program comes to the front.

| File in `<recordings>/<video>/` | Content |
|---|---|
| `raw-<scheme>.mkv` | The raw recording. |
| `recording-<scheme>.mp4` | The steps only, with 1824 x 856 pixels and 30 frames per second. |
| `record-<scheme>.json` | The times of the steps, the zooms and the key terms, and the place of each zoom. Also the version, the commit and the operating system. |
| `sounds.json` | The length of each sound. The narration tool writes it before the recording. |

Look at each recording before you use it. The run reads the text of the controls, but not the text
inside a plot or an image.

The tool records only the window of Tether. It refuses a step in a different window.

### Menus and dialogs of the system

Some parts of an application are outside its window, or the system draws them:

| Part | Where the system shows it | In a recording |
|---|---|---|
| Menus on macOS | In the menu bar of the screen | Inside the window, as on Linux and Windows |
| The dialogs to open and to save a file | In a window of the system, with the folders of the user | The dialog of Qt, which shows the demo folder |
| Notifications and questions of the system | At the edge or in the center of the screen | Not permitted. Record again if one shows. |

### Export and check a final file

```sh
python scripts/video/export.py export <render> <recordings>/<video>/<video>-light.mp4 \
  --sounds <recordings>/<video>/sounds.json --starts <recordings>/<video>/starts.json
python scripts/video/export.py check <recordings>/<video>/<video>-light.mp4
```

The render of the cards and the zooms writes `starts.json`. Without the two last options, the file
has no sound. The two commands print these values, and they fail when one is wrong:

- the size in pixels, the frame rate and the duration,
- the size in bytes and the SHA-256,
- the formats of the picture and the sound.

A final file is an MP4 file with H.264 video and AAC sound. All current browsers play these two
formats. WebM with AV1 is smaller, but Safari on older Apple devices does not play it. The picture
has 4:2:0 color, because not all browsers play H.264 with more color. The index is at the start of
the file, so a browser can start before it has the complete file.

### Versions

| Machine | Recorder | FFmpeg and FFprobe |
|---|---|---|
| Mac mini | The AVFoundation input of FFmpeg | 8.1.1 |
| izel | wf-recorder 0.6.0. It was not tried yet. | 9.1 |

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

The menu bar of macOS is not in the picture. [Menus and dialogs](#menus-and-dialogs-of-the-system)
says how a recording shows the menus of Tether.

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
