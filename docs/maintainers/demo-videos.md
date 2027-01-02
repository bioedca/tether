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

## Make the narration and the text files

The tool `scripts/video/narrate.py` makes the sound of each step, the captions, the chapters and
the transcript. It needs Python 3.11 or later and no other package.

| Item | Value |
|---|---|
| Service | ElevenLabs, text to speech with the time of each character |
| Model | `eleven_multilingual_v2`. It is not a beta model. |
| Sound | MP3, 44.1 kHz, 128 kbit/s |
| Voice settings | stability 0.5, similarity 0.75, style 0, speaker boost on, speed 1.0 |
| Voice | [Issue #1582](https://github.com/bioedca/tether/issues/1582) selects it. |

The file `scripts/video/narration.toml` holds these settings. It also has a limit for the
characters that one run can send.

### Write the script

The script is the file `script.md` in the folder of the sources of the video. The folder
`docs/videos/sources/sample/` has an example.

1. Write the title of the video after one `#`.
2. Write a note for the reviewer below the title, if you need one. The voice does not read it.
3. Write one `##` heading for each step. Use the titles of the step list, in the same order.
4. Write the words of the step below its heading, in plain sentences. Use no Markdown marks there.

Run this command to read the captions before the merge. It sends nothing and it needs no key:

```sh
python scripts/video/narrate.py captions <video> --out <a temporary folder>
```

The times are estimates in this offline mode, and a note in the two WebVTT files says so.

### Make the sound

!!! warning

    Read [The rule for external services](#the-rule-for-external-services) before you send a text.
    A text that you send stays in the history of the service.

In these commands, `<recordings>` is the folder for the recordings.

1. Merge the script, and get the current `main` on the recording machine.
2. Count the characters. This command sends nothing to ElevenLabs:

    ```sh
    python scripts/video/narrate.py speak <video> --sounds <recordings> --dry-run
    ```

3. Run the same command without `--dry-run`. It reads the key from the environment variable
   `ELEVENLABS_API_KEY`.

The tool compares the script and the dictionary with `main` on GitHub. It stops if one of them is
different. It sends a step again only after a change of its text, its voice or its pronunciation.

### Make the captions, the chapters and the transcript

Do this after the render, because the render writes the start of each step to `starts.json`:

```sh
python scripts/video/narrate.py captions <video> --sounds <recordings>
```

The command writes `captions.vtt`, `chapters.vtt` and `transcript.md` to `docs/videos/<video>/`.

### Add a term to the dictionary

The file `docs/videos/sources/pronunciation.toml` tells the voice how to say a term.

1. Add one line to the file. Write the term, and then the words that the voice says for it. For
   example: `TIRF = "turf"`.
2. Put the term in quotation marks if it has a character other than a letter or a digit. For
   example: `"Deep-LASI"`.
3. Add a line for each other form in a script, such as the plural. The service compares complete
   words, and it compares capital letters.
4. Merge the change before you make the sound.

To hear a term, send one sentence of a merged page that has it:

```sh
python scripts/video/narrate.py sample --page <page> --text "<sentence>" --voice <voice id> \
  --sounds <recordings>
```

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
