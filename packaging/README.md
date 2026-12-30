# Tether installer recipe (`constructor`)

This directory builds Tether's self-contained, **offline** desktop installers for
Windows, macOS and Linux with [`constructor`](https://conda.github.io/constructor/).
Architecture and rationale: **[ADR-0049](../docs/adr/0049-m9-packaging-constructor-architecture.md)**.

## What the installer bundles

- The **Tether application env** (PySide6/napari GUI + compute) from the committed
  `conda-lock.yml`, rendered to a per-platform **explicit** lock (pin-and-hold; no
  re-solve), as a constructor `extra_envs` at `<prefix>/envs/tether`. `tether` itself is
  offline-installed from a bundled wheel.
- The **isolated tMAVEN sidecar** (`sidecar/conda-lock.yml` — PyQt5 / `numpy<2`) as a
  constructor `extra_envs` at `<prefix>/envs/sidecar`, with the pinned tMAVEN
  (commit `10f4230…`, see `NOTICE`) offline-installed from a bundled wheel.
- A bundled **setuptools compatibility wheel**, offline-installed into `<prefix>/envs/sidecar`
  ahead of tMAVEN (issue #212). Its exact version and SHA-256 live in
  [`setuptools-compatibility.txt`](setuptools-compatibility.txt), which is the single source every
  consumer reads — this recipe, both packaging workflows, and `scripts/setup_sidecar.py`, all four
  named in the file itself and enforced by a contract test. Nothing
  restates the version, so a bump is a one-file change (issue #218).
  This is a **deliberate deviation** from pin-and-hold —
  the only one in the sidecar env: `sidecar/conda-lock.yml` resolves setuptools 82.0.1,
  which no longer ships the `pkg_resources` API that tMAVEN's `maven_class.__init__`
  imports, so `post_install` *downgrades* the locked setuptools rather than holding it.
  The env's conda metadata therefore still reads 82.0.1 while the interpreter has the
  older version installed. Pinning it in `sidecar/environment.yml` instead would force a
  full sidecar re-lock, so the deviation is deliberate and contained; issue #212 records
  the trade-off. The source path applies the same pin through
  `scripts/setup_sidecar.py`, which parses the same hash-pinned requirements file.
- A thin **`python` + `conda` bootstrap** as the constructor `base` — required so the
  installer's own conda can lay down the two pinned `extra_envs` offline (constructor
  refuses `extra_envs` without `conda` in `base`). It is solved fresh at build time, holds
  no Tether code, and (`initialize_conda: false`) never touches the user's shell. See
  **[ADR-0049 → "base-env restructure"](../docs/adr/0049-m9-packaging-constructor-architecture.md)**.
- Tether's **GPL-3.0** license text (shown during install and shipped beside the
  installer).
- The **`gh` update verifier** (issue #332): the upstream GitHub CLI, which the in-app updater runs
  as `gh attestation verify --bundle` on a downloaded installer before it executes it
  ([ADR-0060](../docs/adr/0060-in-app-update-mechanism-and-integrity-model.md)). It is installed to
  `<prefix>/verifier/gh/` through `extra_files`, **not** through `conda-lock` — ADR-0060 rejects
  re-solving the base lock for one tool, and a security tool must not wait on a conda-forge
  feedstock to be patched. [`gh-verifier.toml`](gh-verifier.toml) is the single source of the
  version and of the SHA-256 of each platform's upstream archive; `scripts/stage_gh.py` is its only
  reader. It refuses a version below the advisory floor, refuses an archive whose digest differs,
  checks that the binary reports the pinned version, and stages the binary with `gh`'s MIT
  `LICENSE` and a `THIRD-PARTY-LICENSES.txt` written by `gh licenses`. The folder is never on
  `PATH`, so it cannot shadow a user's own `gh`; the app finds it from `sys.prefix`
  (`tether._verifier.bundled_gh`), and the install-smoke runs it from the installed prefix.
- The **sample movie** of the tutorial (issue #665), for **Help → Open sample data** on a computer
  with no network. `extra_files` takes `docs/tutorial/data/tutorial_movie.tif` itself, with a text
  file that states its license and origin, into `<prefix>/sample/`. The app finds it from
  `sys.prefix` (`tether.gui.sample_data.bundled_sample`), and the install-smoke compares its bytes
  with the documentation's copy and its SHA-256 with the one that the app checks.

The optional `deep/` GPU stack (ADR-0047) is **not** bundled — it stays a separate,
documented install.

## Files

| File | Role |
|---|---|
| `construct.yaml` | The recipe. Uses conda-build selectors + Jinja, so it is **not** plain YAML — render before use, and it is excluded from the `check-yaml` pre-commit hook. |
| `scripts/post_install.sh` / `.bat` | Offline `pip --no-index --no-deps` of the three wheels into their envs; wire `TETHER_SIDECAR_PYTHON`. |
| `gh-verifier.toml` | The pinned `gh` update verifier: its version and the SHA-256 of each platform's upstream release archive (issue #332). |
| `scripts/stage_gh.py` | Reads `gh-verifier.toml`; downloads, digest-checks and stages `gh` into `staging/gh/` for `extra_files`. |
| `scripts/install_smoke.sh` | CI/verification only — the per-platform offline install-smoke that both `packaging.yml` and `release.yml` run on a just-built installer (issue #217). **Not bundled** into the installer: `construct.yaml` names its `post_install:` files explicitly. |
| `scripts/check_installer_branding.py` | CI/verification only — run by `install_smoke.sh` on the built Windows and macOS installers: fails unless they show the Tether images and the three macOS texts (issue #672). |
| `images/` | The installer images from the brand kit (#671), each at the size `constructor` uses; `construct.yaml` names them. Sizes and placement: `docs/maintainers/building-installers.md`. |
| `locks/`, `staging/` | **Build-time only** (git-ignored): rendered explicit locks; the staged wheels + `LICENSE.txt`. |
| `dist/` | Built installers (git-ignored). |

## Building

CI does this on all three OSes in the advisory, non-required
[`packaging.yml`](../.github/workflows/packaging.yml) workflow
(`workflow_dispatch`). To build locally you reproduce the same contract:

```bash
# 1. A build env with constructor + conda-lock + build tools. `pip` is needed by
#    `python -m build` and `python -m pip wheel` below.
micromamba create -n pkgbuild -c conda-forge "constructor>=3.16" conda-lock=4.0.1 \
    conda-standalone python-build pip wheel
micromamba activate pkgbuild

# setuptools is NOT a create-arg. tMAVEN builds with --no-build-isolation, so whatever
# setuptools this env has is what it builds against — install the same hash-pinned wheel
# that ships, so the build-time and bundled versions are one artifact (#218).
python -m pip install --require-hashes --only-binary=:all: \
    -r packaging/setuptools-compatibility.txt

# 2. Build the two wheels into packaging/staging/, plus the pinned setuptools wheel the
#    sidecar needs for tMAVEN's `pkg_resources` import (issue #212).
python -m build --wheel --outdir packaging/staging .
python -m pip wheel --no-deps --no-build-isolation -w packaging/staging \
    "git+https://github.com/GonzalezBiophysicsLab/tmaven.git@10f4230b6d13c6d2ad67b05d801696b4a40eff4a"
# Hash-enforced against the one committed source, then re-hashed after staging: a cache
# hit also exits 0, so a stale packaging/staging/ would otherwise be shipped unchecked.
python -m pip download --only-binary=:all: --no-deps --require-hashes \
    -r packaging/setuptools-compatibility.txt -d packaging/staging
python scripts/setup_sidecar.py --verify-setuptools-wheel \
    "packaging/staging/$(python scripts/setup_sidecar.py --print-setuptools-wheel)"

# The gh update verifier (issue #332): download the pinned upstream archive, refuse it unless its
# SHA-256 is the one in packaging/gh-verifier.toml, and stage gh + its notices for extra_files.
python packaging/scripts/stage_gh.py stage --platform "$PLATFORM" --dest packaging/staging/gh

# 3. Render the committed locks to per-platform explicit locks (pin-and-hold).
mkdir -p packaging/locks && cd packaging/locks
conda-lock render -k explicit -p "$PLATFORM" ../../conda-lock.yml && mv "conda-$PLATFORM.lock" "base-$PLATFORM.lock"
conda-lock render -k explicit -p "$PLATFORM" ../../sidecar/conda-lock.yml && mv "conda-$PLATFORM.lock" "sidecar-$PLATFORM.lock"
cd ../..

# 4. Stage the license and export the wheel names the recipe reads.
cp LICENSE packaging/staging/LICENSE.txt
SETUPTOOLS_WHEEL_NAME="$(python scripts/setup_sidecar.py --print-setuptools-wheel)"
export TETHER_VERSION=... TETHER_WHEEL=staging/tether-*.whl TETHER_WHEEL_NAME=... \
       TMAVEN_WHEEL=staging/tmaven-*.whl TMAVEN_WHEEL_NAME=... \
       SETUPTOOLS_WHEEL="staging/${SETUPTOOLS_WHEEL_NAME}" SETUPTOOLS_WHEEL_NAME

# 5. Validate the recipe, then build.
constructor --render packaging/     # offline: selectors + Jinja + YAML
constructor --conda-exe "$(command -v conda-standalone)" --output-dir packaging/dist packaging/
```

`$PLATFORM` is one of `linux-64`, `osx-64`, `osx-arm64`, `win-64` — build on (or for)
the target OS.

## Code signing

Installers are **not OS-code-signed on any platform**, and that is the settled 1.0 position
rather than a pending step: no Authenticode, `productsign` or notarization leg exists in the
release pipeline, and none is waiting on a secret. The integrity anchor is the published
`SHA256SUMS-<platform>.txt` manifests plus the build-provenance attestation over every
installer. The commented-out signing keys in `construct.yaml` are documentation only.
**[ADR-0059](../docs/adr/0059-ship-v1-unsigned-with-provenance-as-the-integrity-anchor.md)**
records the decision; re-applying for OS code signing is tracked in
[#244](https://github.com/bioedca/tether/issues/244).
