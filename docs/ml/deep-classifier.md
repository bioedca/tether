---
description: "Train the optional deep-learning trace classifier on your own curation labels, and score the labeled molecules. A GPU is optional."
---

# Deep trace classifier (optional GPU add-on)

**Who this page is for.** Anyone who wants to train a deep-learning model on their own
curation labels and score the labeled molecules with it. It assumes you can build a conda
environment from a lock file and call Tether from Python. A GPU is optional.

[Setup](#setup) and [Using the classifier](#using-the-classifier) give you the steps. The part
after them is for a contributor to Tether. It starts at
[Why a third isolated environment](#why-a-third-isolated-environment).

> **You do not need any of this to run Tether.** The base app never imports a deep-learning
> framework. Everything on this page is optional. If you want only the classical ranker of each
> condition, stop here.

The **deep** trace classifier gives each labeled molecule a score from 0 to 1. The score is the
probability of an [accept](../pipeline.md#curate). The classifier reads the donor and acceptor
intensities of the trace, and not the nine feature values that the quality ranker reads.

The classifier is a 1-D CNN/LSTM. It follows earlier deep-learning methods for smFRET trace
selection: DeepFRET ([Thomsen 2020](#deepfret)), Deep-LASI ([Wanninger 2023](#deeplasi)) and
AutoSiM ([Li 2020](#autosim)).

## Setup

The add-on runs in its own environment, `tether-deep`. Tether keeps the lock file of this
environment in `deep/conda-lock.yml`. That lock file is CPU-only. For a GPU, you build a second
environment with a CUDA build of PyTorch.

### CPU setup (local)

These are the commands. The steps below tell you what each one does.

```bash
conda-lock install --name tether-deep deep/conda-lock.yml
conda activate tether-deep
pip install -e . --no-deps
python -c "import torch, tether.ml.deep.dataset; print(torch.__version__)"
```

1. Open a terminal in the folder of a Tether source checkout.
2. Build the environment with the `conda-lock install` command. Do not solve it fresh, because
   the lock file is authoritative.
3. Activate the environment with the `conda activate` command.
4. Install Tether with the `pip install` command. Keep `--no-deps`, because the lock file
   already gives the dependencies.
5. Run the `python` command. It imports PyTorch and the dataset code of Tether together, and it
   prints the version of PyTorch.

[CONTRIBUTING](https://github.com/bioedca/tether/blob/main/CONTRIBUTING.md) describes the same
steps for the base and sidecar environments.

### GPU (CUDA) setup

The CUDA wheel contains the CUDA runtime. You need only an NVIDIA **driver**, and no system CUDA
toolkit. The RTX-4060 is the reference GPU floor.

Use a new virtual environment, and not `tether-deep`. The CPU build of PyTorch in `tether-deep`
already satisfies the version limits of the command, so `pip` would not install the CUDA wheel.

1. Find the CUDA channel that matches your installed NVIDIA driver. The PyTorch
   [Start Locally](https://pytorch.org/get-started/locally/) selector shows it.
2. Create a virtual environment with Python 3.12, and activate it.
3. Open the folder of a Tether source checkout in the same terminal.
4. Install the CUDA wheel of PyTorch. Replace `cu126` with your channel: `cu126`, `cu124` or
   `cu128`.

    ```bash
    pip install "torch>=2.2,<3" --index-url https://download.pytorch.org/whl/cu126
    ```

5. Install the other packages, and then Tether:

    ```bash
    pip install "numpy>=1.26,<2.2" "scipy>=1.13" "h5py>=3.11"
    pip install -e . --no-deps
    ```

6. Check that PyTorch sees the GPU:

    ```bash
    python -c "import torch; print(torch.cuda.is_available())"
    ```

The last command prints `True`. If it prints `False`, read
[The deep classifier does not see the GPU](../troubleshooting.md#the-deep-classifier-does-not-see-the-gpu).

This setup is the **documented, unpinned** path. No lock file pins the CUDA wheel.

## Using the classifier

### Training and inference

This script trains a model on the labels of one project and scores the same molecules. The steps
below tell you what each line does.

```python
from tether.ml.deep.model import predict_proba, train_classifier
from tether.project.deep_dataset import build_deep_dataset
from tether.project.features import compute_features

project = "my-experiment.tether"

compute_features(project)
dataset = build_deep_dataset(project)
trained = train_classifier(dataset)
scores = predict_proba(trained, dataset)
```

1. Accept and reject molecules in the project ([Curate traces](../how-to/curate-traces.md)).
2. Close the project in the application, because the script writes to the project file.
3. Activate the environment that you built in [Setup](#setup), and start Python.
4. Set `project` to the path of your project file.
5. Compute the feature values with `compute_features`. The next step finds the labeled molecules
   through them.
6. Build the dataset with `build_deep_dataset`. It only reads the project file.
7. Train the model with `train_classifier`. To train on a GPU, write
   `train_classifier(dataset, device="cuda")`.
8. Score the molecules with `predict_proba`. Each score belongs to the molecule at the same
   position in `dataset.molecule_ids`.

The model and the scores stay in your Python session. Tether does not write them to the project
file. [Analysis parameters](../reference/parameters.md#deep-trace-classifier) lists the settings
that you can change.

Use the scores as a help to sort traces. They are not a validated measurement
([Validation & benchmarks](../validation.md)).

### What the classifier does with a trace

The classifier changes each trace in this order, with the default settings:

1. It takes the background-subtracted donor and acceptor intensities inside the analysis window.
   It uses all the frames of a trace that has no analysis window.
2. It divides donor **and** acceptor by one shared number: the largest total intensity `D + A` of
   the trace.
3. It keeps the first 500 frames of a longer trace: the leading, information-rich (pre-bleach)
   frames.
4. It fills a shorter trace to 500 frames and marks the frames that it added. The model never
   reads an added frame as an observation.

The shared number keeps the relative magnitude of donor and acceptor. It therefore keeps the
apparent-FRET ratio `E = A/(D + A)`, which is the signal that the classifier learns from. A
separate scale for each channel would change the two channels differently and destroy that ratio.

The model learns from two labels only, accept (1) and reject (0). It does not learn the reason or
the category of a label.

### When the classifier gives no result

- **A molecule has no label.** The dataset does not contain it, so it gets no score. A provisional
  label counts as a label, with a lower weight than a label that a person gave.
- **No molecule has a label, or the project has no feature values.** Tether stops with an error
  and builds no dataset.
- **A trace has no frames.** Training and scoring stop for the whole dataset. The error names the
  first molecules that have this problem.
- **The dataset and the model do not match.** Five settings must be the same as in the training:
  channel order, channel count, model window length, normalization and intensity quantity. If one
  is different, scoring stops with an error, because the scores would be invalid.

## Why a third isolated environment

**From here to the references, this page is for a contributor to Tether.** It gives the reasons
for the third environment, its contents, the code, the CI jobs and the reference measurement. You
do not need it to use the classifier.

ADR-0047 (*Deep-model optional stack + torch-free dataset substrate*) records the design
rationale.

PyTorch is heavy and GPU-specific. In the base lock, it would make every install larger and break
the "optional / CPU base unaffected" contract. Tether therefore keeps **three** pin-and-held conda
stacks fully isolated, and never merges them (ADR-0004, extended by ADR-0047):

| Stack | Lock | Carries | Consumed by |
|-------|------|---------|-------------|
| **base** | `conda-lock.yml` | PySide6 / napari / pyqtgraph on the Numba-bounded NumPy | the whole app |
| **sidecar** | `sidecar/conda-lock.yml` | PyQt5 + trimmed tMAVEN on `numpy<2` | the vbFRET idealization sidecar (over IPC) |
| **deep** | `deep/conda-lock.yml` | `pytorch-cpu` + NumPy/SciPy/h5py | the optional deep classifier (this page) |

The isolation of the three locks is a load-bearing invariant. **Never** merge the `deep/`
dependencies into the base or sidecar environment. A re-lock of any stack is a deliberate,
maintainer-approved pull request.

### The `deep/` environment

`deep/environment.yml` expresses the constraints. The committed, multi-platform
`deep/conda-lock.yml` pins the exact versions and is the single source of truth. The required
`conda-lock-verify` check restores it and never solves fresh. The lock is **CPU-only and
cross-platform** (`linux-64`, `osx-64`, `osx-arm64`, `win-64`):

- `python=3.12.*` matches the base pin, so the shared dataset code behaves identically.
- `pytorch-cpu>=2.2,<3` is the conda-forge metapackage of the CPU PyTorch build. The build is
  `cpu_mkl*` on Linux and Windows, and `cpu_generic*` or `cpu_mkl*` on macOS. It is **never** a
  CUDA variant, so the environment stays small: ~200 MB, where a CUDA build has ~2 GB.
- `numpy>=1.26,<2.2`, `scipy>=1.13` and `h5py>=3.11` are the verified import footprint of the
  shared dataset code. An import of `tether.ml.deep.dataset` runs the `tether.ml` package init.
  That init pulls `scipy.spatial.cKDTree` for the ranker, and `h5py` for the project file.
- scikit-learn and xgboost stay lazy, so the environment does not need them.

The CUDA build is the **documented, unpinned** path (ADR-0047). The committed lock stays CPU-only
for reproducible CI, and a user selects a CUDA build at install time. That install is
intentionally outside pin-and-hold. Only the advisory GPU job below exercises it, and never a
gating check.

### The dataset and model code

The split runs through the code, too:

- **The dataset substrate**, `tether.ml.deep.dataset`, is pure NumPy. It lives in the base
  environment, and the default 3-OS test matrix covers it.
- **The model code**, `tether.ml.deep.model`, imports PyTorch **lazily, inside functions**. An
  import of the module in the base environment pulls no framework. Only a call of
  `train_classifier` or `predict_proba` needs the `deep/` stack.

`build_deep_dataset` is read-only over the frozen project layout. It takes the exact labeled set
and the cold-start weights of the quality ranker, so it requires `/features/table`. It joins each
row by `molecule_id` to the same trace, sliced to the analysis window, that the engineered
features use. The `intensity_quantity` is `"corrected"` by default: the background-subtracted
layer.

Two substrate defaults matter for correctness. Both are registered tunables, retuned to the
trained model:

- **Normalization** is `per_trace_total`. The shared scale is the largest finite `D + A` of the
  trace, before the crop.
- **Window length** is `window_length`, 500 frames by default. The dataset crops a longer trace,
  and zero-pads a shorter one.

A boolean **`mask`** marks the real observed frames. Padding is masked, **never zero-filled as
real data**. The LSTM consumes packed sequences, which exclude the padded frames. The model never
treats a padded frame as an observation.

`train_classifier` returns a `TrainedDeepClassifier`. This frozen record is the reproducibility
stamp (NFR-REPRO). It carries:

- the trained model,
- the weighted loss of each epoch, in `history`,
- the full set of hyperparameters,
- the **preprocessing provenance**: channels, channel count, model window length, normalization
  and intensity quantity.

That provenance is also a **safety contract**. `predict_proba` compares **all five** recorded
fields with the dataset and rejects a mismatch. A mismatch keeps a compatible tensor *shape*, but
it would produce silently invalid scores. Pass a bare `nn.Module` to opt out. You then own the
contract yourself.

Labels are the shared **binary** accept(1)/reject(0) curation labels. The six-way DeepFRET
taxonomy awaits the category codec of ADR-0023 and is a later extension.

### Continuous integration

Two **non-required** workflows validate the deep add-on. They never gate a merge, and the base app
stays torch-free. The base 3-OS `test` matrix deselects the `deep` marker.

[`tests/test_marker_contract.py`](https://github.com/bioedca/tether/blob/main/tests/test_marker_contract.py)
keeps the [`tests/test_*_deep.py`](https://github.com/bioedca/tether/tree/main/tests) collection
glob in lockstep with that marker. So a new deep test cannot escape these workflows, and it cannot
fail the base matrix.

| Job | Workflow | Trigger | Runner | What it exercises |
|-----|----------|---------|--------|-------------------|
| **CPU smoke** | `deep.yml` (`deep / smoke`) | pull_request (deep paths), nightly cron, manual | `ubuntu-latest` | restores `deep/conda-lock.yml`; trains a tiny CNN/LSTM on synthetic labeled traces and asserts it trains, predicts, and is reproducible on CPU; trains the default model on the public PySMACKS labels and checks the frozen numbers and the accuracy floor (below) |
| **Ranker comparison** | `deep.yml` (`deep / ranker`) | after `deep / smoke` | `ubuntu-latest` | restores the base lock; trains the gradient-boosting quality ranker on the same split and writes both models' scores to the job summary; no limit |
| **GPU smoke** | `deep-gpu.yml` | `workflow_dispatch` **only** | self-hosted CUDA runner | installs the documented CUDA wheel at run time and exercises the `device="cuda"` training + inference path; the job fails when the runner has no visible CUDA device, so a green run means the GPU tests ran |

`deep.yml` is non-required by design. Its `paths:` filter is safe precisely because it never
gates.

`deep-gpu.yml` is **non-required by construction**. Only `workflow_dispatch` triggers it, and never
`pull_request` or `push`. It therefore never reports a status on a pull request, and it can never
become a required merge check.

To run the GPU job, do these steps:

1. Dispatch `deep-gpu.yml` against a self-hosted runner. Its labels are `self-hosted` and your GPU
   label (default `gpu`).
2. Choose the CUDA channel (`cu126`, `cu124` or `cu128`) that matches the driver of the runner.

### Reference on public labeled traces

Tether ships no trained model, so no reference model exists to compare with. The reference is a
public labeled set instead
([ADR-0098](../adr/0098-the-pysmacks-labels-are-the-deep-classifier-reference.md), \#759). It is
the traces file of the PySMACKS tutorial record (Zenodo
[10.5281/zenodo.21793247](https://doi.org/10.5281/zenodo.21793247), CC0-1.0).

A person marked frame ranges of 123 traces as `FRET`, `DO` (donor only) or `AO` (acceptor only).
Each range is one sample. `FRET` is accept, and `DO` and `AO` are reject (149 ranges, 52 accept).
`schema/deep_classifier_reference.json` holds the split, the training seed, the metric and the
floor. The split is by trace: 37 of the 123 traces are the test part.

The nightly `deep / smoke` job trains the model once, at the default hyperparameters, and checks
two things:

- **Frozen numbers.** The job compares the loss of each epoch, the score of each test range and
  the metrics with the
  [committed golden file](https://github.com/bioedca/tether/blob/main/tests/golden/deep/pysmacks_classifier.json).
  They must be equal within a relative limit. That limit was measured in ten runs on GitHub
  runners.
- **Accuracy floor.** The area under the ROC curve on the test part must reach the floor. The
  floor sits below the scores of ten training seeds by three standard deviations of those scores.
  A model that predicts the majority class gets 0.5 and fails it.

The floor says that the default model learns this one human-labeled distinction on CPU. It is not
a measure of how well the model sorts other data. `deep / ranker` puts the scores of the quality
ranker on the same split beside it, as a report.

To change the frozen numbers deliberately, do these steps:

1. Run `python scripts/update_deep_golden.py` in the deep environment. Set
   `TETHER_REFERENCE_DOWNLOAD=1` when the PySMACKS traces are not cached yet. Without it, the
   script then stops with exit 2.
2. Paste the old/new table, with a `Cause:` line, in the pull request. This is the rule of the
   self-drift suite (ADR-0080).

### Status and scope

The load-bearing requirement comes from the
[internal product specification](https://github.com/bioedca/tether/blob/main/docs/PRD.md). It
reads: *"A deep classifier trains on the shared label store and is optional: the CPU base app is
unaffected"*.

- The classifier is a **terminal optional add-on** and a strict superset of the CPU app. The CPU
  base app is unaffected.
- The schema is untouched. The dataset code only reads the project file, whose layout is frozen.
- Every tunable is registered in the table of tunables of the product specification, the single
  source of truth.

## References

Verified via [Consensus](https://consensus.app) during authoring:

- <a id="deepfret"></a>**[Thomsen 2020]** Thomsen et al. [*DeepFRET, a software for rapid and
  automated single-molecule FRET data classification using deep
  learning.*](https://consensus.app/papers/details/65a1d86b8a7c53ed977c66ce608454c1/?utm_source=claude_code)
  eLife. The CNN+LSTM classifier on non-ALEX donor/acceptor (DD + DA) intensities, >95%
  ground-truth accuracy — the architecture Tether's deep model follows.
- <a id="deeplasi"></a>**[Wanninger 2023]** Wanninger et al. [*Deep-LASI: deep-learning
  assisted, single-molecule imaging analysis of multi-color DNA origami
  structures.*](https://consensus.app/papers/details/8dd11471bad556eb9f912f4773d27859/?utm_source=claude_code)
  Nature Communications. Deep neural networks that sort traces, determine FRET correction
  factors, and classify state transitions from the same intensity traces.
- <a id="autosim"></a>**[Li 2020]** Li, Zhang, Johnson-Buck & Walter. [*Automatic
  classification and segmentation of single-molecule fluorescence time traces with deep
  learning.*](https://consensus.app/papers/details/fe82061aebe75735a241f9d2be7e71a5/?utm_source=claude_code)
  Nature Communications. AutoSiM — a CNN trace selector reaching ~90% concordance with manual
  selection, adaptable to new datasets by transfer learning.
- <a id="kinsim"></a>**[Zhang 2025]** Zhang et al. [*Pre-trained Deep Neural Network Kin-SiM
  for Single-Molecule FRET Trace
  Idealization.*](https://consensus.app/papers/details/79134c89f84f5f35b5c5badbbb0e27bb/?utm_source=claude_code)
  The Journal of Physical Chemistry B. An LSTM that idealizes FRET traces without Markovian
  assumptions — the LSTM-for-smFRET precedent behind the model's recurrent stage.

The [internal product specification](https://github.com/bioedca/tether/blob/main/docs/PRD.md)
and ADR-0047 in the repository carry the full design rationale
and the enumerated tunables.
