#!/usr/bin/env python3
"""Worst path of the system clock in each nextpnr log given: the speed it
allows, where it starts and ends, how many logic elements it passes, and how
its time divides into logic and routing. `make seeds` prints this for eight
placement seeds.

    python scripts/seed_table.py build/seeds/*.log
"""

import re
import sys
from pathlib import Path

CLOCK = "$glbnet$u_core.clk"


def short(name):
    """A cell's name without what the tools add to it."""
    name = re.sub(r"_(TRELLIS_FF_Q|LUT4_[A-Z]|PFUMX_\w+|CCU2C_\w+|L6MUX21_\w+)(_\d+)?", "", name)
    return name.replace("u_core.", "")


def worst_path(text):
    speeds = re.findall(r"Max frequency for clock\s+'" + re.escape(CLOCK) + r"': ([\d.]+) MHz \((PASS|FAIL) at ([\d.]+) MHz\)", text)
    if not speeds:
        return None
    mhz, verdict, target = speeds[-1]
    start = text.rfind(f"Critical path report for clock '{CLOCK}'")
    block = text[start:]
    end = block.find("Critical path report", 10)
    block = block[:end] if end > 0 else block
    source = re.search(r"Source (\S+)", block)
    sinks = re.findall(r"Sink (\S+)", block)
    times = re.search(r"([\d.]+) ns logic, ([\d.]+) ns routing", block)
    logic, routing = (float(times.group(1)), float(times.group(2))) if times else (0.0, 0.0)
    return {
        "mhz": float(mhz), "met": verdict == "PASS", "target": float(target),
        "from": short(source.group(1)) if source else "?", "to": short(sinks[-1]) if sinks else "?",
        "elements": len(re.findall(r"^Info:\s+logic", block, re.M)), "logic": logic, "routing": routing,
    }


def main(paths):
    rows = [(Path(p).stem, worst_path(Path(p).read_text())) for p in paths]
    rows = [(seed, row) for seed, row in rows if row]
    if not rows:
        sys.exit("no timing report for the system clock in these logs")
    print(f"{'seed':>4}  {'MHz':>6}       {'from':44}  {'to':44}  el  logic + routing")
    for seed, r in rows:
        share = 100 * r["routing"] / max(r["logic"] + r["routing"], 1e-9)
        print(f"{seed:>4}  {r['mhz']:6.2f}  {'ok  ' if r['met'] else 'FAIL'} {r['from'][:44]:44}  {r['to'][:44]:44}  {r['elements']:2d}  "
              f"{r['logic']:.2f} + {r['routing']:.2f} ns ({share:.0f}% routing)")
    speeds = [r["mhz"] for _seed, r in rows]
    met = sum(r["met"] for _seed, r in rows)
    print(f"{met} of {len(rows)} seeds meet {rows[0][1]['target']:.2f} MHz; {min(speeds):.2f} to {max(speeds):.2f} MHz")


if __name__ == "__main__":
    main(sys.argv[1:])
