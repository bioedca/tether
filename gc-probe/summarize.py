# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Print the collector passes that gc_probe.py recorded in one leg (throwaway, #1886)."""

import json
import sys
from pathlib import Path

folder = Path(sys.argv[1])
for path in sorted(folder.glob("part-*.jsonl")):
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    passes = [r for r in rows if r["kind"] == "pass"]
    print(f"== {path.stem}: {len(rows)} records")
    for r in rows:
        if r["kind"] == "totals":
            print(f"  session {r['session']} s")
            for key, t in r["totals"].items():
                print(f"  {key}: {t['passes']} passes, {t['wall']} s, longest {t['longest']} s  {t['test']}")
        if r["kind"] == "error":
            print("  ERROR", r["error"])
        if r["kind"] == "census" and r["label"] == "end":
            print(f"  end: {r['objects']} objects, {r['shells']} shells, reach {r['reach']}, maxrss {r['maxrss']}")
    inside = sorted((r for r in passes if r["where"] == "inside"), key=lambda r: -r["wall"])
    for r in inside[:15]:
        print("  inside:", {k: r[k] for k in ("wall", "cpu", "majflt", "gen", "how", "frozen", "test")})
