---
description: "The generated API reference of tether.idealize: the tMAVEN sidecar driver, the standalone hand-off and parity checks."
---

# Idealization API (`tether.idealize`)

**Who this page is for.** You write a Python script that calls `tether.idealize`. This page is
generated from the docstrings of the package, so it always matches the code of this version.
It needs no write access to `bioedca/tether`.

These functions fit an SMD file. To fit molecules of a project, call
[`idealize_molecules`][tether.project.idealize.idealize_molecules]. Its `molecule_ids` argument
selects each molecule by its unique `molecule_id`. Its `molecule_keys` argument also takes every
other molecule with the same `molecule_key`. To choose the molecules of a condition as
`tether idealize` does, call [`fit_scope`][tether.services.idealize.fit_scope].

::: tether.idealize
    options:
      show_root_heading: false
      members: false

::: tether.idealize.driver

::: tether.idealize.matcher

::: tether.idealize.parity

::: tether.idealize.smd

::: tether.idealize.supervisor
