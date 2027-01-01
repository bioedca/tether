---
description: "Make a Tether project from the files of a Deep-LASI analysis, in the application, without extracting the traces again."
---

# Import a Deep-LASI data set

## Who this page is for

You analyzed movies in Deep-LASI, and you use the desktop application of Tether. You want to
continue that analysis in Tether without extracting the traces again. The page assumes that you
can find the files that Deep-LASI saved and exported.

[Legacy Deep-LASI import](../io/legacy-import.md) is the reference of this guide. It tells you
what Tether reads from each file. To import from a script, use
[`tether deeplasi-import`](../cli.md#tether-deeplasi-import).

## Before you start

- The files of each acquisition. An acquisition is one movie and the files that Deep-LASI made
  from it. Put them in one folder, or in the sub-folders of one folder.
- The file names that Deep-LASI gave. Tether puts the files of one acquisition together by their
  names.
- One file of each type for each acquisition. If there are two, Tether uses the first by name,
  and the plan says so.
- A folder for the new project.

Check that each movie is the movie of its `.mat`. Tether compares their names and their numbers
of frames. It does not compare the movie with the movie name inside the `.mat`.

### The files that give a project with its movie

An acquisition needs these two files:

- The movie, a `.tif` or `.tiff` file.
- The export `DeepLASI_MAT_export_….mat`. It holds the traces and the coordinates of each
  molecule.

These files are optional:

- The `.tdat` file adds its correction factors. It can also give the coordinates.
- An SMD file of tMAVEN (`.hdf5` or `.h5`) tells Tether which molecules you selected there.

### The files that give an analysis-only project

Without the movie or the `.mat`, Tether can still import the traces from one of these files:

- The text export, whose name ends in `-donc-accc-w.txt`.
- An SMD file of tMAVEN. Another file of the same acquisition must be beside it. Tether does not
  find an SMD file that is alone.

You can curate, idealize and plot the traces of an analysis-only project. It has no coordinates
and no movie, so you cannot do these things:

- See the movie, or the spot of a molecule.
- Add a movie to the project.
- Export a subset project.
- Get times in seconds or rates in s⁻¹. They stay in frames and per frame.

To get a project with its movie later, import the acquisition again with its movie and its `.mat`.

### The files that are not enough

Tether lists such an acquisition, but it cannot import it:

- A `.tdat` with no other file, or with only its movie. Tether reads no traces from a `.tdat`.
- A `.mat` with no movie and no text export.
- A movie alone.

Export the missing file from Deep-LASI. If you have the movie but no export, extract its traces as
[Extract traces from a dual-view movie](extract-traces.md) tells you.

## 1. Choose the folder

1. Open the **Prepare** section.
2. Select **Import → Deep-LASI bundle…**. The dialog **Deep-LASI re-analysis** opens.
   **File → Import existing analysis…** opens the same dialog from each section.
3. Select **Browse…** and choose the folder of the files. You can also type its path.
4. If the files are in sub-folders, select **Search sub-folders**.
5. Select **Scan folder**. Tether reads the file names and not the files.
6. Read the line below the button, for example
   `Discovered 2 acquisition(s). Continue to review the import plan.`
7. Select **Next**.

If the line starts with `No Deep-LASI acquisitions found in that folder.`, check the folder and its
file types. An SMD file or a `.tmap` map alone is not an acquisition.

## 2. Check the plan

The table has one row for each acquisition. Nothing is written yet.

1. Read the **Mode** of each row:
    - **Reconstruct (round-trip)** makes a project with its movie.
    - **Analysis-only** imports the traces alone.
    - **Skip** leaves the acquisition out.
2. Read the **Notes** of each row. They give the reason for the mode and name a missing file. Hold
   the mouse over a note to read all of it.
3. If a row offers two sources in **Coordinates**, keep `tdat`. To use the coordinates of the
   export, choose `mat`.
4. To leave out an acquisition, set its **Mode** to **Skip**.

You can choose only a mode that the files allow. For another mode, the dialog goes back to the
mode before and gives the reason.

## 3. Write the project

1. Beside **Write projects to:**, select **Browse…** and choose a folder.
2. Choose how Tether writes the acquisitions:
    - **One project for all acquisitions** puts each acquisition with its movie into one project.
      This is the default.
    - **One project per acquisition** writes a project for each row.
3. Check the file name. For one project, it is in the field beside the choice. For a project of
   its own, it is in the **Output name** of the row.
4. Keep **Detect photobleaching on import** selected. Tether then finds the bleach frames and sets
   the analysis window of each molecule that has a movie.
5. Read the lines above the buttons. If **Run** is off, they say why.
6. Select **Run**. The window does not answer while Tether imports the files.

An analysis-only acquisition always gets a project of its own.

The import writes only new files. It does not add to a project that exists, and it does not
replace one. Choose another name or another folder when the file is there.

## 4. Check the result

1. Read the first line, for example `Imported 2 of 2 acquisition(s)`.
2. Read the **Result** of each row:
    - `Imported · coords=mat` names the file that gave the coordinates.
    - A result that starts with `Failed` gives the reason. Tether writes nothing for that row.
3. Read the **Notes** of each row. If one starts with `requested .tdat coordinates span`, the
   `.tdat` holds more or fewer molecules than the `.mat`. Tether then used the coordinates of the
   `.mat`.
4. Select **Close**.

If Tether wrote one project, it opens that project. If it wrote more, the status bar names them.
Open one with **File → Open project…**.

## 5. Continue with the project

1. Select **Curate and correct**. A project with its movie opens in **Prepare**. The window then
   asks you to extract each movie with a map. Do not do that: the project already holds its
   traces.
2. Look at some traces, and check the number of molecules. Each molecule is undecided, also when
   you imported an SMD file.
3. Accept or reject the molecules, as [Curate traces](curate-traces.md) tells you.
4. If the movie file holds no frame time, give it. See
   [Repair an open project](import-movies.md#5-repair-an-open-project).
5. Review the correction factors before you use them. See
   [Correct for leakage and gamma](apply-corrections.md). Tether shows apparent E until you approve
   a correction.

In a project with its movie, the **Movie** box shows the movie with the note
`(spot positions not recorded)`. The project does not record where each channel is in the frame.
So the movie has no rings round the molecules, and **Jump to movie spot** is not available. The
image on the **Overlap** dock stays black.

The correction factors come from the `.tdat`. Tether and Deep-LASI use opposite names for two of
them. [Correction-factor remap](../io/legacy-import.md#correction-factor-remap) gives the names.
Without a `.tdat`, or when its γ is not above zero, the project has no factors.

## Next

- [Curate traces](curate-traces.md): decide which molecules go into the analysis.
- [Idealize traces into FRET states](idealize.md): fit the states of each trace.
- [Export results](export-results.md): write the traces back for Deep-LASI.
- [The spot and overlap views are unavailable](../troubleshooting.md#the-spot-and-overlap-views-are-unavailable):
  the message of an analysis-only project.
