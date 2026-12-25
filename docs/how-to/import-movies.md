---
description: "Add movies on the Import page, pair two camera files, set the channel layout and the frame steps, and repair a project whose movie moved."
---

# Import movies and set their channels

## Who this page is for

You have movies from a dual-view or a two-camera setup, and you use the desktop
application. You want to tell Tether where the donor and the acceptor channel are,
before you extract traces. You can also repair a project whose movie file moved.
The page assumes that you can open the application and choose files in a file dialog.

## Before you start

- The movie files on a disk that this computer can read.
- For a repair, a project that is open writable in the application.

## 1. Add the movies

1. Open the **Prepare** section. The **Import** panel is on the left of the window.
2. Select **Add movies…** and choose one or more movie files.
   Alternatively, drop the files on the **Import** panel.
   While no project is open, **New project from a movie** on the start page does steps 1
   and 2 together.
3. Select a movie in the list.

The details table shows each value of the movie, and where the value came from:

- *from the file*: Tether read the value from the movie file.
- *from you*: you gave the value.
- *unknown*: the file does not record the value.

The table shows the reader, the shape and the pixel type of the file. It also shows the
frame time, the pixel size and the channel names.

If the file does not record the frame time, you can give it before you extract:

1. Double-click the value in the row **Frame time (s)**.
2. Type the frame time in seconds, for example `0.05`, and press Enter.

The origin then reads *from you*. To remove the value, delete the text and press Enter.

With the keyboard, **Tab** goes to the next control of the panel and the arrow keys move inside a
table. Go to the value and press **F2**, or **Return** on macOS, to type it.

A file that no reader opens stays out of
the list. The message at the foot of the panel lists each such file on its own line, with
the reason. The panel scrolls to this message and puts a frame around it.
Select **Details** to see the words of the reader for each file.

### If a movie is not added

Tether reads a movie in place, one frame at a time, and never loads the whole file. For a
TIFF, that needs an uncompressed file that keeps its frames one after another. Some
acquisition programs keep each frame in a separate piece of the file, or compress the
frames. The message then says *Tether cannot read how this file stores its frames*.

To make a copy that Tether reads:

1. In Fiji, select **File > Open** and open the movie.
2. Select **File > Save As > Tiff…** and give the copy a new name.
3. In Tether, add the copy with **Add movies…**.

Fiji saves a stack as an uncompressed TIFF with its frames in one block. The copy holds the
same pixel values as the original file.

**Calibration > Make channel map…** accepts such a file as the bead file. A channel map reads
only a few frames of the bead slide. Tether reads those frames one at a time. Add
movies reads every frame of a movie, so it needs the copy.

## 2. Pair two camera files

Do this step only when the donor and the acceptor are in two files.

1. Select the two movies in the list. The upper movie becomes the donor file.
2. Select **Pair two movies**.
3. To exchange the two files, select **Swap donor and acceptor**.

Tether refuses a pair whose two files differ in frame count, frame time, pixel type or frame
size. The message names each value that differs. Tether does not align two movies in time.
Select **Unpair** to split a pair into two movies again.

## 3. Set the channel layout and the frame steps

1. In **Layout**, choose `side-by-side`, `top-bottom` or `rectangles`.
2. In **Donor**, choose the half that holds the donor channel.
3. For `rectangles`, type each rectangle as `y1, x1, y2, x2`.
4. In **Frame steps**, type the steps that turn the whole frame, for example `rotate 90`.
5. Look at the frame view. The donor and the acceptor trace colors outline the two channels.
6. Select **Apply**.

The frame view shows all of the frame when you select a movie. Its contrast comes from the
frame values. These controls are below the frame view:

- **Fit to view** shows all of the frame again after you zoom or move it.
- **Auto contrast** sets the contrast from the frame on show.
- **Black** and **White** set the contrast. Values at or below **Black** show as black, and
  values at or above **White** show as white.
