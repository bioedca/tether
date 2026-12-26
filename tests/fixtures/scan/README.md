# The tMAVEN state scan script of the maintainer

`tmaven_state_scan.py` fits the open dataset of tMAVEN at several state counts and writes one
table of scores. `tests/test_scan_sidecar.py` runs it and compares a model scan of Tether with it
([#937](https://github.com/bioedca/tether/issues/937), ADR-0181).

| | |
|---|---|
| Author | Eduardo Campos-Chávez, the maintainer of Tether |
| Date in the file | 2026-10-16 |
| Written for | tMAVEN 0.3.0 |
| Received | 2026-12-24, from the author |
| License | GPL-3.0-or-later (`tmaven_state_scan.py.license`) |
| SHA-256 | `9e4cd8210fd9b445b7a12aecc6a0a92f52907f914bdd6a1c2c84253321a4cd25` |
| Transformation | none: the bytes are the ones of the author |

The author allowed the file here on 2026-12-23
([record](https://github.com/bioedca/tether/issues/937#issuecomment-8008015474)). It names no
private path and holds no data. Its code style is its own, so `ruff.toml` in this folder leaves it
out, and `.gitattributes` keeps its bytes on each system.

**No numbers of the script are stored.** The test runs the script itself in the tMAVEN sidecar. Its
input is the first 40 molecules of `tests/fixtures/rf2_core_wtprensec_smd.hdf5`, a public trace set
(`tests/fixtures/PROVENANCE.md`). The test makes two changes from outside the file. It seeds the
random streams before each fit, and it sets `OUTPUT_DIR` to a temporary folder.
