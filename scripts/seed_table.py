#!/usr/bin/env python3
"""Worst path of the system clock in each nextpnr log given: the speed it
allows, where it starts and ends, how many logic elements it passes, and how
its time divides into logic and routing. `make seeds` prints this for eight
placement seeds.

A second table follows if a timing report lies beside each log (N.json beside
N.log, written by nextpnr's --report --detailed-timing-report, as `make seeds`
does): the registers where the slow paths end, taken over all the seeds. One
placement shows one worst path; eight show which registers are slow in every
placement (the design: worth a change to the logic) and which only in one or
two (the placement's luck: another seed does it).

    python scripts/seed_table.py build/seeds/*.log
"""

import json
import re
import statistics
import sys
from collections import defaultdict
from pathlib import Path

WORST = 20      # a register counts as slow in a placement if it is among this many slowest
SHOWN = 16      # rows of the second table

CLOCK = "$glbnet$u_core.clk"
FREQUENCY = re.compile(r"Max frequency for clock\s+'([^']+)': ([\d.]+) MHz \((PASS|FAIL) at ([\d.]+) MHz\)")


def short(name):
    """A cell's name without what the tools add to it."""
    name = re.sub(r"_(TRELLIS_FF_Q|LUT4_[A-Z]|PFUMX_\w+|CCU2C_\w+|L6MUX21_\w+)(_\d+)?", "", name)
    return name.replace("u_core.", "")


def other_clocks(text):
    """The clocks beside the system clock that are too slow in this placement,
    by nextpnr's last word on each: {name: "MHz of MHz"}."""
    last = {name: (mhz, verdict, target) for name, mhz, verdict, target in FREQUENCY.findall(text)}
    return {name.replace("$glbnet$", ""): f"{mhz} of {target} MHz"
            for name, (mhz, verdict, target) in last.items() if name != CLOCK and verdict == "FAIL"}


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
        "mhz": float(mhz), "met": verdict == "PASS" and not other_clocks(text), "others": other_clocks(text), "target": float(target),
        "from": short(source.group(1)) if source else "?", "to": short(sinks[-1]) if sinks else "?",
        "elements": len(re.findall(r"^Info:\s+logic", block, re.M)), "logic": logic, "routing": routing,
    }


KINDS = {"DI": "data", "M": "data", "CE": "enable", "LSR": "reset"}


def register(cell, port):
    """The register a path ends at, as the source names it: all bits of a
    register, and all elements of an array of them, are one; so are the
    memories a larger one is built of. With it, which input the path arrives
    at: data, enable or reset of flip-flops; address, data or write enable of
    a memory."""
    name = re.split(r"_(?:TRELLIS_FF|LUT4|PFUMX|CCU2C|L6MUX21|DPRAM)|\$", cell)[0]
    name = re.sub(r"(\.\d+)+$", "", name)
    name = re.sub(r"\[\d+\]", "", name).replace("u_core.", "")
    port = re.sub(r"\d+$", "", port)
    kind = KINDS.get(port) or ("address" if "AD" in port else "write" if port.startswith("W") else "data")
    return name, kind


def slow_ends(path):
    """From one placement's report: the longest path into each register of
    the system clock from a register of the same clock, in ns (before the
    register's own setup time, which the worst-path table includes)."""
    event = "posedge " + CLOCK
    ends = defaultdict(float)
    for net in json.loads(path.read_text()).get("detailed_net_timings", []):
        if net["event"] != event:
            continue
        for end in net["endpoints"]:
            if end["event"] == event:
                key = register(end["cell"], end["port"])
                ends[key] = max(ends[key], end["delay"][1])
    return ends


def ends_table(reports, target):
    seeds = [slow_ends(path) for path in reports]
    seeds = [ends for ends in seeds if ends]
    if len(seeds) < 2:
        return
    slow_in = defaultdict(int)
    for ends in seeds:
        for key in sorted(ends, key=ends.get, reverse=True)[:WORST]:
            slow_in[key] += 1
    rows = []
    for key in slow_in:
        mhz = sorted(1000 / ends[key] for ends in seeds if key in ends)
        rows.append((statistics.median(mhz), key, mhz))
    rows.sort()
    print(f"\nRegisters where the slow paths end. 'slow in': of {len(seeds)} placements, those where the register "
          f"is among the {WORST} slowest.\nMHz: what the longest path into it allows, in the worst, the middle and the best placement.")
    print(f"{'slow in':>7}  {'worst':>6} {'middle':>6} {'best':>6}  register (input)")
    for middle, (name, kind), mhz in rows[:SHOWN]:
        print(f"{slow_in[(name, kind)]:>4}/{len(seeds)}   {mhz[0]:6.1f} {middle:6.1f} {mhz[-1]:6.1f}  {name} ({kind})")
    if len(rows) > SHOWN:
        print(f"         and {len(rows) - SHOWN} more that are slow in fewer placements or less slow")
    # What no seed got past: every register's best placement, and the slowest of those.
    best = {key: max(1000 / ends[key] for ends in seeds if key in ends) for key in seeds[0]}
    name, kind = min(best, key=best.get)
    always = sum(count == len(seeds) for count in slow_in.values())
    print(f"No placement got {name} ({kind}) above {best[(name, kind)]:.1f} MHz: seeds will not give more than that. "
          f"{always} register{'s are' if always != 1 else ' is'} slow in every placement, "
          f"{sum(count == 1 for count in slow_in.values())} in one only.")


def main(paths):
    rows = [(Path(p).stem, worst_path(Path(p).read_text()) if Path(p).exists() else None) for p in paths]
    # A placement that did not get to its timing report (routing that does not
    # come to an end, stopped by the time limit of `make seeds`) is a seed that
    # does not meet the clock: it is counted, not left out.
    unfinished = [seed for seed, row in rows if not row]
    rows = [(seed, row) for seed, row in rows if row]
    if not rows:
        sys.exit("no timing report for the system clock in these logs")
    print(f"{'seed':>4}  {'MHz':>6}       {'from':44}  {'to':44}  el  logic + routing")
    for seed, r in rows:
        share = 100 * r["routing"] / max(r["logic"] + r["routing"], 1e-9)
        print(f"{seed:>4}  {r['mhz']:6.2f}  {'ok  ' if r['met'] else 'FAIL'} {r['from'][:44]:44}  {r['to'][:44]:44}  {r['elements']:2d}  "
              f"{r['logic']:.2f} + {r['routing']:.2f} ns ({share:.0f}% routing)")
        for name, speed in r["others"].items():
            print(f"      FAIL on another clock: {name}, {speed}")
    for seed in unfinished:
        print(f"{seed:>4}       -  FAIL no result: placing and routing did not finish")
    speeds = [r["mhz"] for _seed, r in rows]
    met = sum(r["met"] for _seed, r in rows)
    print(f"{met} of {len(rows) + len(unfinished)} seeds meet {rows[0][1]['target']:.2f} MHz; {min(speeds):.2f} to {max(speeds):.2f} MHz, "
          f"middle {statistics.median(speeds):.2f}, mean {statistics.mean(speeds):.2f}"
          + (f" (of the {len(rows)} that finished)" if unfinished else ""))
    reports = [Path(p).with_suffix(".json") for p in paths]
    ends_table([path for path in reports if path.exists()], rows[0][1]["target"])


if __name__ == "__main__":
    main(sys.argv[1:])
