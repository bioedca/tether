---
description: "The generated API reference of tether.deposit: the Zenodo client that uploads and publishes a package, and the store of the Zenodo token."
---

# Deposit API (`tether.deposit`)

**Who this page is for.** You write a Python script that deposits a package on Zenodo. This page
is generated from the docstrings of the package, so it always matches the code of this version.
It needs no write access to `bioedca/tether`.

The client sends requests only to the Zenodo site that you select. It reads your token from the
variable `ZENODO_TOKEN` when the variable is set. Else it reads the token of that site from the
credential store of your computer, where `store_token` keeps it. Only `ZenodoClient.publish`
publishes a record, and a published record cannot be deleted.

::: tether.deposit
    options:
      show_root_heading: false
      members: false

::: tether.deposit.zenodo

::: tether.deposit.token_store
