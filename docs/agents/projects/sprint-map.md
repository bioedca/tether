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
charter #1917 to the pool, and C1's six follow-ups outside its charter joined C2. Changed on
2026-12-24 on the maintainer's answers to the desk cards `next-sprints-lineup` (version 2) and
`d1-place-followups` (#2156): D1 was marked done and its follow-ups were placed, A4, B4, C2 and the
new sprint D2 were set to run in parallel in wave 4, and A5 moved to lane B of wave 5. Changed on
2026-12-30 on the maintainer's answer to the desk card `d2-sprint-map` (#2635): D2 was marked done,
its ten follow-ups outside its charter and #2158 were placed in A5 or outside the waves, and A5 was
set to hold `shell.py` next. Changed on 2026-12-30 on the maintainer's answer to the desk card
`a4-sprint-map` (#2653): A4 was marked done, #665 left Sprint R, and A4's eleven follow-ups outside
its charter joined A5 and B5. Changed on 2026-12-31 on the maintainer's answers to the desk cards
`b4-sprint-map` and `b4-2660-place` (#2659): B4 was marked done, and its 28 follow-ups outside its
charter were placed in A5, B5 and B6. Changed on 2026-12-31 on the maintainer's answer to the desk
card `c2-sprint-map` (#2664): C2 was marked done, its follow-up #2663 joined A5, and A5 was set to
hold H4 next. Changed on 2027-01-01 on the maintainer's answers to the desk cards `wave5-lineup` and
`d3-sprint-map` (#2668): B5, A5, B6 and the new sprint D3 were set to run in parallel in wave 5. D3
is the one split of A5. B6 and the demo videos of A6 moved there from wave 6. Fences are checked
file by file, so a row is a starting point: each wave's coordinators propose the final charters. A3
and B4 may each split once, and A5 has used its one split.

## Hot spots

No two sprints in a wave share a hot spot, and only one sprint holds each at a time. H1 is the one
exception: lanes A, B and D share it file by file.

- **H1**: `src/tether/gui/shell.py` and the rest of `src/tether/gui/**`. Lanes A, B and D share it
  file by file. In wave 5, Sprint A5 holds `src/tether/gui/analysis_section.py` and the other GUI
  modules that its charter names, and Sprint D3 holds `src/tether/gui/shell.py` and the other GUI
  modules that its charter names. Each charter names the GUI modules and the GUI test modules it
  holds. None of these charters lists a glob over `src/tether/gui/**`, `tests/test_gui_*.py` or
  `tests/test_shell*.py` while another of them is open. `src/tether/gui/shell.py` has one holder at
  a time: Sprint D2 held it until charter #2179 closed, and Sprint D3 holds it from the day its
  charter opens. Between the two it has no holder. Other sprints ask for lines in it as exact
  patches on the desk.
- **H2**: `src/tether/cli.py`, `cli_*.py`, `docs/cli.md`. Sprint A5 holds it in wave 5.
- **H3**: `mkdocs.yml`, `docs/maintainers/writing-style.md`, the docs workflows, `scripts/brand/**`.
  Sprint B5 holds it in wave 5.
- **H4**: the `test` job of `.github/workflows/ci.yml`, `tests/skip_budget.toml`,
  `scripts/check_skips.py`, `tests/time_budget.toml` and `scripts/check_test_times.py`. Lane C held
  it until Sprint C2 ended. Sprint D3 holds it next, with `tests/conftest.py`, from the day its
  charter opens. Until then it has no holder, and a sprint that needs lines there asks for them on
  the desk, as before.

## Waves

| Wave | Lane A (shares H1) | Lane B (shares H1) | Lane C (held H4 until C2 ended) | Lane D (shares H1) |
|---|---|---|---|---|
| 0 | **S0 Projects kit** (solo), done when #1676 closes | — | — | — |
| 1 | **A1 GUI ready fixes and service routing**, done on 2026-12-06 when charter #1702 closed, all 11 of its issues merged: #1504 first, then #1656 #1463 #1505 #1668 #1669 #1670. Also the Sprint 0 follow-ups, in agent-layer and CI files that no other sprint touches: #1694 first, then #1695 (merged on 2026-12-04) #1697 #1688 #1686 | **B1 Import and geometry** (held H2), done on 2026-12-06 when charter #1703 closed, all six of its issues merged: #1662 #1619 #1609 #1436 #1671 #1667. Not in its charter: #1417, which closed on 2026-12-05 before it, and #1501 #1502 and the umbrella #914, which now have their own places below | — | — |
| 2 | **A2 Corrections in the app** (held H2 for #1496's CLI route), done on 2026-12-10 when charter #1739 closed, all 47 of its issues merged: #361 #362 #364 #365 #930 #931 #933 #926 #929 #1496 #604 #619 (sign-off). Also the wave 1 follow-ups that need H2: #1704 #1730 #1727, then #1729 after #1730. Also the 31 follow-ups the charter added in versions 3 to 10: #1755 #1757 #1758 #1761 #1765 #1768 #1769 #1770 #1771 #1772 #1773 #1774 #1775 #1776 #1777 #1778 #1784 #1785 #1786 #1787 #1788 #1791 #1795 #1796 #1803 #1804 #1809 #1820 #1822 #1828 #1840. Not in its charter: #1800, the Greptile budget variables, merged under its own desk cards, and #1807, closed as won't-fix on the desk | **B2 Docs site build** (held H3), done on 2026-12-09 when charter #1740 closed, all ten of its issues merged: #1545 #1546 #1547 #1548 #186 #1561. Also the wave 1 follow-ups in files that no other sprint of the wave touches: #1720 #1722 #1723 #1731 | — | — |
| 3 | **A3 Ranker curation**, done on 2026-12-13 when charter #1850 closed, all 12 of its issues settled and 11 of them merged: #634 #637 #639 #640 #641 #642 #643 #644. Also the A2 follow-ups, macOS test flakes in H1: #1833 #1825. Also the A2 follow-up that edits the files of #634, moved here from B3 by the maintainer: #1763. Also the B2 follow-up in agent-layer files that no other sprint touches, #1767, closed on the desk as done by the budget variables of #1800 | **B3 Deposit core** (held H2), done on 2026-12-14 when charter #1851 closed, all 20 of its issues merged: #951 #952 #953 #954 #955 #957 (schema, desk approval) #958 #959 #1516 #1666 #656. Also the wave 1 follow-ups that need H2 or a decision of the maintainer: #1721 #1725 #1726. Also the B2 follow-ups in files that no sprint of wave 3 holds: #1744 first, then #1759 #1762, and #1834. Also #1862 and #1868, which the charter added in its versions 2 and 3 | **C1 CI and test speed**, done on 2026-12-23 when charter #1917 closed, all 21 of its issues settled and 20 of them merged: #1901 #1910 #1902 #1906 #1907 #1903 #1904 #1905 #1908 #1909. Also the eleven follow-ups the charter added in versions 4 to 10: #1997 #2069 #2009 #2027 #2008 #2007 #2076 #2085 #2118 #2122 merged, and #2074 returned to the pool with a note and has its place in C2. Not in its charter: #1900, the lane C rules, merged under its own desk card; and two lone items in its files, merged on 2026-12-23: PR #2123, the macOS and Linux legs as six pytest processes in turn (ADR-0176), and #2125, a keyboard-focus leak between GUI tests | **D1 GUI usability**, done on 2026-12-24 when charter #1982 closed, all 62 of its issues settled and 58 of them merged: #1923 to #1940, #1942 to #1952, #1954 to #1960 and #1963 to #1980. Also the follow-ups the charter added: #2063 #2132 #2133 #2135 merged. Returned to the pool with a note, each with its own place below: #1941 #1953 #1962, and the added follow-up #2134 |
| 4 | **A4 Prepare and extraction**, done on 2026-12-31 when charter #2160 closed, all 39 of its issues settled and 38 of them merged: #351 #352 #354 #645 #917 #1437 #603. Also the A3 follow-up in the extraction code: #1869. Also the D1 follow-ups in the extraction page and the Import dock: #1953 (after #352) #2022 #2041 #2054 #2055 #2151. Also #1913 (from C2, after #1911), closed on its measurement with no pull request, and #665. Also the 23 follow-ups that the charter took: #2198 #2199 #2200 #2205 #2218 #2226 #2228 #2229 #2232 #2244 #2300 #2318 #2322 #2349 #2366 #2373 #2396 #2408 #2415 #2479 #2503 #2531 #2551 | **B4 Analyze, fits, project and deposit core** (held H2), done on 2026-12-31 when charter #2161 closed, all 80 of its issues merged: #934 #937 #938 #939 #941 #943 #944 #946 #947 #659. Also #377 and #662, from A5. Also the B3 follow-ups in the package, the deposit modules and H2: #1853 (after #934 and #943) #1899; #1921 first, then #1922 #1996 #2006; #1993; #1878 #1879 #1882. Also the A3 and B3 follow-ups in project files, from A4: #1871 #1872 #1891 #1874 #1881 #1989 #1995. Also the A3 follow-up in Analyze, from A5: #1894, and then #1962, returned from D1. Also the D1 follow-ups in Analyze and its code: #2064 #2081 #2121 #2149 #2150. Also the 44 follow-ups that the charter took: #2183 #2192 #2195 #2202 #2204 #2209 #2210 #2217 #2221 #2222 #2225 #2259 #2302 #2306 #2314 #2317 #2319 #2321 #2323 #2350 #2352 #2370 #2380 #2388 #2406 #2407 #2410 #2411 #2431 #2445 #2454 #2459 #2487 #2492 #2498 #2537 #2557 #2561 #2578 #2586 #2592 #2600 #2618 #2623 | **C2 GUI test speed and the time budget**, done on 2026-12-31 when charter #2098 closed, all 24 of its issues settled and 19 of them merged: #2154 first; #2095 #2096 #1886 #2037; #2094 #2089 #1911 #1914 after #2095; #1912 beside #2089; #2074 after #2089; #2075 after #2037, then #1916; #2097 after #2074 and #2075; #1915 last. Also the nine follow-ups that the charter took: #2231 #2262 #2264 #2359 #2506 #2544 #2547 #2552 #2602. Closed on their measurements with no pull request: #1886 #1912 #1914 #2089 #2547 | **D2 Curate and window fixes** (held `shell.py` after D1), done on 2026-12-30 when charter #2179 closed, all 133 of its issues merged: the A3 follow-ups in GUI modules, from A5: #1870 #1883 #1884 #1885 #1892 #1893 #1895 #1897 #1898 #1920 #1992 #1994. Also the D1 follow-ups: #2134, returned from D1; #2020 #2038 #2039 #2059 #2061 #2068 #2084 #2090 #2092 #2108 #2130; #2139 (after PR #2137) #2152; #2140 #2141 #2142 #2143 #2144 #2145 #2146 #2147 #2148; #2153; #2155 (after #2132 and #2133). Also the 96 follow-ups that the charter took: #2159 #2187 #2188 #2189 #2190 #2194 #2196 #2197 #2201 #2207 #2211 #2223 #2224 #2227 #2246 #2258 #2260 #2263 #2265 #2267 #2271 #2272 #2273 #2277 #2278 #2288 #2289 #2290 #2299 #2305 #2313 #2320 #2325 #2328 #2332 #2335 #2340 #2345 #2346 #2347 #2348 #2360 #2364 #2368 #2372 #2374 #2379 #2382 #2386 #2389 #2391 #2398 #2399 #2403 #2409 #2413 #2416 #2422 #2426 #2439 #2440 #2449 #2452 #2463 #2469 #2471 #2472 #2474 #2475 #2478 #2489 #2500 #2504 #2510 #2512 #2513 #2514 #2520 #2524 #2527 #2529 #2534 #2535 #2541 #2556 #2559 #2560 #2569 #2571 #2574 #2579 #2585 #2590 #2591 #2603 #2610 |
| 5 | **B5 Docs site design and demo videos** (holds H3): #1553 #1554 #1555 #1557 #1556 #1558 #1559 #1560 #1567 #1568 #1572 #1569 #1570 #1571 #591 #608 #1602. Also the B2 follow-ups in the docs build, page front matter and H3: #1766 #1831 #1835. Also the A4 follow-up in the README and the home page: #2645. Also the B4 follow-ups in `docs/citing.md` and in the test of the privacy page: #2185 and, from A5, #2203. Also the demo videos, from A6, and third in this list the release-acceptance page, from R: #1576 #1577 #1440 #1579 #1580 #1581 #1582 #1589 #1578 #1583 #1584 #1585 #1586 #1587 #1588 #1592 #1593 #1594 #1595 #1596 #1597 #1590 #1591 | **A5 Analysis and deposit GUI** (holds H2), after B4 and split once, into A5 and D3: #2652 #2632 #935 #945 #940 #942 #1313 #956 #1854 #605; in results and the deposit package, #2657, #2546 (with #935) and #2432 (with #956); in the figures of Analyze and their exports, #2656 #2638 #2624 #2640 #2619 #2621 #2641 #2620 #2613 #2315 #2614; in the commands, #2626, then #2654, then #2658, from B6; the convert step #1502, from B6; in the PRD, #2646, from B5; and in tests, #2589. Outside its charter: #2400, which PR #2294 fixed, until the maintainer closes it | **B6 tMAVEN modelers parity**, from wave 6: #936 #948 #949 #950 (scientific, sign-off). Also the B4 follow-up #2186 (a decision of the maintainer on the method) | **D3 Window, Prepare and test fixes** (holds `shell.py` after D2, and H4 after C2), the split of A5: #2667 early, when the merge queue is empty; #2660 #2483 #2438 #2625 #2455; in `src/tether/services/ranking.py` and the Ranker dock, #2580 and #2651, then #2633, with #2464 and #2158 beside them; #2430 #2634 #2642 #2644 #2647 #2648 #2649 #2650 #2639 #2482 #2220 #2433; #1941, from outside the waves, after #1502; and #2663, last |
| 6 | — | — | — | — |
| 7 | **R Release acceptance** (solo, maintainer in the loop): #170 #180 #197 #538 #900 #1441 #1443 #1100 #1244 #1114 | — | — | — |

## Outside the waves

- Trackers close when their children do and are never sprint work: #588 #622 #890 #695 #1598 #613
  #614, and #914, the umbrella whose three parts have merged.
- Parked on outside or hardware blockers: #190 (JOSS), #244 #245 #246 (signing, conda-forge,
  PyPI), #1442, #723 #760 (workstation).
- After `v1.0.0`, by the maintainer's decision of 2026-11-14 on the issue: #919.
- After `v1.0.0`, by the maintainer's decision of 2026-11-27 on the issue: #1501.
- The pinned review dashboard, which a workflow rewrites and no sprint works: #1691.
- Waiting for a decision of the maintainer on its rules, and in no sprint until then: #1961.
- After `v1.0.0`, from D2: #2451. Its tooltip hides HTML tags in the name of an unknown feature, and
  no feature that Tether writes has such a name.
- Parked on #245, the conda-forge package, from D2: #2597. `environment.yml` allows versions of
  pyqtgraph with which the Trace dock does not open, but only the lock is used today. A change of
  the base lock before #245 can take it along.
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
- #1871 and #1891 sit in B4 because each needs `lock.py`, which B4 holds in wave 4. They moved
  there from A4 with the other project-file follow-ups, so one sprint holds the write-safety files.
- #1872 sits in B4 because it edits `export.py` and its tests. `export.py` joins B4's fence when
  D1 closes. Its grooming must settle the ADR question.
- #1886 sits in C2 because it is GUI test time on the macOS runner. Lane C holds the `test` job
  (H4), C1 holds `tests/conftest.py`, and C2 is the GUI test speed sprint.
- #1870 #1883 #1884 #1885 #1892 #1893 #1895 #1897 #1898 #1920 #1992 and #1994 sit in D2 because
  each needs `shell.py` or another GUI module that D2 holds (#1884 needs only `curation.py`). They
  waited in A5 while D1 held those modules, and D2 takes them as soon as D1 closes. #1883 follows
  #1891 (B4).
- #1874 #1881 #1989 and #1995 sit in B4. #1874 and #1989 need `project/export.py`, which B4 holds
  for #1872, and #1989 also needs `docs/reference/exports.md`. #1874 and #1881 edit
  `_guarded_publish.py`, the write-safety helper beside `lock.py`, which B4 holds for #1871 and
  #1891, so they go one after the other. A line of #1874 in `project/extract.py` is a desk
  question to A4. #1989 must merge before the Deposit section (#956, A5) saves a deposit metadata
  record, and B4 runs before A5. #1995 edits the test module of #1989.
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
  the other. Item 5 of #1878 needs `gui/factor_review.py`, which D2 holds in wave 4: B4 asks for
  it on the desk or moves item 5 to an issue for D2. If the decision on item 2 of #1882 changes
  the publish path in `project/extract.py`, B4 asks on the desk, because A4 holds it.
- #1854 sits in A5 because it gives the deposit procedure in the application, which waits for
  the Deposit section (#956) in A5, as the exit criteria of charter #1851 ask.
- #1766 #1831 and #1835 sit in B5 because B5 holds H3 next: #1766 is in the docs build, #1835 in
  `scripts/brand/**`, and #1831 adds front matter to the guide pages, as #1567 does.
- #1502 sits in A5 because it needs H2, which A5 holds in wave 5. #1437 (A4), which it waited for,
  has merged.
- The docs-site build (B2) comes before the site design and the demo videos (B5).
- Deposit (B3) comes early because its schema change needs a desk approval and an ADR.
- Release acceptance runs last and solo because it needs the maintainer and real machines.
- Lane C runs beside lanes A and B because its first sprint, C1, edits CI and test files that no
  sprint of wave 3 holds. C2 follows C1 because its GUI test work waits for C1's parallel workers
  (#1904). Lanes A, B and D hold GUI test files, so C2's charter names only files that the other
  sprints of its wave do not hold, and the fence check enforces it.
- #2037 sits in C2 because it is the GUI crash that keeps the Linux test leg out of parallel
  workers, and lane C owns that leg (H4). C2 can hold `tests/conftest.py`, and a fix in
  `import_page.py` or `shell.py` is a desk question to the sprint that holds them then.
- #2075 sits in C2 after #2037 because it moves the Linux leg into workers once #2037 is fixed, in
  the `test` job that lane C holds (H4).
- #2010 had its place in C2 and merged on 2026-12-23 (PR #2129), before C2 opened, so C2 no longer
  lists it.
- #2089 sits in C2 beside #1912 because it is GUI test time on the macOS runner, like #1886, and it
  edits the module of #1912, so one sprint holds both, one after the other. D1 released
  `tests/test_gui_theme.py` on 2026-12-23, so C2's charter can take it. D2 holds `theme.py`, so a
  fix there is a desk question to D2.
- #2094 sits in C2 beside #2089 because the serial macOS test leg nearly doubled while C1 ran and
  finishes 11 minutes under its 150-minute limit (the maintainer's answer on `c1-checkpoint`). It is
  GUI test time on the macOS runner, like #1886, #1912 and #2089, and lane C owns that leg (H4).
- #2074 sits in C2 after #2089 because it moves the macOS test leg into workers, in the `test` job
  that lane C holds (H4), and its first macOS runs in workers (PR #2088) failed the splash test and
  were no faster (the maintainer's answer on `c1-2074-macos-slow`, "hold"). It returned from
  charter #1917 with its claim released and PR #2088 closed with its head named.
- Lane D runs beside the other lanes because its first sprint, D1, held 57 small issues from a
  hands-on run of the application (#1923 to #1980), each in one or two GUI modules. A new user
  meets most of them on the first run, so they did not wait for the later waves of lane A.
- Lanes A, B and D share H1 file by file because the fence check compares globs: charters that name
  different files do not overlap. D1 held `shell.py` after A3 because 29 of its issues edit that
  file (the maintainer's decisions of 2026-12-12), and D2 took it because most issues that needed it
  then were in D2. Lane B was admitted to `analysis_section.py` and `exports.py` in wave 4 because
  B4 worked the Analyze page together with the analysis code behind it. In wave 5 D3 holds
  `exports.py`, for #2438.
- A4, B4, C2 and D2 run in parallel because the maintainer asked for four fenced sprints that work
  the backlog as fast as possible (the desk card `next-sprints-lineup`, version 2, 2026-12-23).
- #377 and #662 sit in B4, not in A5, because both work on the plots of Analyze, which B4 holds.
- #1894 sits in B4, not in A5, because it is about the saved compositions of Analyze, which B4
  holds.
- A5 keeps its other features and waits for B4 because they need the Analyze page and the analysis
  code that B4 holds in wave 4. That makes it the next sprint of lane B.
- B5 sits in lane A because lane A has no other sprint in wave 5, and its docs-site files (H3) are
  in no other fence of the wave.
- #1913 sits in A4, not in C2, because its test module, `tests/test_gui_extraction.py`, is one that
  A4 holds.
- #665 sits in A4 because its Help action opens the sample movie in the extraction section, and its
  tutorial text is in `docs/tutorial.md`, which A4 held. Row R no longer lists it, because A4 did
  it.
- #2154 sits in C2 because it is a fault of a test, which fails when the fake runner it starts is
  slow, and no other sprint of wave 4 holds its test module.
- #1953 sits in A4 after #352 because it waits for #352, which A4 holds, and edits the extraction
  page that A4 holds. It returned from D1 (the desk card `d1-return-blocked`, version 2).
- #2022 sits in A4 because it is about queued reads of the extraction page, which A4 holds.
- #2041 sits in A4 because it is about the Import dock (`import_page.py`), which A4 holds.
- #2054 sits in A4 because it is about the extraction preview, which A4 holds.
- #2055 sits in A4 because it is about the Import dock's frame-time table, which A4 holds.
- #2151 sits in A4 because its refused-movie row is on the Import panel, which A4 holds. The
  first-start tip's line in `shell.py` is a desk patch to D2.
- #1962 sits in B4 after #1894 because it waits for #1894 and edits `analysis_section.py`, which
  lane B is admitted to hold. It returned from D1.
- #2064 sits in B4 because it is a reader in `src/tether/project/idealize.py`, which joins B4's
  fence when D1 closes.
- #2081 sits in B4 because the population line is in Analyze's selection code, which B4 holds.
- #2121 sits in B4 because it edits `src/tether/analysis/plot_export.py`, in the analysis package
  that B4 holds.
- #2149 sits in B4 because it is in Analyze (`analysis_section.py` and `services/plots.py`), and
  the exported footer it points at is #946, also in B4.
- #2150 sits in B4 because it is in Analyze's plot settings, in the same two files.
- #2134 sits in D2 because it edits `shell.py`, which goes to D2 when D1 closes. It returned from
  D1, not started.
- #2020 #2038 #2039 #2059 #2061 #2068 #2084 #2090 #2092 #2108 and #2130 sit in D2 because they are
  deferred findings of D1's pull requests in the window, Curate and Preferences modules that D2
  holds.
- #2139 and #2152 sit in D2 because they are trace panel faults, and `trace_dock.py` goes to D2
  when D1 closes. #2139 runs after PR #2137, which edits the same function.
- #2140 #2141 #2142 #2143 #2144 #2145 #2146 #2147 and #2148 sit in D2 because D1's live checks on
  Linux, Windows and macOS found them in modules that D2 holds.
- #2153 sits in D2 because D2 holds the modules of the three slow tests that D1 added. C2 may take
  it instead by a desk answer.
- #2155 sits in D2 after #2132 and #2133 because it is the four desk-approved lines that PR #2138
  left out (the desk card `d1-return-blocked`, version 2), and both of its files,
  `src/tether/services/idealize.py` and `tests/test_shell_basics.py`, go to D2 when D1 closes.
- #1941 sits in D3 after #1502 because it puts the convert step of #1502 (A5) into the Import dock,
  and D3 holds `import_page.py`. It returned from D1 and waited outside the waves.
- B5, A5, B6 and D3 run in parallel because the maintainer chose one sprint for each lane (the desk
  card `wave5-lineup`, 2027-01-01). The row of A5 held 52 issues and three hot spots, so A5 is split
  once: D3 takes the window, Prepare, ranker, project and test issues, and A5 keeps Analyze, the
  deposit and H2.
- D3 holds `shell.py` after D2 because nine of its issues edit that file. A5 and D3 both edit GUI
  modules, each the ones that its charter names.
- B6 sits in lane C of wave 5, not in wave 6, because it holds no GUI module and no command file, so
  it can run beside the other three. Its lines in `docs/cli.md` are a desk question to A5. #1502 and
  #2658, which need H2, went to A5.
- The demo videos #1576 to #1597 sit in B5, not in wave 6, because they can be made now, on the Mac
  mini or izel and not on Xochi (the maintainer, 2027-01-01). Wave 6 was their place because a video
  needs a stable window. Two rules replace that reason. The record, the tools, the narration, the
  scripts and the site pages film no window, so they do not wait. Each recording waits until no
  unmerged issue of the charters of A5, D3 and B6 changes what it shows (a window, the output of a
  command, the installer), unless the maintainer accepts on the desk that it is recorded again
  later.
- Wave 6 has no sprint now. A video issue that cannot finish in wave 5 comes back to it with its
  reason.
- #1440 sits in B5, not in R, because it writes a page of the docs site,
  `docs/release-acceptance.md`, and its entry in `mkdocs.yml` (H3). R runs the checklist of that
  page.
- #1433 left the row of R because it is closed.
- #2667 sits in D3 because its two workflow files are in no hot spot and in no other fence of the
  wave. It changes the action that makes the token of the merge queue, so it joins the queue early
  and alone.
- #2430 sits in D3 because a movie viewer that closes keeps memory, and its fix is in
  `movie_panel.py` and `shell.py`, which D3 holds.
- #2438 sits in D3 because its fix is in `keymap_editor.py`, `conditions.py`, `exports.py` and
  `shell.py`, and D3 holds all four.
- #2455 sits in D3 because the Ranker dock keeps the scores of a model that it dropped, and the fix
  needs `shell.py`.
- #2580 sits in D3, before #2633 in `services/ranking.py`, because the retry of a failed release of
  a model's lock also needs `shell.py`.
- #2633 sits in D3 after #2580 because it changes the same functions, so that the window can take
  back the lock of a model after a crash. It also waits for #2651, which changes the Ranker dock
  too.
- #2464 sits in D3 because it is in `services/ranking.py`, which D3 holds. It runs beside #2580 and
  #2633 because it edits other functions, and it waits for them if grooming finds a shared function.
  Its risk is high, and it may need a change of ADR-0182.
- #2158 sits in D3 because its fix is in `src/tether/ml/gbranker.py`, which D3 holds. It runs beside
  #2580 and #2633, and it waits for them only if grooming finds that it edits a function of
  `services/ranking.py` that they edit. It is not a follow-up of D2, and its risk is high.
- #2634 sits in D3 because its four tables that keep the Tab key are in `extraction.py`,
  `deeplasi_wizard_ui.py` and `reconcile.py`, which D3 holds.
- #2589 sits in A5 because it changes tests only, in `tests/test_gui_theme_controls.py` and
  `tests/test_gui_idealize_dialog.py`, and A5 can hold both modules.
- #2451 is outside the waves, after `v1.0.0`, because no feature that Tether writes has a name with
  HTML tags.
- #2597 is outside the waves because the lower limits in `environment.yml` first count when the
  conda-forge package of #245 lets others solve the versions.
- #2639 sits in D3 because no other sprint holds `packaging/scripts/upgrade_smoke.sh`, and it must
  merge before Sprint R, whose release check needs a packaging run that passes on all systems.
- #2642 sits in D3 because it is in `sample_data.py`, a GUI module that D3 holds.
- #2644 sits in D3 because most of its work is in the extraction page, its queue and the batch code,
  which D3 holds. Its lines in `cli.py` and `docs/cli.md` (H2) are a desk question to A5.
- #2647 sits in D3 because it is in `generation_reconcile.py`, a GUI module that D3 holds.
- #2648 sits in D3 because it is in `movie_panel.py`, which #2430 in the same row edits too.
- #2649 and #2650 sit in D3 because the hint card of Prepare and the result lines of an extraction
  both need `shell.py`, which D3 holds. The lines of #2649 in `help_links.py` are a desk question to
  A5.
- #2651 sits in D3 before #2633 because both change the Ranker dock.
- #2652 sits in A5 because the figures and their exports are analysis code, and A5 is the analysis
  sprint.
- #2645 sits in B5 because it corrects the home page, which B5 rebuilds (#1558), and the README.
- #2646 sits in A5 because it corrects the
  [PRD](https://github.com/bioedca/tether/blob/main/docs/PRD.md) only, which A5 holds.
- #2632 sits in A5, first of the B4 follow-ups, because `tether plot --set` can draw the molecules
  of another condition and say nothing.
- #2656 #2638 and #2624 sit in A5 because they change which molecules a figure reads, in
  `services/plots.py`, and A5 is the analysis sprint. #2638 needs a decision of the maintainer.
  #2624 reads all projects of a set, as PRD §7.6 asks, beside the set editor (#935).
- #2640 #2613 #2620 #2641 #2619 and #2621 sit in A5 because they are faults of the Analyze page and
  of the layout of its figures. #2613 #2620 and #2641 change the same layout in `plot_export.py`, so
  they go one after the other. #2619 also needs `theme.py`, which D2 held.
- #2614 and #2315 sit in A5 because the window does not answer while it draws error bars or writes a
  large figure. Both move work away from the thread of the window in `analysis_section.py`.
- #2657 sits in A5 because `tether status` calls a result current after a window or a label of its
  molecules changed. It edits `snapshots.py` and `analysis_sets.py`, as #2632 does, and the set
  editor (#935) shows the same state.
- #2546 sits in A5 because it draws a figure again from a result, which belongs with the figures of
  a frozen version in #935. #2432 sits there because it puts the figure files of a result into the
  package that the Deposit section (#956) sends.
- #2626 and #2654 sit in A5 because both edit `cli.py` (H2), which A5 holds. #2654 needs a
  decision of the maintainer.
- #2482 sits in D3 because an approval can be lost beside another write, and D3 holds the files of
  eight of its ten writers. Its risk is high, and the other two writers, in `project/extract.py`,
  are a desk question to A5. #2220 sits there because it is the same kind of fault in
  `services/correction_commands.py`.
- #2625 sits in D3 because the box **Time axis in seconds** does not say why it is off, and its fix
  needs `trace_dock.py` and `shell.py`, which D3 holds.
- #2433 and #2483 sit in D3 because they are tests that can fail or crash by their order or by
  chance, and D3 is the sprint of the test fixes.
- #2203 sits in B5 because it edits only `tests/test_docs_privacy_deposit.py`, a test of a docs
  page, and B5 holds the docs tests.
- #2400 stays on the row of A5, outside its charter, until the maintainer closes it. PR #2294 fixed
  it.
- #2660 sits in D3, early and beside #2483, because a test process crashed two times on one day
  after a window test, once on Linux and once on Windows, and each crash stops a pull request. Both
  issues look for damaged memory in the window tests, and D3 holds `tests/conftest.py`.
- #2185 sits in B5 because it corrects the order of two steps in `docs/citing.md`, a page of the
  docs site.
- #2186 sits in B6 because it is about the state variances of a `vbgmm_vbhmm` fit, one of the tMAVEN
  models of that sprint, and needs a decision of the maintainer on the method.
- #2658 sits in A5 after #2654 because it gives a recipe a policy for α and γ, in the same functions
  of `services/recipe.py`. It needs H2, which A5 holds.
- D3 holds H4 after C2, with `tests/conftest.py`, because #2663 edits `tests/skip_budget.toml`, and
  most of the test issues of wave 5 are in D3.
- #2663 sits in D3 as its last issue so that the lowest count of tests on each leg includes the
  tests that D3 adds.
- #1961 is outside the waves because it adds rules that classify molecules, a scientific choice
  that the maintainer has not made yet.
