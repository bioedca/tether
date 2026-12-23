# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Print Markdown tables of the collector passes of several legs, one folder each (throwaway, #1886)."""

import json
import re
import sys
from pathlib import Path


def rows_of(folder):
    for path in sorted(Path(folder).rglob("part-*.jsonl")):
        part = re.search(r"part-(\d+)of", path.name)[1]
        yield part, [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


print("| run | process | session s | passes over 0.25 s inside a test | longest inside s | passes over 2 s inside | passes between tests | their time s | longest between s | objects at the end | shells at the end |")
print("| --- " * 11 + "|")
worst = []
for folder in sys.argv[1:]:
    name, inside_all, between_n, between_s, session_all = Path(folder).name, [], 0, 0.0, 0.0
    longest_between = 0.0
    for part, rows in rows_of(folder):
        passes = [r for r in rows if r["kind"] == "pass"]
        inside = [r for r in passes if r["where"] == "inside"]
        totals = next((r for r in rows if r["kind"] == "totals"), None)
        end = next((r for r in rows if r["kind"] == "census" and r["label"] == "end"), None)
        if totals is None:
            print(f"| {name} | {part} | did not end |")
            totals = {"session": rows[-1].get("t", 0), "totals": {}}
        between = [t for k, t in totals["totals"].items() if k.startswith("between")]
        full = [t for k, t in totals["totals"].items() if k.startswith("between") and k.endswith("gen2")]
        n, s = sum(t["passes"] for t in full), sum(t["wall"] for t in between)
        most = max([t["longest"] for t in between], default=0)
        in_most = max([t["longest"] for k, t in totals["totals"].items() if k.startswith("inside")], default=0)
        print(
            f"| {name} | {part} | {totals['session']:.0f} | {len(inside)} | {in_most:.2f} | "
            f"{sum(r['wall'] > 2 for r in inside)} | {n} | {s:.0f} | {most:.2f} | "
            f"{end['objects'] if end else '?'} | {end['shells'] if end else '?'} |"
        )
        inside_all += inside
        between_n, between_s, session_all = between_n + n, between_s + s, session_all + totals["session"]
        longest_between = max(longest_between, most)
    print(
        f"| {name} | all | {session_all:.0f} | {len(inside_all)} | "
        f"{max([r['wall'] for r in inside_all], default=0):.2f} | {sum(r['wall'] > 2 for r in inside_all)} | "
        f"{between_n} | {between_s:.0f} | {longest_between:.2f} | | |"
    )
    worst += [(name, r) for r in inside_all]
print()
for name, r in sorted(worst, key=lambda pair: -pair[1]["wall"])[:15]:
    print(f"- {name}: {r['wall']} s ({r['cpu']} s CPU, {r['majflt']} major faults, {r['how']}, gen {r['gen']}, frozen {r['frozen']}) `{r['test']}`")