- The frame slider shows a different frame of the movie. The contrast stays as you set it.
  While Tether reads the frame, the text beside the slider names it, for example *Reading
  frame 4…*.

For a movie pair, each file is one channel, so the page hides **Layout**, **Donor** and the
rectangles. Skip steps 1 to 3. The frame steps and **Apply** stay.

Each change shows on the frame view at once, and the note says *Preview, not applied yet*.
Tether keeps the layout for the movie only after **Apply**. The frame steps run before the
channel split, so the layout reads its positions in the turned frame. A layout that does not
fit the frame is not applied, and the note gives the reason. Two rectangles that overlap are
allowed, with a warning.

Turn the mouse wheel over the frame view to scroll the dock. To zoom the frame view, hold
Ctrl (Command on macOS) and turn the wheel. The first time that you turn the wheel over the
frame view, a hint near it tells you this. The wheel changes a box, such as **Donor**, only
after you click the box or move to it with Tab.

Separate the frame steps with commas. Tether knows four steps:

- `rotate 90`, `rotate 180` or `rotate 270` turns the frame clockwise.
- `flip v`, `flip h` or `flip vh` reverses the rows, the columns, or both.
- `translate 2 -1` moves the frame 2 rows down and 1 column left.
- `crop 1 1 256 256` keeps rows 1 to 256 and columns 1 to 256.

No step resamples a pixel. A move leaves some pixels with no source, so Tether refuses a
`translate` that no later `crop` cuts away. For a 512 x 512 frame, type
`translate 2 -1, crop 3 1 512 511`. A rotate or a flip needs no crop.

## 4. Use the movies

**Save recipe…** and **Use in extraction** are at the bottom of the panel. They stay in view
when you scroll the panel.

- Select **Save recipe…** to write a recipe with one extract step for each applied movie.
  Each project is the movie name with `.tether`, in the folder of the movie. Run the
  recipe as [Run a recipe again with no window](run-a-recipe.md) tells you.
- Select **Use in extraction** to give the selected movie and its layout to the extraction
  page on the right. A frame time that you typed goes with the movie. The line under the
  movie on the extraction page shows it *from you*. **Extract…** records it in the new
  project as *from you, not verified*. Confirm it as step 5 tells you.

A recipe cannot hold a frame time that you typed yet. After the recipe runs, give the frame
time on the project.

A recipe step and the extraction page cannot hold a movie pair yet. The extraction page also
cannot take frame steps yet. For a movie with frame steps, save a recipe.

## 5. Repair an open project

The **Open project** group lists the source files of the project that is open.

To link a moved file again:

1. Select a source whose state is `file missing`.
2. Select **Link again…** and choose the file at its new place. While the file dialog is open,
   the line under the button and the status bar name the source.

Tether reads the whole file and compares its checksum with the checksum that the project
holds. Tether links the file only when the two are equal. A large movie takes some time to
read, and the window stays live while Tether reads it.
When Tether links a movie again, **Curate and correct** lists the movie from its new place at
once. This is also true when **Curate and correct** shows beside the Import dock.
The source stays selected, also when it moves to another row of the list.

The frame-time table names each movie by its file name.

To give a missing frame time:

1. Select a movie whose frame time is `unknown`. With the keyboard, go to its row and press
   **Space**.
2. Type the frame time in seconds and select **Give frame time**.
3. Check the value against the acquisition record of the movie.
4. Select **Confirm frame time**.

After step 2 the origin is *from you, not verified*. After step 4 it is *from you, confirmed*.
A rate in s⁻¹ is only as correct as the frame time behind it.

The trace view shows a seconds axis only for a verified frame time. That is a value from the
file, or a value you confirmed. After step 2 the traces of that movie keep the frame axis.
A new value removes the seconds axis until you confirm it.

After step 4 the **Time axis in seconds** toggle is available at once. You do not open
the project again. The toggle keeps your last choice. When it is checked, the seconds axis
shows. When you cleared it, the frame axis stays until you check it.
