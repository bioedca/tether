# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Print the records of theme_probe.py as a table: ``python table.py FOLDER [seconds]``."""

import json
import sys
from pathlib import Path

floor = float(sys.argv[2]) if len(sys.argv) > 2 else 0.5
print("| run | worker | test | wall s | CPU s | style changes | their wall s | widgets | majflt |")
print("|---|---|---|---|---|---|---|---|---|")
for path in sorted(Path(sys.argv[1]).rglob("*.jsonl")):
    for line in path.read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        where = f"| {path.parent.name} | {path.stem.split('-')[0]} |"
        if r["kind"] == "hold":
            print(f"{where} (build {r['shells']} kept shells) | {r['wall']:.1f} | {r['cpu']:.1f} | | | {r['widgets']} | {r['majflt']} |")
        elif r["wall"] >= floor:
            a = r["apply"]
            top = max([x["widgets"] for x in a] + [r["widgets_before"]])
            print(f"{where} {r['test'].split('::')[1]} | {r['wall']:.2f} | {r['cpu']:.2f} | {len(a)} | {sum(x['wall'] for x in a):.2f} | {top} | {r['majflt']} |")
