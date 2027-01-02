<!--
SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
SPDX-License-Identifier: GPL-3.0-or-later
-->

# 0184 — The demo videos are recorded from merged scripts on the maintainer's machines

- **Status:** accepted
- **Date:** 2027-01-02
- **Deciders:** bioedca. #1576 records his interview of 2026-11-27 and 2026-11-28 and his Decision Desk
  answers of 2027-01-01. He accepts this record on its own desk card before the merge.
- **PRD anchor:** §4.1 (technology stack, the pinned docs toolchain), §12.7 (the docs deploy)
- **Milestone:** M10 - Docs & community
- **Issue:** [#1576](https://github.com/bioedca/tether/issues/1576)

## Context and problem statement

The documentation site has no video. The maintainer wants short demo videos in the guides of
"Using Tether". Each video shows one task in the real application window.

The videos add three things to the project: an external voice service, a new kind of large file,
and tools that are in no dependency lock. Each later video issue needs the same answers. How does
the project make, store, show and update the videos, and which facts limit that?

## Decision drivers

- Each page of the site asks no different host for a file
  ([ADR-0161](0161-zensical-builds-the-documentation-site.md), contract item 5).
- No uncommitted text and no laboratory data goes to an external service (`AGENTS.md`).
- A picture shows nothing private of the maintainer's machines.
- A video can become stale. A second recording must be possible from files in the repository.
- The videos do not block the `v1.0.0` tag.

## Considered options

- **The recording machine: the Mac mini or izel.** izel is a Linux laptop of the maintainer. On
  2027-01-01 it had too little free memory to start a run. It also had no recorder that is known to
  record a private session.
- **The render: on the recording machine or in a cloud session.** A cloud render needs each raw
  recording to leave the machine.
- **The recording: an agent with a step list, or a person with OBS.** A person must do the
  same steps again by hand for each color scheme and for each stale video.
- **The place of the files: the docs site or a video host.** A video host breaks the first driver.

## Decision outcome

The project records each video from a merged script and a merged step list, on a machine of the
maintainer. Hyperframes and FFmpeg make the final files there. The page
[Making the demo videos](../maintainers/demo-videos.md) gives the procedure.

### The decisions

The decisions are the maintainer's. The reasons are the reasons of this record.

| Topic | Decision | Reason |
|---|---|---|
| Purpose | The videos show the complete application window, each section, in the order of the work of a usual user. | A reader finds the same controls in the same place in the application. |
| Reader | A scientist who knows smFRET and does not write code. | The guides of "Using Tether" have the same reader. |
| Place | Only in the guides of "Using Tether". Each video is at the start of its task. The top of a guide lists its videos. One overview video is on the home page. | The video and the written steps of a task stay together. |
| Length | 2 to 4 minutes and one task. The video shows the usual path first, then each option. | A reader can find one task, and one change makes only one short video stale. |
| Topics | The four sections: Prepare, Curate and correct, Analyze, Deposit. Also: install and first start, import from other tools, settings and updates, command line and batch. | These are the tasks of the guides. |
| Data | A synthetic demo dataset that a script of the repository makes. The first video uses the tutorial movie. No laboratory data, with [one exception](#the-one-exception-for-the-data). | Anyone can make the same data, and no unpublished result is in a picture. |
| Narration | English. It gives the steps and the reason for each step. The content comes from the pages of the site. | The site is in English only. A video then says nothing that the pages do not say. |
| Voice | An ElevenLabs voice, with a pronunciation dictionary. The maintainer selects the voice from three samples. | One sentence can be made again in the same voice. The dictionary gives terms such as "smFRET" one pronunciation. |
| Recording | An agent records the application on the recording machine, from a written step list. OBS is only a fallback. | The same list gives the light file, the dark file and a later recording. |
| Recording machine | The Mac mini, with a build of `main` at a named commit. The video of the tMAVEN hand-off is the one exception. It is recorded on izel, with the tMAVEN environment that is already there and with no change of it. | The Mac mini has the memory and the tools. The pages describe `main`. Only izel has tMAVEN. |
| Recorders | FFmpeg on the Mac mini and wf-recorder on izel. See [The two recorders](#the-two-recorders). | Each one records from a command, with no click of a person. |
| Edit | Hyperframes makes the cards, the step titles, the transitions and the zooms. It comes from its npm package, at one exact version. It renders on the recording machine only. | The edit is text in the repository. No recording goes to a render service. |
| Export | FFmpeg, 1920 x 1080 pixels, 30 frames per second. | Each video has one size and one check. |
| Color schemes | Each video has a light file and a dark file. | The site and the application have the two schemes. |
| Cards | The title card shows the small lockup, the section, the title, the Tether version and "Synthetic demo data". The title card of the Deep-LASI video also gives the citation and the license of its public traces. The closing card shows the next video, the citation and the license. No music. | A copy of the file outside the site still says what it shows and how to cite it. |
| Text in the picture | Step titles at the top left, and key terms. No other text is in the picture. | The captions need the bottom of the picture. |
| Captions | A WebVTT file with the full narration, a WebVTT chapters file with one chapter for each step, and a transcript. | A reader can use the video with no sound, and can go to one step. |
| Storage | The final files are on the docs site. The raw recordings and the sound are in Git LFS. The first video measures the sizes, then the maintainer decides again (#1585). Until then, all of these files stay in the folder for the recordings, up to 40 GB. | No size is known today. The facts below show that each of the two places has a limit. |
| Approval | The maintainer approves the script and the step list before narration and recording. The maintainer watches the final video before its merge. The answer on the merge card records it. | A wrong sentence costs less before the recording than after it. |
| Stale videos | A change of a page marks its videos as stale. The site shows a notice. A follow-up issue records the video again on the recording machine. | A page change does not wait for a recording, and the reader knows that the picture is older. |
| License | CC BY 4.0 for the videos, the captions and the transcripts. | A reader can use them in a lesson or a talk, with the citation. |
| Synthetic voice | A line below each video says that the voice is synthetic. The AI-use page names ElevenLabs. | The site says how AI tools make its content. |
| Release | The videos do not block `v1.0.0`. A section is recorded after its milestone closes. | A section that still changes makes its video stale. |
| External services | A script goes to ElevenLabs only after its pull request is merged. No uncommitted text and no laboratory data goes to an external service. One exception: the one test request of #1580 sends the terms of the new pronunciation dictionary before they are merged. | Merged text is public. The terms of the dictionary are public words. |
| Phone | The decisions of #1540 apply: the video stays in view, step buttons, a switch, a sideways layout, captions on. | The [design of the site](../maintainers/site-design.md#videos) records them. |

### The one exception for the data

The video of the Deep-LASI import has two parts:

1. The main part imports a movie and a `.mat` export that a script makes. The video says that these
   files are synthetic and that Deep-LASI did not write them.
2. The second part imports public traces as an analysis-only project. They come from
   [Zenodo record 7561162](https://zenodo.org/records/7561162), license CC BY 4.0. The record holds
   no file that Tether can import, so a script converts the traces to text.

The video shows the citation, the license and a line that says that the traces were converted to
text. CC BY 4.0 asks for these three. The citation is the paper of the data: Wanninger et al.,
*Nat. Commun.* **14**, 6564 (2023),
[doi:10.1038/s41467-023-42272-9](https://doi.org/10.1038/s41467-023-42272-9).

### The two recorders

| | Mac mini | izel |
|---|---|---|
| Recorder | FFmpeg 8.1.1, with its AVFoundation input | wf-recorder 0.6.0 |
| On the machine on 2027-01-01 | Yes | No. The maintainer installs it from the packages of the system before the first recording there. |
| License | LGPL 2.1 or later. A build with x264 is GPL 2 or later. | MIT |
| What it records | A complete screen. The command cuts the picture to the application window before it writes the file. | One output of a private Sway session, which has no other window. |
| Permission | macOS asks a person one time to permit screen recording. It can ask again later. | No system question is known. The install needs the password of the maintainer. |

On macOS, the menus of Tether are in the menu bar of the screen and not in the window. For a
recording, Tether shows its menus and its file dialogs inside its window, as on Linux. So the
picture never has a part of the menu bar, and the recording needs no Accessibility permission. The
picture then differs from the window of a Mac user. The maintainer decided this with #1581.

Two programs that are already on izel are not selected, and neither was tried. GPU Screen Recorder
6.2.0 reads a real monitor through the kernel or asks the desktop portal. Its documentation reports
a delay with the portal on Sway. OBS Studio 33.0.3 stays the fallback.

### Conditions for the voice service

These conditions follow from the facts below. They hold for each request to ElevenLabs.

1. The account has a paid plan when it makes the sound. The free plan gives no commercial license,
   and it asks for the name of the service in the title.
2. The request uses no beta model and no beta service.
3. The data-use setting "Improve the models for everyone" is off before the first request.
4. The maintainer reads the current terms on the website of ElevenLabs before the three voice
   samples of #1582. The session that wrote this record could not open that website.
5. The work on the voice stops if the terms do not permit a public video with the license
   CC BY 4.0. A new record then changes this one.

### Consequences

- Good: each video can be made again from the script, the step list and the data file.
- Good: the recordings and the key of the voice service stay on the recording machine.
- Good: a render makes no request to a different host, as the trial below shows.
- Bad: most videos show macOS only, and the tMAVEN video shows Linux only.
- Bad: a recording uses a machine that live checks of the application also use.
- Bad: the published site has a limit of 1 GB, and each docs version has its own copy of a video.
  With 24 final files and one docs version, an average file can have about 40 MB. #1585 decides
  with the real sizes.
- Bad: the free quota of Git LFS is 10 GiB, and the folder for the recordings can have 40 GB. Each
  workflow that gets all LFS files would also download the recordings.
- Follow-up: the issues under [Implementation issues](#implementation-issues).

## Facts

Each row was read or measured on 2027-01-02, unless it gives a different date. "Context7" is the
documentation service that `AGENTS.md` names. "Search" is a web search that quotes the page.

| Fact | Finding | Source and version |
|---|---|---|
| License of Hyperframes | Apache-2.0. It needs Node.js 22.19 or later, and FFmpeg. | `package.json` and `README.md` of the npm package `hyperframes` 0.10.86. |
| The render is local | "the project stays on your computer" when you render locally. Only `cloud render`, `share` and `publish` upload. In a trial, `hyperframes render` made an H.264 file of 1920 x 1080 pixels at 30 frames per second. Each network connection of the process tree went to `127.0.0.1`. | The FAQ of `heygen-com/hyperframes` through Context7. The trial: version 0.10.86, Node.js 22.24.0, Linux, `strace -f -e trace=connect,sendto`, with the three variables of the next row. |
| Usage reports and update check | `HYPERFRAMES_NO_TELEMETRY=1` or `DO_NOT_TRACK=1` turns off the reports. `HYPERFRAMES_NO_UPDATE_CHECK=1` turns off the update check. | The privacy page of `heygen-com/hyperframes` through Context7, the code of version 0.10.86, and `hyperframes telemetry status`, which printed "disabled". |
| Recorder of the Mac mini | The AVFoundation input of FFmpeg records a screen or a camera on macOS. FFmpeg 8.1.1 is on the machine, with macOS 26.6.2. No recording was tried. | The FFmpeg documentation (`ffmpeg-all`) through Context7. A read-only look at the machine on 2027-01-01. |
| License of FFmpeg | LGPL 2.1 or later. "you must upgrade FFmpeg's license to GPL" to use x264. `ffmpeg -L` prints the license of a build. #1581 records it for the build of the Mac mini. | The same documentation. |
| Permission on macOS | The application that starts the recorder needs the Screen Recording permission. Third-party guides say that macOS asks again about each month. No page of Apple was found that says so. | Search: `prequel.sh` and `lazur.app`, for macOS 26. |
| Recorder of izel | wf-recorder records a compositor that supports `wlr-screencopy-v1` and `xdg-output`, and `-o` selects one output. The license is MIT. izel has Sway 1.12. No recording was tried. | The README of `ammen99/wf-recorder` through Context7. Search: the Arch Linux package page, 0.6.0. A read-only look at the machine on 2027-01-01. |
| GPU Screen Recorder on Sway | A recording of a monitor on Wayland uses a helper with root access. The portal needs no root access, and the documentation reports a delay with it on wlroots and Sway. The case of a private session was not found. | Search: the README of the project, in copies on GitHub and PolyGit. |
| ElevenLabs and a public video | The help page says that a paid plan includes a commercial license, and that the content can be used "commercially, and indefinitely". The terms say that "you retain all rights in and to your Output", except as the terms expressly say. The limit to output "combined with other material" is in the part for sound effects. No clause was found that refuses CC BY 4.0 for speech. The full terms were not read. | The help page "Can I publish the content I generate on the platform?" through Context7. Search: the Terms of Service (Non-EEA), last updated 2026-10-09, and the ElevenCreative Terms. |
| What ElevenLabs does with the text | It can use the data of an account to improve its models. A setting of the account turns that off for new data. The mode that keeps no text is for enterprise customers only, so the service keeps a history of the requests. | The pages "Is my data used to improve ElevenLabs' AI models?" and "Zero Retention Mode" through Context7. |
| Limits of GitHub Pages | A published site "may be no larger than 1 GB". A deployment stops after 10 minutes. The soft limit of the traffic is 100 GB each month. GitHub refuses a file of more than 100 MiB in ordinary Git, and `gh-pages` is ordinary Git. | The pages "GitHub Pages limits" and "About large files on GitHub" through Context7. |
| Size of the site today | The branch `gh-pages` has one version, `dev`, with 32 MB. | The Git tree of the branch through the GitHub API. |
| Quota and cost of Git LFS | 10 GiB of storage and 10 GiB of downloads each month are free on GitHub Free and Pro. More costs 0.07 USD for each GiB of storage and 0.0875 USD for each GiB of download. The owner of the repository pays for each download. With a budget of 0 USD, GitHub stops LFS for the rest of the month. | `git-lfs.md` and `large_files.yml` of `github/docs` through Context7. Search: the pricing calculator of GitHub. |
| LFS in this repository | Six files with 31 MB. Four workflows get all LFS files: `large-fixtures.yml`, `sidecar.yml`, `sidecar-measure.yml` and `sidecar-upstream.yml`. | `git lfs ls-files -s` and the workflows at `main` `0cb8b977`. |
| Copies on `gh-pages` | Each docs version gets its own copy in the published site. Git stores the same bytes one time. Three versions with one file of 3 MB gave a site of 11 MB and a repository of 3.2 MB. A video that changes adds its full size to the history. | A trial with the pinned `mike` 2.2.0+zensical-0.1.0 and Zensical 0.1.4, in a scratch repository. |
| Formats that browsers play | MP4 with H.264 video and AAC sound is supported "by every major browser". WebM with AV1 and Opus is well supported, but not in Safari on older Apple devices. #1581 selects the format. | The MDN video codec guide and audio codec guide through Context7. |

## More information

### Implementation issues

This record lands before the work, as step 5 of "Propose an ADR" in `CONTRIBUTING.md` permits.

- Data: #1577 makes the demo dataset, and #1578 deposits it.
- Tools: #1579 (cards, titles and zooms), #1580 (narration), #1581 (recording and export) and
  #1582 (voice samples).
- The first video: #1583 (script) and #1584 (recording and sizes).
- The site: #1585 (files), #1586 (video block), #1587 (stale notice), #1588 (phone) and #1589
  (AI-use page).
- The other videos: #1590 to #1597. #1598 tracks the videos of the four sections and the overview.

### Related records

- [ADR-0161](0161-zensical-builds-the-documentation-site.md) decides the docs toolchain and the
  rule about different hosts.
- Issue #1540 records the design of the site. Issue #1576 records the interview, the desk answers
  and the trial of the file layout.
