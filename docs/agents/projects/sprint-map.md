<!--
SPDX-FileCopyrightText: 2026 The Tether Authors
SPDX-License-Identifier: GPL-3.0-or-later
-->

# Sprint map

The order in which sprints run, two lanes at a time. It changes only through a desk answer, and the
coordinator that asked for the change edits this page in its own pull request. Copied from the
maintainer's [sprint projects plan](https://claude.ai/artifact/Lt66U4SAuKDhjS5fzqU8Bz) on
2026-12-03. Changed on 2026-12-04 on the maintainer's word in a chat session (#1698): the five
Sprint 0 follow-ups joined A1, and #919 and #1691 were listed outside the waves. Fences are checked
file by file, so a row is a starting point: each wave's coordinators propose the final charters,
and A3, A5 and B4 may each split once.

## Hot spots

The two sprints in a wave never share a hot spot, and only one sprint holds each at a time.

- **H1**: `src/tether/gui/shell.py` and the rest of `src/tether/gui/**`. Lane A always holds it.
- **H2**: `src/tether/cli.py`, `cli_*.py`, `docs/cli.md`.
- **H3**: `mkdocs.yml`, `docs/maintainers/writing-style.md`, the docs workflows,
  `scripts/brand/**`.

## Waves

| Wave | Lane A (holds H1) | Lane B |
|---|---|---|
| 0 | **S0 Projects kit** (solo), done when #1676 closes | — |
| 1 | **A1 GUI ready fixes and service routing**: #1504 first, then #1656 #1463 #1505 #1668 #1669 #1670. Also the Sprint 0 follow-ups, in agent-layer and CI files that no other sprint touches: #1694 first, then #1695 (merged on 2026-12-04) #1697 #1688 #1686 | **B1 Import and geometry** (holds H2): #1662 #1619 #1609 #1436 #1671 #1417 #1667 #1501 #1502; #914 umbrella |
| 2 | **A2 Corrections in the app** (holds H2 for #1496's CLI route): #361 #362 #364 #365 #930 #931 #933 #926 #929 #1496 #604 #619 (sign-off) | **B2 Docs site build** (holds H3): #1545 #1546 #1547 #1548 #186 #1561 |
| 3 | **A3 Ranker curation**: #634 #637 #639 #640 #641 #642 #643 #644 | **B3 Deposit core** (holds H2): #951 #952 #953 #954 #955 #957 (schema, desk approval) #958 #959 #1516 #1666 #656 |
| 4 | **A4 Extraction section GUI**: #351 #352 #354 #645 #917 #1437 #603 | **B4 Analysis and fits core** (holds H2): #934 #937 #938 #939 #941 #943 #944 #946 #947 #659 |
| 5 | **A5 Analysis and deposit GUI**: #377 #662 #935 #940 #942 #945 #1313 #956 #605 | **B5 Docs site design** (holds H3): #1553 to #1560, #1567 to #1572, #1602 #591 #608 |
| 6 | **A6 Demo videos** (needs the GUI stable): #1576 to #1597 | **B6 tMAVEN modelers parity**: #936 #948 #949 #950 (scientific, sign-off) |
| 7 | **R Release acceptance** (solo, maintainer in the loop): #170 #180 #197 #538 #665 #900 #1440 #1441 #1443 #1100 #1244 #1433 #1114 | — |

## Outside the waves

- Trackers close when their children do and are never sprint work: #588 #622 #890 #695 #1598 #613
  #614.
- Parked on outside or hardware blockers: #190 (JOSS), #244 #245 #246 (signing, conda-forge,
  PyPI), #1442, #723 #760 (workstation).
- After `v1.0.0`, by the maintainer's decision of 2026-11-14 on the issue: #919.
- The pinned review dashboard, which a workflow rewrites and no sprint works: #1691.
- Closed by Sprint 0 as superseded: #1672 and #1673.

## Why this order

- Wave 1 holds 8 already-approved issues (#1504 #1656 #1463 #1505 in A1; #1662 #1619 #1609 #1436
  in B1), so the first pair starts with little grooming.
- #1504 runs first in lane A because it rewrites the files most later GUI issues touch.
- The Sprint 0 follow-ups sit in A1 because wave 1 runs first and the test of #1694 can fail CI
  for both lanes. One sprint holds them all, so their files have one owner.
- #1496 sits in A2 because its CLI route needs `cli.py`, which B1 holds in wave 1.
- The docs-site build (B2) comes before the site design (B5) and the videos (A6).
- Deposit (B3) comes early because its schema change needs a desk approval and an ADR.
- Release acceptance runs last and solo because it needs the maintainer and real machines.
