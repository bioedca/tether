---
description: "Hand the traces of a Tether project to the standalone tMAVEN window, edit them by hand, and bring the categories, windows and model back."
---

# Standalone-tMAVEN hand-off

**Who this page is for.** You want to edit the traces of a Tether project by hand in the
standalone [tMAVEN](https://github.com/GonzalezBiophysicsLab/tmaven) window. You then want to
bring the result back into the project. This page assumes you have used tMAVEN. It also assumes you
have a `.tether` project with extracted molecules.

Tether writes an [SMD](../glossary.md#smd) file, which tMAVEN opens directly. You can bring back
three things:

- the category of each molecule,
- the analysis window of each molecule,
- a model that you fitted in tMAVEN.

Nothing changes in the project until you accept it.

You do not need this page to fit the whole project in Tether.
[Idealize traces into FRET states](../how-to/idealize.md) tells you how to do that.

## 1. Make the file for tMAVEN

1. Open the project in Tether.
2. Go to the **Curate and correct** section.
3. Choose **Process → Hand to tMAVEN…**.
4. Choose a folder and give a name, for example `handoff.hdf5`.
5. Save. The status bar reads, for example, `Handed off 3 molecule(s) to handoff.hdf5`.

The file holds every molecule of the project, the rejected ones too. It holds their
background-subtracted intensities, their analysis windows and their categories.

## 2. Get tMAVEN ready

tMAVEN runs in an environment of its own, the [sidecar](../glossary.md#sidecar).

- **You installed Tether with an installer.** The sidecar is already there. Go to
  [section 3](#3-open-the-file-and-edit-it-in-tmaven).
- **You run Tether from a source checkout.** Do the guided setup below once.

### Guided sidecar setup

`scripts/setup_sidecar.py` builds the sidecar from a source checkout with one command. You need
to know how to run a Python script in a terminal.

You need a fresh checkout and a conda front-end on `PATH`. The front-end can be
[`micromamba`](https://mamba.readthedocs.io/), `mamba`, or `conda` with
[`conda-lock`](https://conda.github.io/conda-lock/).

1. Run the script in the root folder of the checkout:

    ```bash
    python scripts/setup_sidecar.py
    ```

2. Wait for the line that points Tether at the sidecar. For example:

    ```text
    Sidecar env is ready. Point Tether at it with:
      export TETHER_SIDECAR_PYTHON="/path/to/envs/tether-sidecar/bin/python"
    ```

3. Run the line that it prints. On Windows, the script prints the PowerShell form
   (`$env:TETHER_SIDECAR_PYTHON = "..."`).

The line works in that terminal only, until you close it. Start Tether and tMAVEN from there.

The application and the headless driver both read `TETHER_SIDECAR_PYTHON`. An installer sets it
for you ([Packaging & installers](../packaging.md)).

The script runs three phases:

1. **Create** the environment from `sidecar/conda-lock.yml`.
2. **Install** an older setuptools, and then tMAVEN.
3. **Probe** the result. The probe imports and instantiates `maven_class`, with no fit.

The older setuptools goes into the sidecar only, because tMAVEN imports the legacy
`pkg_resources`. Tether's own environment does not import it.

These options change what the script does:

| Option | Effect |
|---|---|
| `--python PATH` | Use an existing interpreter as the sidecar; skip env creation. |
| `--conda-exe EXE` | Force a specific conda front-end (default: first of micromamba/mamba/conda). |
| `--env-name NAME` | Name of the created env (default `tether-sidecar`). |
| `--lock-file PATH` | conda-lock file to build the env from (default `sidecar/conda-lock.yml`). |
| `--tmaven-spec SPEC` | pip spec for tMAVEN (default `$TMAVEN_SPEC` or the pinned commit). |
| `--with-pytest` | Also install `pytest` (needed to run the live sidecar test suite). |
| `--skip-install` | Assume tMAVEN is already installed; only create the env / probe. |
| `--no-probe` | Skip the liveness probe. |
| `--dry-run` | Print every command without running it. |

## 3. Open the file and edit it in tMAVEN

1. Open a terminal.
2. Start tMAVEN with the Python of the sidecar. The installer commands use the default install
   folder:

    | Your Tether | Command |
    |---|---|
    | Installer, Linux | `~/tether/envs/sidecar/bin/python -m tmaven` |
    | Installer, macOS | `~/Tether/envs/sidecar/bin/python -m tmaven` |
    | Installer, Windows PowerShell | `& "$env:USERPROFILE\Tether\envs\sidecar\python.exe" -m tmaven` |
    | Source checkout, Linux or macOS | `"$TETHER_SIDECAR_PYTHON" -m tmaven` |
    | Source checkout, Windows PowerShell | `& $env:TETHER_SIDECAR_PYTHON -m tmaven` |

3. In the tMAVEN window, choose **File → Load → SMD**.
4. Choose the file that Tether wrote. The traces show in the window.
5. Edit the traces. To change the class of the trace on the screen, press a number key, **0** to
   **9**. [Categories and tMAVEN classes](#categories-and-tmaven-classes) tells what each class
   means in Tether.
6. To fit a model, choose one under **Modeling → Models**, and click **Run**.

## 4. Save the result

1. In tMAVEN, choose **File → Export → Save (SMD)**.
2. Give the file a new name that ends in `.hdf5`, for example `returned.hdf5`.
3. tMAVEN asks for the name of the SMD group. Keep `dataset`, because Tether reads that group
   only.
4. If you fitted a model, choose **Modeling → Export Active**. Save it in a second file, for
   example `result.hdf5`.

## 5. Bring the result back into Tether

1. Open the same project in Tether.
2. In the **Curate and correct** section, choose **Process → Import return leg…**.
3. Choose the SMD file that tMAVEN saved.
4. Choose the model file in the second dialog. If you have no model file, click **Cancel**.
5. The **Reconcile tMAVEN return leg** window lists each molecule that changed. Read each change
   of an analysis window and of a class. Scroll the table to the right to see them all.
6. Select **Accept** beside each change that you want. **Select all applicable** selects them
   all, with the model.
7. To bring the model in, select **Import idealization**.
8. Click **OK**. The status bar says what Tether wrote. **Cancel** writes nothing.

Tether matches each returning trace to its molecule by its intensities, not by its row in the
file. A trace that matches no molecule is reported and not imported.

Tether stores the model as a new idealization with the name `tmaven-import`. If the project
already holds a different model of that name, Tether refuses the import and writes nothing. Then
use [`tether return-leg`](../cli.md#tether-return-leg) with a new name in `--model-name`.

A new analysis window makes each idealization of that molecule stale. This includes a model that
you import in the same step.

The commands [`tether hand-off`](../cli.md#tether-hand-off) and
[`tether return-leg`](../cli.md#tether-return-leg) do sections 1 and 5 in a terminal.

## Categories and tMAVEN classes

tMAVEN keeps one whole-number class for each trace. Tether keeps a category name. The
hand-off translates between them through the category list of each molecule's condition:

| tMAVEN class | Tether category |
|---|---|
| `0` | no category |
| `1` | the first category in the condition's list (hotkey **1**) |
| `2` | the second category (hotkey **2**), and so on |

Each molecule's category goes out as its class. An SMD you bring back unchanged shows no
class change.

If you change a class in tMAVEN, **Import return leg…** shows the category it names. Nothing
is written until you accept it.

A class that no category has is shown but cannot be accepted, and Tether never guesses a name
for it. Add the category to the list first.

The translation follows the list's current order. Reordering or removing categories while an
SMD is out changes what its classes mean. Check the proposed categories before you accept.
A category that left the list goes out as class `0`. A `0` coming back leaves it alone.

## Why tMAVEN has a separate environment

Tether [idealizes](../pipeline.md#idealize) traces by driving tMAVEN
([vbFRET / consensus VB-HMM / ebFRET](../glossary.md#vbfret-ebfret-consensus-vb-hmm)).
The tMAVEN application pins `numpy<2` and PyQt5. Tether's own window uses PySide6 and a current
NumPy. So tMAVEN runs in an **isolated sidecar environment**. That is a separate interpreter that
never shares a process with Tether's own window.

Two ways to reach tMAVEN share that sidecar:

- The **headless driver** (`tether.idealize.run_vbfret`). The application's project fit, the
  `tether idealize` command and batch runs use it.
- The **standalone hand-off** of this page.

ADR-0004 and ADR-0006 record why the sidecar is a separate environment.

## For contributors

This section is for people who change or check the hand-off in a source checkout. It records
the setuptools pin and the two checks of the hand-off.

### The setuptools pin of the sidecar

`scripts/setup_sidecar.py` encodes two things that are easy to get wrong by hand. Both live
**outside** the committed `sidecar/conda-lock.yml`:

1. **tMAVEN itself.** It is the GPL reference app, driven over IPC. The script installs it from
   a pinned git commit. It is not a conda-lock dependency.
2. **The setuptools compatibility wheel.** The tMAVEN app imports the legacy `pkg_resources`
   API at runtime without declaring it.

The setuptools project deprecated that API by 80.9.0. It still shipped the API through 81.0.0. It
**removed the API in 82.0.0**. But `sidecar/conda-lock.yml` resolves 82.0.1 on every platform,
past the removal. Without the pin, an installed app builds its sidecar env with no error. It
then fails at the *first* idealization.

The exact version and its SHA-256 live in **`packaging/setuptools-compatibility.txt`**,
which is the single source. The file itself names its consumers rather than counting them.
They are `packaging.yml`, `release.yml`, `scripts/setup_sidecar.py` and the local build
recipe in `packaging/README.md`. A contract test enforces that list, so nothing restates the
version anywhere else.

The download is hash-enforced (`pip --require-hashes`). So the tagged
commit alone determines what shipped. Before this, three OS runners resolved
`setuptools<81` independently. A rebuild of the same tag could then bundle a different
build.

The install is two `pip` commands rather than one. The reason is that the hash-checking mode of
pip is all-or-nothing. The tMAVEN spec is a git URL with no hash to give.

**This is a runtime-only compatibility exception, not a dependency.** It goes into the
*isolated* sidecar env and never into the base app env. Its only purpose is to resolve the
undeclared import of an unmaintained upstream. A release older than the ecosystem default
keeps a deprecated API alive in one interpreter. That is a knowing trade. It is recorded
rather than hidden, and it is not waived from dependency auditing.

**Removal trigger:** when tMAVEN no longer imports `pkg_resources`, delete the file and
every consumer named in it. Nothing else changes. The sidecar lock already resolves a
current setuptools on its own.

### The two checks

Two checks confirm that an exported SMD "opens in standalone tMAVEN with coordinate metadata
intact". A **scripted** assertion runs in CI and locally. A human does a **manual** GUI leg
once per OS. ADR-0010 records that manual check.

### Scripted open-check

`tether.idealize.check_smd_opens(path)` launches the sidecar interpreter. It loads the SMD
with **tMAVEN's own loader**, `maven.io.load_smdtmaven_hdf5`. That is the exact code path
behind the *File → Load SMD* menu of the standalone GUI. The check then reports three things:
the molecule/frame counts, the analysis windows that tMAVEN read back, and a raw-intensity
checksum. If tMAVEN loads the SMD, the GUI opens it.

Tether's own coordinates go along in a `tether/` **superset group**. They are the
donor/acceptor pixel positions and the molecule identities. The tMAVEN loader ignores the
group on load and drops it on save. That is the documented gap (ADR-0002) that the return-leg intensity
matcher closes. `check_smd_opens` confirms that the standard SMD the GUI reads is complete. A
separate assertion with `tether.idealize.read_smd` confirms that the superset survives in the
same file.

The live assertion is the `@pytest.mark.sidecar` suite [`tests/test_handoff_sidecar.py`](https://github.com/bioedca/tether/blob/main/tests/test_handoff_sidecar.py).

The ordinary CI matrix has no sidecar env, so it deselects this suite. The suite runs in the
[`sidecar`](https://github.com/bioedca/tether/actions/workflows/sidecar.yml) workflow. That
workflow provisions the isolated env **via `scripts/setup_sidecar.py`**. So every live run also
exercises the guided setup script. To run the suite locally, first set up the sidecar. Then
run:

```bash
export TETHER_SIDECAR_PYTHON="/path/to/sidecar/python"
pytest -m sidecar tests/test_handoff_sidecar.py
```

A second sidecar test is
[`tests/test_tmaven_gui_sidecar.py`](https://github.com/bioedca/tether/blob/main/tests/test_tmaven_gui_sidecar.py).
It builds tMAVEN's main window on the offscreen Qt platform, the way `python -m tmaven` does.
It then runs the first plot draw. The test exists because headless tests never draw.

The sidecar lock once resolved `matplotlib-base` 3.11, which breaks the canvas that tMAVEN draws
on. The main window then crashed at startup, while every other check stayed green (#566). The
lock now bounds `matplotlib-base` below 3.11. This test fails if a GUI-breaking dependency
comes back.

### Manual GUI leg

The scripted checks drive tMAVEN's loader and build its main window offscreen. But nobody
looks at the result. Once per operating system, a human confirms that the file opens in the
actual GUI:

1. Set up the sidecar with `scripts/setup_sidecar.py`
   ([Guided sidecar setup](#guided-sidecar-setup)).
2. Note the interpreter that it prints.
3. Make a Tether-exported SMD. Use the **Hand to tMAVEN** action of the app, or
   `tether.idealize.write_smd(...)`, which is the same writer that the app uses.
4. Launch the standalone tMAVEN GUI from the sidecar env
   ([Open the file and edit it in tMAVEN](#3-open-the-file-and-edit-it-in-tmaven)).
5. Choose **File → Load → SMD**.
6. Choose the exported `.hdf5`.
7. Confirm that the traces load with the expected molecule count and per-trace analysis
   windows.
8. Record the result in the
   [cross-OS result record](../maintainers/standalone-tmaven-cross-os-record.md), a maintainer
   page that keeps one row per operating system.
