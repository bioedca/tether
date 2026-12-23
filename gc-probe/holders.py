# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Print what is alive at the end of each probed process (throwaway, #1886).

``reach`` counts the tracked objects that can be reached from the shells still alive, with no
step through a module or a type. It is a count of what they can hold, not of what they alone hold.
"""

import json
import re
import sys
from pathlib import Path

print("| run | process | shells built and still alive | objects | reached from the shells | share | objects for each further shell |")
print("| --- " * 7 + "|")
for folder in sys.argv[1:]:
    for path in sorted(Path(folder).rglob("part-*.jsonl")):
        rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
        census = [r for r in rows if r["kind"] == "census"]
        points = [(r["shells"], r["objects"]) for r in census]
        n = len(points)
        mx, my = sum(x for x, _ in points) / n, sum(y for _, y in points) / n
        spread = sum((x - mx) ** 2 for x, _ in points)
        slope = sum((x - mx) * (y - my) for x, y in points) / spread if spread else float("nan")
        end = census[-1] if census[-1]["label"] == "end" else None
        part = re.search(r"part-(\d+)of", path.name)[1]
        last = points[-1]
        reach = end["reach"] if end else None
        print(
            f"| {Path(folder).name} | {part} | {last[0]} | {last[1]} | {reach if end else 'not read'} | "
            f"{f'{reach / last[1]:.0%}' if end else ''} | {slope:.0f} |"
        )
