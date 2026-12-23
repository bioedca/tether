<!--
SPDX-FileCopyrightText: 2026 The Tether Authors
SPDX-License-Identifier: GPL-3.0-or-later
-->

# Sprint map

The order in which sprints run, up to four lanes at a time. It changes only through a desk answer,
and the coordinator that asked for the change edits this page in its own pull request. Copied from
the maintainer's [sprint projects plan](https://claude.ai/artifact/Lt66U4SAuKDhjS5fzqU8Bz) on
2026-12-03. Changed on 2026-12-04 on the maintainer's word in a chat session (#1698): the five
Sprint 0 follow-ups joined A1, and #919 and #1691 were listed outside the waves. Changed on
2026-12-06 on the maintainer's word in a chat session (#1733): wave 1 was marked done, its eleven
follow-ups joined A2, B2 and B3, #1502 moved to B6, and #914 and #1501 were listed outside the
waves. Changed on 2026-12-09 on the maintainer's answer to the desk card `place-b2-followups`
(#1836): B2 was marked done, and its eight follow-ups joined A3, B3 and B5. Changed on
2026-12-10 on the maintainer's answer to the desk card `place-a2-followups` (#1846): A2 was marked
done, and its three follow-ups joined A3 and B3. Changed on 2026-12-12 on the maintainer's word in
a chat session (#1900): lane C, for CI and test speed, runs as a third lane beside lanes A and B,
with sprints C1 and C2 and the hot spot H4. Changed on 2026-12-12 on the maintainer's word in a
chat session (#1981): lane D, for GUI usability, runs as a fourth lane, with Sprint D1, and
lanes A and D share the hot spot H1 file by file. Changed on 2026-12-12 on the maintainer's
answer to the desk card `a3-place-followups` (#2002): A3 was marked done, #1763 was recorded in A3
as the maintainer moved it there from B3 on 2026-12-10, and A3's 18 follow-ups joined A4, A5 and
C2. Changed on 2026-12-14 on the maintainer's answer to the desk card `b3-place-followups`
(#2024): B3 was marked done, and its 15 follow-ups joined A4, B4 and A5. Changed on 2026-12-23 on
the maintainer's answers to the desk cards `c1-place-followups`, `c1-place-followups-2`,
`c1-place-followups-3` and `c1-place-followups-4` (#2077): C1 was marked done, #2074 returned from
charter #1917 to the pool, and C1's six follow-ups outside its charter joined C2. Fences are
checked file by file, so a row is a starting point: each wave's coordinators propose the final
charters, and A3, A5 and B4 may each split once.

## Hot spots

No two sprints in a wave share a hot spot, and only one sprint holds each at a time. H1 is the one
exception: lanes A and D share it file by file.

- **H1**: `src/tether/gui/shell.py` and the rest of `src/tether/gui/**`. Lanes A and D share it
  file by file. Each charter names the GUI modules and the GUI test modules it holds. Neither
  charter lists a glob over `src/tether/gui/**`, `tests/test_gui_*.py` or `tests/test_shell*.py`
  while the other is open. `src/tether/gui/shell.py` has one holder at a time: lane A while
  Sprint A3 is open, and then lane D while Sprint D1 is open.
- **H2**: `src/tether/cli.py`, `cli_*.py`, `docs/cli.md`.
- **H3**: `mkdocs.yml`, `docs/maintainers/writing-style.md`, the docs workflows,
  `scripts/brand/**`.
- **H4**: the `test` job of `.github/workflows/ci.yml`, `tests/skip_budget.toml` and
  `scripts/check_skips.py`. Lane C holds it.

## Waves

| Wave | Lane A (shares H1) | Lane B | Lane C (holds H4) | Lane D (shares H1) |
|---|---|---|---|---|
| 0 | **S0 Projects kit** (solo), done when #1676 closes | — | — | — |
| 1 | **A1 GUI ready fixes and service routing**, done on 2026-12-06 when charter #1702 closed, all 11 of its issues merged: #1504 first, then #1656 #1463 #1505 #1668 #1669 #1670. Also the Sprint 0 follow-ups, in agent-layer and CI files that no other sprint touches: #1694 first, then #1695 (merged on 2026-12-04) #1697 #1688 #1686 | **B1 Import and geometry** (held H2), done on 2026-12-06 when charter #1703 closed, all six of its issues merged: #1662 #1619 #1609 #1436 #1671 #1667. Not in its charter: #1417, which closed on 2026-12-05 before it, and #1501 #1502 and the umbrella #914, which now have their own places below | — | — |
| 2 | **A2 Corrections in the app** (held H2 for #1496's CLI route), done on 2026-12-10 when charter #1739 closed, all 47 of its issues merged: #361 #362 #364 #365 #930 #931 #933 #926 #929 #1496 #604 #619 (sign-off). Also the wave 1 follow-ups that need H2: #1704 #1730 #1727, then #1729 after #1730. Also the 31 follow-ups the charter added in versions 3 to 10: #1755 #1757 #1758 #1761 #1765 #1768 #1769 #1770 #1771 #1772 #1773 #1774 #1775 #1776 #1777 #1778 #1784 #1785 #1786 #1787 #1788 #1791 #1795 #1796 #1803 #1804 #1809 #1820 #1822 #1828 #1840. Not in its charter: #1800, the Greptile budget variables, merged under its own desk cards, and #1807, closed as won't-fix on the desk | **B2 Docs site build** (held H3), done on 2026-12-09 when charter #1740 closed, all ten of its issues merged: #1545 #1546 #1547 #1548 #186 #1561. Also the wave 1 follow-ups in files that no other sprint of the wave touches: #1720 #1722 #1723 #1731 | — | — |
| 3 | **A3 Ranker curation**, done on 2026-12-13 when charter #1850 closed, all 12 of its issues settled and 11 of them merged: #634 #637 #639 #640 #641 #642 #643 #644. Also the A2 follow-ups, macOS test flakes in H1: #1833 #1825. Also the A2 follow-up that edits the files of #634, moved here from B3 by the maintainer: #1763. Also the B2 follow-up in agent-layer files that no other sprint touches, #1767, closed on the desk as done by the budget variables of #1800 | **B3 Deposit core** (held H2), done on 2026-12-14 when charter #1851 closed, all 20 of its issues merged: #951 #952 #953 #954 #955 #957 (schema, desk approval) #958 #959 #1516 #1666 #656. Also the wave 1 follow-ups that need H2 or a decision of the maintainer: #1721 #1725 #1726. Also the B2 follow-ups in files that no sprint of wave 3 holds: #1744 first, then #1759 #1762, and #1834. Also #1862 and #1868, which the charter added in its versions 2 and 3 | **C1 CI and test speed**, done on 2026-12-23 when charter #1917 closed, all 21 of its issues settled and 20 of them merged: #1901 #1910 #1902 #1906 #1907 #1903 #1904 #1905 #1908 #1909. Also the eleven follow-ups the charter added in versions 4 to 10: #1997 #2069 #2009 #2027 #2008 #2007 #2076 #2085 #2118 #2122 merged, and #2074 returned to the pool with a note and has its place in C2. Not in its charter: #1900, the lane C rules, merged under its own desk card; and two lone items in its files, merged on 2026-12-23: PR #2123, the macOS and Linux legs as six pytest processes in turn (ADR-0176), and #2125, a keyboard-focus leak between GUI tests | **D1 GUI usability**, charter #1982: #1923 to #1960 and #1962 to #1980. First its twelve Prepare-page issues, #1940 #1942 #1943 #1944 #1945 #1946 #1947 #1948 #1949 #1950 #1951 #1952; then a charter change hands `extraction.py`, `import_page.py` and `calibration.py` to A4. Runs beside waves 3 and 4 |
| 4 | **A4 Extraction section GUI**: #351 #352 #354 #645 #917 #1437 #603. Also the A3 follow-ups in project files that B3 holds in wave 3: #1869 #1871 #1872 #1891. Also the B3 follow-ups in `export.py`, `_guarded_publish.py` and the deposit metadata record: #1874 #1881 #1989 #1995 | **B4 Analysis and fits core** (holds H2): #934 #937 #938 #939 #941 #943 #944 #946 #947 #659. Also the B3 follow-ups in the package, the deposit modules and H2: #1853 (after #934 and #943) #1899; #1921 first, then #1922 #1996 #2006; #1993; #1878 #1879 #1882 | **C2 GUI test speed and the time budget**: #1911 first, then #1912 #1913 #1914 #1916, then #1915. Also the A3 follow-up in GUI test time on macOS: #1886. Also the C1 follow-ups: #2037 first, then #2075; #2010; #2089 beside #1912, #2094 beside #2089, and #2074 after #2089. Its charter names exact GUI test files that the lane A and lane D sprints of its wave do not hold | D1, while it runs |
| 5 | **A5 Analysis and deposit GUI**: #377 #662 #935 #940 #942 #945 #1313 #956 #605. Also the A3 follow-ups in GUI modules that D1 holds through wave 4: #1870 #1883 #1884 #1885 #1892 #1893 #1894 #1895 #1897 #1898 #1920 #1992 #1994. Also the B3 follow-up that waits for #956: #1854 | **B5 Docs site design** (holds H3): #1553 to #1560, #1567 to #1572, #1602 #591 #608. Also the B2 follow-ups in the docs build, page front matter and H3: #1766 #1831 #1835 | — | — |
| 6 | **A6 Demo videos** (needs the GUI stable): #1576 to #1597 | **B6 tMAVEN modelers parity**: #936 #948 #949 #950 (scientific, sign-off). Also #1502 (holds H2), after #1437 | — | — |
| 7 | **R Release acceptance** (solo, maintainer in the loop): #170 #180 #197 #538 #665 #900 #1440 #1441 #1443 #1100 #1244 #1433 #1114 | — | — | — |

## Outside the waves

- Trackers close when their children do and are never sprint work: #588 #622 #890 #695 #1598 #613
  #614, and #914, the umbrella whose three parts have merged.
- Parked on outside or hardware blockers: #190 (JOSS), #244 #245 #246 (signing, conda-forge,
  PyPI), #1442, #723 #760 (workstation).
- After `v1.0.0`, by the maintainer's decision of 2026-11-14 on the issue: #919.
- After `v1.0.0`, by the maintainer's decision of 2026-11-27 on the issue: #1501.
- The pinned review dashboard, which a workflow rewrites and no sprint works: #1691.
- Waiting for a decision of the maintainer on its rules, and in no sprint until then: #1961.
- Closed by Sprint 0 as superseded: #1672 and #1673.

## Why this order

- Wave 1 holds 8 already-approved issues (#1504 #1656 #1463 #1505 in A1; #1662 #1619 #1609 #1436
  in B1), so the first pair starts with little grooming.
- #1504 runs first in lane A because it rewrites the files most later GUI issues touch.
- The Sprint 0 follow-ups sit in A1 because wave 1 runs first and the test of #1694 can fail CI
  for both lanes. One sprint holds them all, so their files have one owner.
- #1496 sits in A2 because its CLI route needs `cli.py`, which B1 holds in wave 1.
- The wave 1 follow-ups go where their files are held. #1704 #1730 #1727 and #1729 need `cli.py`
  or `docs/cli.md`, and A2 is the only sprint of wave 2 that holds H2. #1730 gives a wrong result,
  so it does not wait for wave 3.
- #1720 #1722 and #1723 sit in B2 because they are write-safety fixes in
  `src/tether/project/lock.py`, `_guarded_publish.py` and `export.py`, which no other sprint of
  wave 2 touches. #1731 sits there because B2 is the docs sprint of the wave.
- #1721 #1725 and #1726 sit in B3 because each needs a decision of the maintainer first. #1721 and
  #1725 also need H2, and #1721 follows the two fixes of B2 in `lock.py`.
- #1744 #1759 and #1762 sit in B3 because they are in `_guarded_publish.py`, `lock.py` and their
  tests, the write-safety files of #1720 and #1722, which no sprint of wave 3 holds. #1744 goes
  first: #1762 changes the same function and #1759 the same test module. #1834 sits beside them
  because no sprint of wave 3 edits `docs/compatibility.md`.
- #1767 sits in A3 because `greptile_usage.py` and its tests are agent-layer files that no other
  sprint touches, as A1 took the Sprint 0 follow-ups.
- #1763 sits in A3. The map put it in B3 first, because it adds the table export's provenance
  sidecar in `export.py` and the published provenance schema. The maintainer moved it to A3 on
  2026-12-10 in a chat session, because it and #634 edit the same three files:
  `src/tether/project/export.py`, `docs/reference/exports.md` and `tests/test_export_tables.py`.
- #1825 and #1833 sit in A3 because they are macOS test flakes in GUI modules (H1), which lane A
  holds in wave 3. A3 takes #1833 first, beside #1825, because #1828's fix (PR #1839) found a
  likely shared cause.
- #1869 sits in A4 because it edits `extract.py`, which B3 holds in wave 3. A4 is the extraction
  sprint of wave 4, and no other sprint of wave 4 holds its files. Its fix amends ADR-0165
  (decision 8).
- #1871 and #1891 sit in A4 because each needs `lock.py`, which B3 holds in wave 3. No other
  sprint of wave 4 holds their files, and none of them is in D1's fence.
- #1872 sits in A4 because it edits `export.py` and its tests, which are not in D1's fence and
  which no other sprint of wave 4 holds. Its grooming must settle the ADR question.
- #1886 sits in C2 because it is GUI test time on the macOS runner. Lane C holds the `test` job
  (H4), C1 holds `tests/conftest.py`, and C2 is the GUI test speed sprint.
- #1870 #1883 #1884 #1885 #1892 #1893 #1894 #1895 #1897 #1898 #1920 #1992 and #1994 sit in A5
  because each needs `shell.py` or another GUI module in D1's fence (#1884 needs only
  `curation.py`). D1 holds those modules through wave 4, so A5 is the next lane A sprint that can
  hold them.
- #1874 #1881 #1989 and #1995 sit in A4. #1874 and #1989 need `project/export.py`, which A4 holds
  in wave 4 for #1872, and #1989 also needs `docs/reference/exports.md`. #1874 and #1881 edit
  `_guarded_publish.py`, the write-safety helper beside `lock.py`, which A4 holds for #1871 and
  #1891, so they go one after the other. #1989 must merge before the Deposit section (#956, A5)
  saves a deposit metadata record, and A4 runs before A5. #1995 edits the test module of #1989.
- #1853 and #1899 sit in B4. #1853 waits for #934 and #943, which are in B4, as the exit criteria
  of charter #1851 ask. #1899 edits the same package modules, and its item 3 needs a decision of
  the maintainer, which B4's coordinator asks.
- #1921 #1922 #1993 #1996 and #2006 sit in B4 because they are the deferred findings of the
  deposit chain, in `src/tether/deposit/**`, `project/deposits.py`, `services/deposit.py` and
  `cli_deposit.py`, which no other sprint of wave 4 holds. #1996 and #2006 need H2, and four of
  them edit `deposit/zenodo.py`, so one sprint holds them: #1921 first, then #1922, #1996 and
  #2006 one after the other.
- #1878 #1879 and #1882 sit in B4 because each needs `docs/cli.md` (H2), which B4 holds in
  wave 4, and #1878 and #1882 also need a `cli_*.py` module. Each declares "maintainer decision
  required", so B4's coordinator asks. #1878 and #1879 edit the same service module, one after
  the other. Item 5 of #1878 needs `gui/factor_review.py`, which D1 holds through wave 4: B4
  asks for it on the desk or moves item 5 to an issue for A5. If the decision on item 2 of #1882
  changes the publish path in `project/extract.py` or `project/export.py`, B4 asks on the desk,
  because A4 holds them.
- #1854 sits in A5 because it gives the deposit procedure in the application, which waits for
  the Deposit section (#956) in A5, as the exit criteria of charter #1851 ask.
- #1766 #1831 and #1835 sit in B5 because B5 holds H3 next: #1766 is in the docs build, #1835 in
  `scripts/brand/**`, and #1831 adds front matter to the guide pages, as #1567 does.
- #1502 sits in B6 because it waits for #1437 (A4) and needs H2, which no sprint holds in wave 6.
- The docs-site build (B2) comes before the site design (B5) and the videos (A6).
- Deposit (B3) comes early because its schema change needs a desk approval and an ADR.
- Release acceptance runs last and solo because it needs the maintainer and real machines.
- Lane C runs beside lanes A and B because its first sprint, C1, edits CI and test files that no
  sprint of wave 3 holds. C2 follows C1 because its GUI test work waits for C1's parallel workers
  (#1904). Lanes A and D hold the GUI test files, so C2's charter names only files that the
  lane A and lane D sprints of its wave do not hold, and the fence check enforces it.
- #2037 sits in C2 because it is the GUI crash that keeps the Linux test leg out of parallel
  workers, and lane C owns that leg (H4). C2 can hold `tests/conftest.py`, and a fix in
  `import_page.py` or `shell.py` is a desk question to the sprint that holds them then.
- #2075 sits in C2 after #2037 because it moves the Linux leg into workers once #2037 is fixed, in
  the `test` job that lane C holds (H4).
- #2010 sits in C2 because it is a GUI test that fails now and then on the serial Windows leg, C2
  is lane C's GUI test sprint, and no sprint of wave 4 lists that module. A fix in
  `ranker_panel.py`, which D1 holds through wave 4, is a desk question to D1.
- #2089 sits in C2 beside #1912 because it is GUI test time on the macOS runner, like #1886, and it
  edits the module of #1912, so one sprint holds both, one after the other. C2's charter takes
  `tests/test_gui_theme.py` and `theme.py` only once D1's charter no longer lists them, or asks on
  the desk.
- #2094 sits in C2 beside #2089 because the serial macOS test leg nearly doubled while C1 ran and
  finishes 11 minutes under its 150-minute limit (the maintainer's answer on `c1-checkpoint`). It is
  GUI test time on the macOS runner, like #1886, #1912 and #2089, and lane C owns that leg (H4).
- #2074 sits in C2 after #2089 because it moves the macOS test leg into workers, in the `test` job
  that lane C holds (H4), and its first macOS runs in workers (PR #2088) failed the splash test and
  were no faster (the maintainer's answer on `c1-2074-macos-slow`, "hold"). It returned from
  charter #1917 with its claim released and PR #2088 closed with its head named.
- Lane D runs beside the other lanes because its sprint, D1, holds 57 small issues from a
  hands-on run of the application (#1923 to #1980), each in one or two GUI modules. A new user
  meets most of them on the first run, so they do not wait for the later waves of lane A.
- Lanes A and D share H1 file by file because the fence check compares globs: two charters that
  name different files do not overlap. D1 takes its Prepare-page issues first and then hands
  `extraction.py`, `import_page.py` and `calibration.py` to A4, so A4 builds on the tidied page.
  A4 starts meanwhile on the mapping page (#917) and its guide (#603). D1 holds `shell.py` after
  A3 because 29 of its issues edit that file (the maintainer's decisions of 2026-12-12).
- #1961 is outside the waves because it adds rules that classify molecules, a scientific choice
  that the maintainer has not made yet.
