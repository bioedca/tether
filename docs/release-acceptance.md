---
description: "For maintainers: the checklist that a person does on a clean Windows, macOS and Linux machine with the published installers, before a stable release."
---

# Release acceptance checklist

**Who this page is for.** The person who tests a release candidate on clean machines before a
stable release. It assumes that you can install a program and type a command. You need write
access to `bioedca/tether` only to file a snag with its labels.

**Checklist version: 1.** A change of a step or of its pass result raises this number.

Do the whole checklist on one Windows, one macOS and one Linux machine. An AI tool cannot do a run.
[Issue #197](https://github.com/bioedca/tether/issues/197) is the first pass.
[Issue #170](https://github.com/bioedca/tether/issues/170) is the second pass, on the same machines.

## Before you start

> **Use a machine that never had a Tether development environment.** An old `PATH` entry or an old
> `TETHER_SIDECAR_PYTHON` variable can hide a defect.

1. Choose the candidate on the [Releases page](https://github.com/bioedca/tether/releases). Do not
   use an installer that you built.
2. Make the second movie on another computer. Use the script of
   [the reproducibility page](reproducibility.md), with a different file name:

    ```console
    python make_tutorial_movie.py --reproducibility-movie checklist.tif
    ```

3. Copy `checklist.tif` to the test machine. Keep the name, because Tether reads the condition of
   the movie from it.
4. Copy the [record table](#record-of-a-run) into a comment on the issue of the pass.

A pass result quotes the start of a message, and more text can follow it. If a result differs from
its pass result, the step fails. Open an issue for the snag, and write its number in the record. Then
continue with the next step, if you can.

## 1. Download the installer and check it

1. Download the installer of your system and its checksum file from the candidate.
2. Compare the checksum, as [step 2 of Install Tether](install.md#2-check-the-download) tells you.
3. Do the attestation check of the same step, with the file name, the tag and the commit of the
   candidate. The section [Update Tether](install.md#update-tether) tells you how to get the commit.
   You can do this check on another computer, on a file with the same SHA-256.

**Pass:** the checksum agrees, and `gh` reports that the verification succeeded.

## 2. Install

1. Install as [step 3 of Install Tether](install.md#3-run-the-installer) tells you. Use no other
   source of help.
2. On one machine, do the adversarial case. Install into a folder whose path holds both a space and
   an apostrophe, for example `C:\Users\O'Brien lab\Tether`.

**Pass:** the installer ends with no error, and the warnings are those that the install guide shows.
In the adversarial case, steps 3 to 8 also pass from that folder.

The installers are built to refuse a folder with a space until
[#2742](https://github.com/bioedca/tether/issues/2742) is decided. If yours refuses it, the case
fails. Record it with that number. Then install into a folder with an apostrophe and no space, and
continue.

## 3. Start Tether

1. Start **Tether** from the Start menu, from Launchpad or from the applications menu.
2. Look at the window before you open anything. If Tether opens or names the project of an earlier
   run, clear **File → Reopen last project at start**. Then start Tether again.
3. Close Tether, restart the computer, and start Tether from the same place.
4. Put the launcher folder on your `PATH`, as
   [the install guide](install.md#optional-put-the-launcher-folder-on-your-path) tells you. Open a
   new terminal, and run `tether --version`.

**Pass:** the window opens both times, and no terminal window shows. The status bar reads
`Ready — no project is open`. No trace shows, and **File → Open project…** is available. The
command prints the version of the candidate.

## 4. Open the sample data

1. If your documents folder holds the folder `Tether sample` of an earlier run, rename that folder.
   Tether would open the old copy of the movie and ask nothing.
2. Choose **Help → Open sample data**.
3. Click **Copy and open**.

**Pass:** **Prepare** shows `tutorial_movie.tif`, with 24 frames. The status bar starts with
`Open sample data: copied to`.

## 5. Extract, and add a second movie

Use no terminal in this step.

1. In **Condition**, type `checklist`. Click **Preview**.
2. Click **Extract…**, and save the project as `tutorial.tether` in the folder of the movie.
3. Click **Open in Curate**.
4. Go back to **Prepare**. Make sure that **Add to the open project** is selected.
5. Click **Queue**, then **Add movies…**, and choose `checklist.tif`.
6. Clear **Idealize the corrected project**, because step 6 does the fit.
7. Click **Start the queue**.

**Pass:** the window shows messages that start with these words, in this order:

- `Preview of tutorial_movie.tif completed`
- `Extracted 3 molecule(s) into tutorial.tether`
- `Extraction queue finished: 1 of 1 movie(s) in tutorial.tether`
- `Opened tutorial.tether — 19 molecule(s)`

## 6. Curate across the two movies

1. In **Curate and correct**, choose **Process → Review factors**.
2. On the page **Bleedthrough**, select the row of the condition. In **Reference**, type
   `acceptance run`, and click **Confirm factor**.
3. On the page **Gamma**, click **Approve**.
4. On the **Corrected review** panel, click **Apply version**.
5. Select **Corrected E** above the traces.
6. Select `mol-1` in the list, then `mol-4`.
7. In the **Movie** panel, click inside the ring of another donor spot.
8. Reject `mol-0` with Backspace. Accept `mol-1` and `mol-2` with Space.
9. Choose **Process → Idealize project…**, and click **Run**. Do not activate conda first.

**Pass:**

- The estimate of α is near 0.08, and the estimate of γ is near 1.
- The status bar shows a message that starts with `Correction version 1 applied to 19 molecules`.
- The axis of the FRET plot reads `corrected E`, for a molecule of each movie.
- Each selection in the list moves the camera to the spot of that molecule. For `mol-4`, the movie
  changes to `checklist.tif`.
- The click on a spot selects its molecule and shows its trace.
- After the fit, the status bar shows a message that starts with
  `Idealized the project with consensus VB-HMM: 2 states, 2 molecules fitted`.

## 7. Plot two selections and export the figure

1. Open **Analyze**, and keep the plot **FRET-efficiency histogram**.
2. Choose **Add selection → By source file**, and add `tutorial_movie.tif`. Do the same for
   `checklist.tif`.
3. Select **All molecules** in **Layers**, and click **Remove**.
4. Click **Export figure…**, and save `acceptance` in the folder `Tether sample`.
5. Open `acceptance.pdf` in a PDF viewer.

**Pass:** the plot and the PDF show the same two series, with N = 2 and N = 16. The result
message starts with `Exported the figure to acceptance.pdf`.

## 8. Uninstall

1. Close Tether.
2. Uninstall as [the install guide](install.md#uninstall) tells you for your system.

**Pass:** the install folder and the menu entry of Tether are gone. The folder `Tether sample` still
holds the project, the movie and the figure.

## The seven boxes of issue #197

The table holds the boxes with their words unchanged. A box passes when its steps pass on the system
that the box names. Since these words were written, the launchers moved from `<prefix>/bin` to
`<prefix>/launchers`, and macOS got `Tether.app`. So use the paths of the install guide.

| Box | Words of the issue | Steps |
|---|---|---|
| 1 | **Windows** — Start Menu entry appears, opens the shell with **no terminal window flash**, and survives a reboot. | Steps 2 and 3 |
| 2 | **macOS** — `.pkg` installs; `<prefix>/bin/tether-gui` opens the shell. There is **no icon on macOS yet** (a proper `.app` bundle is separate work, ADR-0051, tracked in #663) — confirm the documented path is what the install guide should say. If #663 has merged into the candidate, also check that `Tether.app` starts from Launchpad. | Steps 2 and 3 |
| 3 | **Linux** — the app appears in the applications menu and launches from it. | Steps 2 and 3 |
| 4 | **All three** — the shell opens **empty**, with `File → Open project…` reachable. If any synthetic demo traces appear, a launcher is wired to `tether.gui.shell.launch` and that is a release blocker. | Step 3 |
| 5 | **All three** — after adding `<prefix>/bin` to `PATH` as documented, `tether --version` works in a **fresh** shell. | Step 3 |
| 6 | **One machine, adversarial path** — install into a prefix containing **both a space and an apostrophe** (e.g. `C:\Users\O'Brien lab\Tether`). This is the case CI structurally cannot cover, and it is where the two review findings lived. | Step 2 |
| 7 | **One machine** — open a project and run one-click idealize **without activating conda**, to confirm the `sys.prefix`-relative sidecar fallback resolves (the `activate.d` hook does not run on a shortcut launch). | Step 6 |

## Record of a run

Fill in one table for each machine. Write `pass` or `fail` for each step, and the issue number of
each snag.

| Item | Value |
|---|---|
| Date and person | |
| Machine | |
| Operating system and version | |
| Release tag | |
| Installer asset | |
| SHA-256 of the installer | |
| Checklist version | 1 |
| Install folder and command | |
| Warnings that the system showed | |

| Step | Pass or fail | Snags |
|---|---|---|
| 1. Download and check | | |
| 2. Install | | |
| 2. Adversarial case, on one machine | | |
| 3. Start | | |
| 4. Sample data | | |
| 5. Extract and add | | |
| 6. Curate | | |
| 7. Plot and export | | |
| 8. Uninstall | | |
