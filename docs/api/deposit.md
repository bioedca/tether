---
description: "The generated API reference of tether.deposit: the Zenodo client, the store of the Zenodo token and the deposit metadata record."
---

# Deposit API (`tether.deposit`)

**Who this page is for.** You write a Python script that deposits a package on Zenodo. This page
is generated from the docstrings of the package, so it always matches the code of this version.
It needs no write access to `bioedca/tether`.

The client sends requests only to the Zenodo site that you select. It reads your token from the
variable `ZENODO_TOKEN` when the variable is set. Else it reads the token of that site from the
credential store of your computer, where `store_token` keeps it. `delete_token` removes the
token of a site from each credential store that Tether can use on your computer. Only
`ZenodoClient.publish` publishes a record, and a published record cannot be deleted.

`tether.deposit.token_store.read_token` reads the variable and then the credential store. No
function of Tether reads only the variable. A script that needs only the variable reads
`ZENODO_TOKEN` itself, for example with `os.environ.get("ZENODO_TOKEN")`.

Before the first request, the client checks each file of the package. A link, a path outside the
package and a file of another size are refused. Before an upload sends a file, it also compares
the SHA-256 of the file with the manifest. The manifest gives the text of `README.txt` and no
SHA-256 for it, so the client compares `README.txt` with that text.

The metadata record holds the authors, the title, the licence, the funding, the access and the
related records of a deposit. Its check names the field of each error. Tether applies no
licence by default. An embargo or restricted access closes only the files, and the metadata
stays public.

::: tether.deposit
    options:
      show_root_heading: false
      members: false

::: tether.deposit.zenodo

::: tether.deposit.token_store

::: tether.deposit.metadata
