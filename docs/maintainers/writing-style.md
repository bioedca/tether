---
description: "The writing rules for Tether documentation pages, derived from ASD-STE100, with one number for each rule so that a reviewer can cite it."
---

# Writing style for documentation

**Who this page is for.** Anyone who writes or reviews a Tether documentation page. It assumes
you can edit a Markdown file. It needs no write access to `bioedca/tether`.

This guide is **STE-derived**. It takes the writing rules of
[ASD-STE100](https://www.asd-ste100.org/) (Simplified Technical English). It does not adopt the
controlled dictionary of ASD-STE100, because that dictionary is for aerospace maintenance.
Each rule has a number. A reviewer can cite a rule by its number, for example "rule 2".

A test checks the rules that a machine can count. The section [The style budget](#the-style-budget)
tells you how it works. Read your page against each rule before you ask for a review.

## Rule 1. Scope

The rules apply to these files:

- the pages of the documentation site,
- `README.md`, `CONTRIBUTING.md` and `SECURITY.md`,
- each new architecture decision record (ADR).

The rules do not apply to these files:

- the ADRs that are already accepted,
- the product specification ([`docs/PRD.md`](https://github.com/bioedca/tether/blob/main/docs/PRD.md)),
- the agent contract (`AGENTS.md` and the other agent-layer files).

These excluded files stay as they are. Do not rewrite them to obey this guide.

Code, quoted program output and quoted error messages are exempt. Do not change them to obey a
rule. Quote them exactly, in code formatting.

## Rule 2. Sentences

- Write at most 20 words in a sentence that gives a step.
- Write at most 25 words in a sentence that gives a description.
- Give one instruction in each sentence.
- Write about one topic in each paragraph. Write at most six sentences in a paragraph.
- Use a numbered list for steps.
- Use a bulleted list for three or more parallel items.

Count each word that the reader sees. A code span counts as one word.

## Rule 3. Verbs

- Use the imperative for an instruction: "Run", "Open", "Select".
- Use the active voice. Write "Tether writes the file", not "the file is written".
- Use the simple present, the simple past and the simple future. Do not use complex forms
  such as "will have been".

## Rule 4. Words

- Do not use idiom, slang or metaphor. Write "a second check", not "belt-and-braces".
- Do not use Latin abbreviations. Write "for example", not "e.g.". Write "that is", not "i.e.".
  Give the full list, not "etc.".
- Write the article ("a", "an" or "the"). Do not remove it to make a sentence shorter.
- Use American spelling: "color", "analyze", "behavior", "labeled", "artifact". The code, the
  command-line help and most pages already use it.

## Rule 5. One term, one meaning

Use one name for one thing, and use that name every time. The [term list](#term-list) gives the
approved name for each project term. It also gives the names not to use for the same thing.
When you add a term, add it to the term list and to the [glossary](../glossary.md).

## Rule 6. Person

- Write "you" for the reader.
- Write "Tether" for the software.
- Write "the project" for the software and the people who maintain it.
- Do not write "we", "us" or "our".

## Rule 7. Warnings

- Put a warning before the step that it protects.
- Start the warning with the instruction. Then give the reason.

For example: "Run `python scripts/docs_prebuild.py --build` before you push. The `docs-build`
check fails on each warning."

## Rule 8. Page shape

- Write each page in one [Diátaxis](https://diataxis.fr/) mode: tutorial, how-to guide,
  reference or explanation. Do not mix two modes on one page.
- Start each page with a reader statement. The Home page is the one exception, because it only
  sends the reader to other pages.

A reader statement is one paragraph. It starts with the bold lead-in **Who this page is for.**
It then gives three parts:

1. who the reader is,
2. what the reader wants to do,
3. what the page assumes the reader knows.

It can also say what the page does not assume. A page in the "Project & maintainers" group also
names the access to `bioedca/tether` that the reader needs. The reader statement of
[Install Tether](../install.md) is the model.

Link to a Tether source file on `main`: write `blob/main/` and the file path after the
repository address.
Do not link to a commit or to a different branch. A release build points these links at the
release tag.

## Rule 9. Punctuation

- Do not use a semicolon to join two statements. Write two sentences.
- Do not use an em dash to join two statements. Write two sentences.

## Rule 10. References on user pages

A page in the "Using Tether" group refers only to things that its reader can open. Do not
write these on a user page:

- a section of the product specification, such as "PRD §7.8" or "§11.2",
- a milestone label, such as "M3", as a time,
- an issue number,
- the name of a test,
- a name that starts with an underscore.

For each one, do one of these four things:

1. Delete it, if the sentence is complete without it.
2. Write the fact that it stands for. "Since M3" becomes "since version 1.0".
3. Link it to its file in the repository, if the reader can use that file as evidence.
4. Move it to a section for contributors, if only a contributor needs it.

The [Validation & benchmarks](../validation.md) page shows evidence, so it can name tests.
A test in `tests/test_docs_nav_audience.py` checks each item of the list above except the issue
numbers.

## Rule 11. Messages in the application window

This rule is for the text of the application, not for a documentation page. Obey it when you
write a refusal: a message that says Tether did not do what the user asked.

- Write three parts, in this order: what happened, why, and what to do next.
- Use words that the user sees in the window. Name the control to press.
- Put an identifier, a function name, an environment variable or a section of the product
  specification in the details. The details go to the log.

A good example:

```text
No search ran for mol-12.
Why: the project has no feature values.
What to do: press Compute now to compute them.
```

A bad example, because it names a Python function and not a control:

```text
No traces like mol-12: the project has no feature values (run compute_features on it).
```

An empty page shows one line of text and at most one action.

The module `src/tether/gui/messages.py` has a helper for each. `RefusalMessage` holds the three
parts and the details. `show_refusal` shows them on the page, in the status bar or in a dialog,
and writes them to the log. `EmptyState` is the widget for an empty page.
A test in `tests/test_gui_messages.py` fails when a message names a developer word.

## Rule 12. One home for each passage

- Before you write a passage, search the documentation for it. If it exists, link to it.
- Keep the full passage on one page, its home. On each other page, write one sentence and a link
  to the home.
- A warning is the exception. Write it before each step that it protects (rule 7), and link to the
  home for the explanation.

Two copies of a passage drift apart, because a correction reaches only one of them.

## The style budget

The test `tests/test_docs_style_budget.py` counts four things on each nav page and on
`README.md`, `CONTRIBUTING.md` and `SECURITY.md`. The table `docs/style-budget.toml` holds a budget for each count on each page.

| Count | Rule | What the test counts |
|---|---|---|
| `long_share` | Rule 2 | The percentage of sentences over the word limit. The limit is 20 on a `procedure` page and 25 on a `descriptive` page. |
| `semicolons` | Rule 9 | The semicolons in prose. |
| `long_paragraphs` | Rule 2 | The paragraphs of more than six sentences. A list item is not a paragraph. |
| `retired` | Rules 4 and 5 | The uses of a phrase on the `[retired]` list: retired terms, idioms and British spellings. |

The test reads prose only. It does not read code, tables or front matter. It reads headings
only to find retired phrases. A phrase in quotation marks, such as "project store", is a
mention and not a use. The sentence splitter is approximate. It is not a full ASD-STE100
checker.

### Read a failure

A failure names the page, the rule and the count. It is one of two kinds:

1. **Over budget.** Your edit added a long sentence, a semicolon, a long paragraph or a retired
   phrase. The message quotes the first offender on the page. Rewrite the offending text. Do not
   raise the budget.
2. **Well under budget.** Your edit removed one of these things. Lower the budget, as the next
   section tells you.

The test also fails when a nav page has no entry in the table. Add an entry for each new page.

### Lower a budget

1. Run `python tests/test_docs_style_budget.py`. It prints the table with the values measured now.
2. Copy the new values for your page into `docs/style-budget.toml`. Or run the same command with
   `--write`, and then read the diff.
3. Commit the table with the page.

A budget can go down. To raise a budget, write the reason in the pull request. A reviewer must
accept it. A `long_share` that is up to two points under its budget does not fail. The other
counts fail at any value under the budget.

A new page starts as a `descriptive` page. Set `kind = "procedure"` for a tutorial or a how-to
guide. To retire a phrase, add it to the `[retired]` list. The pages that use it then need an
allowance until a sweep removes it.

## Term list

This list holds the approved names of project terms. It starts with the terms that have more
than one name or meaning on the site. [Issue #589](https://github.com/bioedca/tether/issues/589)
applies them to the existing pages. Later issues add terms.

| Term | Use it for | Do not use |
|---|---|---|
| sidecar | The isolated tMAVEN environment in which idealization runs (`envs/sidecar`). | "sidecar" for a file |
| provenance file | The `.provenance.json` file that Tether writes beside an export. | "provenance sidecar" |
| lock file | The `.lock` file that Tether writes beside an open project. | "JSON sidecar", "sidecar `.lock` file" |
| project | The unit of work that you open and save in Tether. | "store" on a user page |
| project file | The `.tether` file that holds a project. | "project store", "store" on a user page |
| store | The HDF5 layout inside a project file. Use it only on the [format reference](../reference/tether-format.md) and on contributor pages. Define it once on each of those pages. | "project store" |
| background-subtracted | The trace layer with the local background removed. Tether stores this layer as `intensity_quantity="corrected"`. | "corrected" in prose for this layer |
| corrected | Only in "corrected FRET": FRET efficiency corrected for leakage (α) and gamma (γ). Write the stored value `corrected` in code formatting only. | "corrected" for background subtraction |
| window | Always with a qualifier: analysis window, aperture window, estimator window, model window (`window_length`), application window or post-synchronization window. The parts of the application window keep their own names: main window, splash window. | a bare "window" |

### Retired phrases

Do not use these phrases in prose. The term list above gives the name to use in their place.
[Issue #592](https://github.com/bioedca/tether/issues/592) plans a style check that reads this
list. The list puts the phrases in code formatting, so that the check does not read them as
prose.

- `provenance sidecar`, `JSON sidecar`, `sidecar .lock file`, `.lock sidecar`
- `project store`
- British spellings: `colour`, `analyse`, `behaviour`, `labelled`, `labelling`, `artefact`,
  `analogue`, `neighbour`, `centre`, `judgement`, `programme`, `grey` and `licence` (the noun)
- The British `-ise` and `-isation` forms of verbs and nouns, such as `normalise`

Text in code formatting, quoted titles of papers and the titles of accepted ADRs keep their own
words.
