---
description: "Deposit a Tether dataset on Zenodo with the command line, or by hand. Check what a project file reveals, then describe, license and cite the dataset."
---

# Share and deposit a dataset

## Who this page is for

You have finished an analysis in Tether. You want to give the data to a reviewer, a
collaborator or a public repository, so that another person can find it, open it and reuse it.
Journals and funders often ask for this, and the FAIR principles (findable, accessible,
interoperable, reusable) are the usual checklist. This page assumes that you can run a few
lines of Python and that you know your own sample and instrument. It does not assume that you
have used a data repository before.

The page gives two ways:

- [Deposit on Zenodo with the command line](#deposit-on-zenodo-with-the-command-line). The
  commands `tether package` and `tether deposit` copy the files and send them to Zenodo.
- [Deposit by hand](#deposit-by-hand). You make each file and put it in any repository. Its
  steps also tell you how to check, describe and cite the data for either way.

## Before you start

- The project file, here called `tutorial.tether`. Change the name to the name of your own
  project file. The steps on this page read the project file. Only `tether deposit` changes
  it: the project records each draft and each published record.
- The Python that came with Tether. [Export results](export-results.md#before-you-start)
  shows where it is. Run the Python blocks of [Deposit by hand](#deposit-by-hand) in one
  session, in their order. A later block uses a name that an earlier block defines.
- The raw movies that the project was made from.
- The output of `tether --version` from the computer that made the results.
- For the command line: an account on Zenodo, `https://zenodo.org`, and an account on its
  test site, `https://sandbox.zenodo.org`. The test site needs its own account.

## Deposit on Zenodo with the command line

The commands copy the projects, their source movies and their map files into one folder, the
*package*. Then they send the package to your Zenodo account. Zenodo gives the published record
a DOI. The [`tether package`](../cli.md#tether-package) and
[`tether deposit`](../cli.md#tether-deposit) references give each option.

Each project goes into the package as a byte-for-byte copy. So the package keeps the curator
names and the movie paths that the project records. Before you start, run the function
`show_identity` of [step 3](#3-check-what-the-files-reveal) on each project.

### Write the description of the record

Tether sends the description of the record from a metadata file. Write it as JSON, for
example in `metadata.json`:

```json
{
  "format": "tether-deposit-metadata",
  "version": 1,
  "title": "Single-molecule FRET traces of the tutorial construct",
  "description": "Sample, instrument and analysis: see the README template of step 4.",
  "authors": [
    {
      "name": "Family name, Given names",
      "affiliation": "Your institution",
      "orcid": "0000-0002-1825-0097"
    }
  ],
  "licence": "cc-by-4.0",
  "access": "open",
  "keywords": ["smFRET"]
}
```

- Give each author as "Family name, Given names". The affiliation and the ORCID iD are
  optional.
- Select a licence. Tether applies no licence by default, and it refuses an open record with
  no licence. Give the id that Zenodo uses, in lower case, such as `cc-by-4.0`. Tether refuses an
  id that is not in its copy of the licence list of Zenodo.
- Write the details of the [README template](#4-describe-the-data) in the description.
- Set `access` to `open`, `embargoed` or `restricted`. An embargo or restricted access closes
  only the files. The title, the authors and the description stay public.

The [deposit API reference](../api/deposit.md) gives each field, also the funding and the
related records.

### Write the package

Check the sources first. Tether compares each source movie with the checksum that the project
records. It also compares the size of the package with the limits of one Zenodo record:

```bash
tether package check tutorial.tether
```

With exit code `3`, the output names each source that is missing, changed or only in the cloud.
To download and check the files that are only in the cloud, add `--download`. Then write the
package into a new folder, and read it again:

```bash
tether package create tutorial.tether -o tutorial-package
tether package verify tutorial-package
```

Exit code `0` of the last command means that the package is whole. Give each map file that a
calibration of the project used with `--map`, in the first two commands. Do not change the
folder after this step. A changed file stops the upload.

To deposit a result or an analysis set, name it in the first two commands. The option
`--result 3` adds result snapshot 3 of the project. Its data tables and its analysis set go with
it. The option `--analysis-set "WT/v2"` adds version 2 of the analysis set `WT`. Tether also adds
each other project that takes part in the set.

A project does not hold the figure files of a result, so give each one too. Add
`--figure fig2.pdf` and `--figure fig2.provenance.json` to the first two commands, with the
names of your own files. Tether finds the result of each file by its checksum, so give the file
as the export wrote it. It refuses a file that you changed after the export. A `note` line names
each file of the result that you did not give.

`tether package create` also needs `--download` when a file is only in the cloud. Without it, the
command names each such file with its bytes, exits with code `2` and writes nothing. With it, the
command downloads the files and writes the package. Make sure first that the disk has space for
the downloaded files and for the package.

### Keep your Zenodo token

Tether needs a personal access token of your Zenodo account. In your Zenodo account, open
**Applications** and make a new personal access token. Select the scopes `deposit:write` and
`deposit:actions`. Make a second token in your account on the test site.

Keep each token in the credential store of your computer. Run the first command for the token of
the test site. Paste the token when Tether asks for it. The prompt does not show it. The second
command asks Zenodo whether it accepts the token:

```bash
tether deposit token store --sandbox
tether deposit token test --sandbox
```

The first command prints the name of the store, for example `the macOS Keychain`. Run both commands
without `--sandbox` for the token of `zenodo.org`. Do not give the token as an argument, because
the history of the terminal keeps each command. To remove a token, run
[`tether deposit token remove`](../cli.md#tether-deposit-token).

Tether never writes the token to a file. On a computer with no credential store, set the variable
`ZENODO_TOKEN` to the token instead. When the variable is set, Tether uses it for either site. The
[privacy policy](../privacy.md#a-deposit-on-zenodo) says where Tether keeps the token.

### Test the deposit on the sandbox

**A publication cannot be undone.** So make the whole deposit on the test site first, with
`--sandbox`. A sandbox record is a test. Its DOI does not resolve, and Tether gives no citation
for it.

Make the draft. Tether sends `manifest.json` first, then the metadata:

```bash
tether deposit draft tutorial.tether tutorial-package --metadata metadata.json --sandbox
```

The output gives the deposit id of the draft, for example `1021`. The project records the
draft. Then send the files:

```bash
tether deposit upload tutorial.tether tutorial-package --sandbox
```

If the upload stops, run the same command again. Tether then sends only the files that are not
complete.

Read the draft in your account on the test site. Check the title, the authors, the licence and
the files. Then publish the draft with its deposit id:

```bash
tether deposit publish tutorial.tether tutorial-package 1021 --sandbox
```

The output gives the test DOI and the address of the record.

### Publish on Zenodo

Make the draft and send the files again, without `--sandbox`:

```bash
tether deposit draft tutorial.tether tutorial-package --metadata metadata.json
tether deposit upload tutorial.tether tutorial-package
```

Read the draft in your Zenodo account, as on the test site. Then publish it with the deposit id
that the draft command gave. **This cannot be undone.** Zenodo keeps the record and its files,
and the DOI is permanent:

```bash
tether deposit publish tutorial.tether tutorial-package 123456
```

The output gives the DOI and the citation, and the project records them. Cite the DOI as
[step 6](#6-cite-both-ways) shows. Then write the statement of
[step 7](#7-write-the-data-availability-statement).

If the answer to the publish request is lost, the command exits with code `1`. Do not publish
again. Later, run this command. It stores the record when Zenodo shows it as published:

```bash
tether deposit status tutorial.tether --package tutorial-package
```

## Deposit by hand

Use this way for a repository other than Zenodo, or to select each file yourself. Steps 3, 4, 6
and 7 apply to a deposit with the command line too.

### 1. Decide what to deposit

Put these files in one folder for the deposit:

- **The project file, or a subset of it.** A `.tether` file holds the traces, the image crops,
  the curation history, the correction factors α and γ, the idealization models and the
  settings of each step. A reader opens it with Tether or with any HDF5 reader, for example
  `h5py`. A subset holds only the molecules that you choose.
- **A provenance file beside each export.** Tether writes a `.provenance.json` file beside
  each export. It records the Tether version, the source project and the settings of the
  export. It is plain JSON text, so a reader needs only a text editor.
- **The molecule table.** This CSV file has one row per molecule. A reader opens it in a
  spreadsheet, R or pandas without Tether.
- **The figures** that you exported, with their provenance files.
- **The raw movies.** The movies are the only way back to the pixels. A reader opens them with
  any TIFF reader.
- **The registration input, if you used one.** This is the bead movie or the imported `.tmap`
  file that registered the two channels.
- **A `README.md` file** that describes the deposit. Step 4 gives a template.

Deposit the raw movies with the project. A reader can then check each step of the analysis,
from the pixels to the result. The movies are often much larger than the project file. If
their size prevents a deposit, put this statement in the README in their place:

> The raw movies (*number* files, *size* GB) are held by *laboratory* at *institution*.
> Send a request to *contact address* to get a copy.

The smFRET community gives the same advice (Lerner et al. 2021). Deposit raw datasets in a
repository that gives a DOI. Keep the processed data connected to the raw data. Deposit FRET
results with the donor and acceptor intensities, the background intensities and the
correction factors. Store all the parameters and settings of the analysis. The subset below
keeps the raw and background trace layers for this reason.

### 2. Make the deposit files

A project imported from a Deep-LASI `.txt` file or a tMAVEN SMD file has no image crops. Tether
cannot export a subset of such a project, so the subset step below stops with an error. For
such a project, deposit the full project file. Export the molecule table and the traces from it,
as [Export results](export-results.md) shows. Then run the check in step 3 on the full project
file only.

```python
from pathlib import Path

from tether.project.export import export_molecule_table_csv, export_subset_tether
from tether.project.labels import CurationLabel, curation_labels

Path("deposit").mkdir(exist_ok=True)
labels = curation_labels("tutorial.tether")
accepted = [key for key, label in labels.items() if label == CurationLabel.ACCEPT]

subset = export_subset_tether(
    "tutorial.tether", "deposit/accepted.tether", molecule_keys=accepted, include_raw=True
)
table = export_molecule_table_csv("deposit/accepted.tether", "deposit/accepted.csv")
print(f"{subset.n_molecules} molecules in the subset, {table.n_molecules} rows in the table")
```

This writes four files into the `deposit` folder. They are `accepted.tether`, `accepted.csv`
and a provenance file beside each one. The table comes from the subset, so its rows are the
molecules of the subset. `include_raw=True` keeps the raw and background trace layers in the
subset. [Export results](export-results.md) gives the other options and the Deep-LASI trace
export.

### 3. Check what the files reveal

Do this check before you make a file public. A project file stores two kinds of personal or
local data:

- **The curator's name.** Each curation decision in `/labels/table` records your
  operating-system user name in the `labeler` field.
- **The movie paths.** Each row of `/movies/table` records the path of a source movie in the
  `uri` field. A movie that you selected in a file dialog has its full path, which can include
  your user name and your folder names.

These lines print both fields, and the SHA-256 checksum of each movie:

```python
import h5py


def show_identity(project_file):
    with h5py.File(project_file, "r") as f:
        for movie in f["/movies/table"][:]:
            path = movie["uri"].decode("utf-8")
            print("movie path:", path, "sha256:", movie["sha256"].decode("utf-8"))
        curators = {row["labeler"].decode("utf-8") for row in f["/labels/table"][:]}
        print("curators:", sorted(curators))


show_identity("tutorial.tether")
show_identity("deposit/accepted.tether")
```

The full project prints one line for each movie and then the curator names. The subset prints
no movie line, because a subset has no movie rows. It keeps the curator names, because it
keeps the curation history, unless you export it with `curator_alias` (below).

The other files carry neither field:

- The molecule table has a `source_filename` column. It holds the file name of the movie,
  without the folder.
- The Deep-LASI trace matrix holds only numbers.
- A provenance file names the source project by its file name only.

To replace the curator names, run the subset export again. Use `overwrite=True` to
replace the subset and its provenance file from step 2. This Python call does not check the
writer lock of the subset. So close the subset in every Tether window first, or use the
command below.

```python
export_subset_tether(
    "tutorial.tether",
    "deposit/accepted.tether",
    molecule_keys=accepted,
    include_raw=True,
    curator_alias="curator",
    overwrite=True,
)
show_identity("deposit/accepted.tether")
```

On the command line, `--curator-alias` does the same. Give one `--molecule-key` for each key
in `accepted`, so that the copy keeps the molecules of step 2. Without `--molecule-key`, the
export takes every molecule that is not rejected, also the molecules nobody reviewed:

```bash
tether export subset tutorial.tether -o deposit/accepted.tether --include-raw --curator-alias curator --overwrite --molecule-key KEY1 --molecule-key KEY2
```

With `--overwrite`, the command holds the writer lock of `deposit/accepted.tether` while it
writes. If another writer holds the subset, for example a Tether window that has it open, the
command stops with exit code `1`. Its message names the holder, and the subset stays as it was.
Close the subset in that window, then run the command again. The
[`tether export` rules](../cli.md#tether-export) give the details.

The curator check prints aliases such as `curator-1`. One person keeps the same alias
in the labels and the condition change log.

Your project file does not change, so do
not deposit it. [Export results](export-results.md#share-a-subset-without-your-user-name) gives
the details. The
[privacy policy](../privacy.md#the-desktop-application) says what else Tether records on your
computer.

Copy the SHA-256 value of each movie into the README. A reader can then check that a deposited
movie is the movie that the project was made from.

### 4. Describe the data

Put a `README.md` file in the deposit folder. Start from this template and fill in each line:

```markdown
# <Title of the dataset>

## Sample
- Molecule and construct: <name, sequence or plasmid, dye pair and labeling positions>
- Buffer and temperature: <...>
- Surface and immobilization: <...>

## Instrument and acquisition
- Microscope and excitation: <TIRF or other, laser lines, power>
- Camera and detection: <model, emission filters, dual-view layout>
- Frame time and number of frames: <...>

## Analysis
- Tether version: <output of `tether --version`>
- Tether version DOI: <the DOI of that version on Zenodo>
- Correction factors: <how alpha and gamma were estimated, and whether a reported value uses them>
- Idealization: <backend, number of states, and the FRET values the model used>

## Files
- accepted.tether: the curated molecules, with raw and background traces
- accepted.csv: one row per molecule, with the columns that the Tether exports reference describes
- *.provenance.json: the Tether version and settings that made the file beside it
- movies/: the raw movies, with the SHA-256 of each one
- figures/: the exported figures

## License
<the license of this dataset>
```

The [sample Methods paragraph](../reproducibility.md#a-sample-methods-paragraph) shows how to
read the version, the settings and the correction stamps back from the project. Use the same
values in the README.

Link the readers of `accepted.csv` to the
[molecule-table reference](../reference/exports.md#1-molecule-table-csv). It describes each
column and its units. Link the readers who open the `.tether` file directly to the
[project file format](../reference/tether-format.md). It describes each group and field, and
it shows how to open the file with `h5py`.

### 5. Choose a repository and a license

Use a repository that gives the deposit a DOI. Zenodo is one example. Give the deposit an
explicit open license. Creative Commons Attribution 4.0 (CC BY 4.0) is one example. Any
repository that issues a DOI and any explicit open license will do.

Check the requirements of your funder and your journal first. If they name a repository or a
license, use that one.

### 6. Cite both ways

1. In the paper, cite the DOI of the dataset.
2. In the dataset description, cite the DOI of the Tether version that made the results.
   [Citing Tether](../citing.md#cite-tether) tells you how to find that DOI.
3. In the paper, also cite Tether and the methods that you used, as
   [Citing Tether](../citing.md) shows.

### 7. Write the data availability statement

Change each value in italics to your own:

> The single-molecule FRET movies, the Tether project file of the curated molecules, the
> molecule table and the provenance files are available in *repository* at *dataset DOI*,
> under the *license* license. The data were analyzed with Tether version *version*
> (*Tether version DOI*).

## References

- **Lerner et al. 2021.** Lerner E, Barth A, Hendrix J, et al. "FRET-based dynamic structural
  biology: Challenges, perspectives and an appeal for open-science practices." *eLife*
  10:e60416 (2021). [https://doi.org/10.7554/eLife.60416](https://doi.org/10.7554/eLife.60416)
