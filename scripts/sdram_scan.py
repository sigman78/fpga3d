#!/usr/bin/env python3
"""Find the SDRAM pin timing that works on this board.

Two build parameters set when read data is sampled (see
boards/ulx3s/sdram_pads.sv): SDRAM_PHASE_DEG, how much later the chip's clock
is than ours, and SDRAM_READ_DELAY, how many clocks the controller waits for
read data. This script builds a bitstream for each combination (several at a
time), then loads each onto the board in turn and runs the in-FPGA self-test,
and prints which combinations passed. The setting to use is the middle of the
widest run of passes, so that changes in temperature, voltage or between
boards have room on both sides.

    source scripts/env.sh
    python scripts/sdram_scan.py                       # 30 degree steps, delays 5 and 6
    python scripts/sdram_scan.py --phases 90:270:15 --delays 6
    python scripts/sdram_scan.py --sys-div 5 --phases 0:324:36   # at 100 MHz

The phase moves in steps of 0.25 ns, so in degrees it must be a multiple of
7.5 at 83.3 MHz (--sys-div 6, the default) and of 9 at 100 MHz.

Each bitstream is kept in build/scan/, so a repeated scan only reloads and
tests. The board ends up holding the last combination tried: run `make prog`
afterwards for the default one.
"""

import argparse
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "sw" / "host"))

from hostlink import HostLink, HostLinkError, ID, ID_VALUE, MEM_STATUS, MEM_WORDS  # noqa: E402


def phase_list(text):
    if ":" in text:
        first, last, step = (int(x) for x in text.split(":"))
        return list(range(first, last + 1, step))
    return [int(x) for x in text.split(",")]


SYS_DIV = 6  # set from --sys-div


def build_dir(phase, delay):
    return f"build/scan/div{SYS_DIV}_p{phase:03d}_d{delay}"


def build(combination):
    """Build one bitstream. Returns None, or why there is none."""
    phase, delay = combination
    result = subprocess.run(
        ["make", "-s", "bit", f"BUILD={build_dir(phase, delay)}",
         f"SYS_DIV={SYS_DIV}", f"SDRAM_PHASE_DEG={phase}", f"SDRAM_READ_DELAY={delay}"],
        cwd=ROOT, capture_output=True, text=True)
    if result.returncode == 0:
        return None
    if "FAIL at" in result.stdout + result.stderr:
        return "timing"  # place and route could not reach the clock frequency
    sys.stderr.write(result.stdout[-2000:] + result.stderr[-2000:])
    return "build"


def measure(args, phase, delay):
    """Load and test one combination. Returns a short result string."""
    result = subprocess.run(["openFPGALoader", "-b", "ulx3s", f"{build_dir(phase, delay)}/top_ulx3s.bit"],
                            cwd=ROOT, capture_output=True, text=True)
    if result.returncode != 0:
        sys.exit(f"loading the board failed:\n{result.stdout[-2000:]}{result.stderr[-2000:]}")
    time.sleep(0.5)
    try:
        with HostLink(args.port) as link:
            if link.read(ID) != ID_VALUE:
                return "no ID"
            if link.read(MEM_STATUS) != 1:
                return "no init"
            worst = 0
            for n in range(args.passes):
                errors, _seconds, _first = link.bist(args.words, seed=0x1D2B + 0x3A7 * n)
                worst = max(worst, errors)
            if worst == 0:
                return "ok"
            return f"{max(1, round(100 * worst / args.words))}%"
    except HostLinkError as error:
        return f"link: {error}"


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--phases", type=phase_list, default=phase_list("0:330:30"),
                        help="first:last:step or a comma list, in degrees")
    parser.add_argument("--sys-div", type=int, default=6, help="system clock = 500 MHz / this")
    parser.add_argument("--delays", type=phase_list, default=[5, 6])
    parser.add_argument("--words", type=int, default=MEM_WORDS)
    parser.add_argument("--passes", type=int, default=1)
    parser.add_argument("--port", default="/dev/ttyUSB0")
    parser.add_argument("--jobs", type=int, default=max(1, (os.cpu_count() or 2) // 2),
                        help="bitstreams to build at a time")
    args = parser.parse_args()
    global SYS_DIV
    SYS_DIV = args.sys_div
    period_ns = 2 * SYS_DIV

    combinations = [(phase, delay) for delay in args.delays for phase in args.phases]
    print(f"building {len(combinations)} bitstreams, {args.jobs} at a time ...", flush=True)
    with ThreadPoolExecutor(args.jobs) as pool:
        not_built = dict(zip(combinations, pool.map(build, combinations)))

    results = {}
    for phase, delay in combinations:
        results[phase, delay] = not_built[phase, delay] or measure(args, phase, delay)
        print(f"phase {phase:3d} deg ({phase * period_ns / 360:5.2f} ns)  read delay {delay}:  {results[phase, delay]}",
              flush=True)

    print("\nwords read back wrong, by clock phase (degrees) and read delay (clocks):")
    print("delay " + "".join(f"{phase:>7d}" for phase in args.phases))
    for delay in args.delays:
        print(f"{delay:>5d} " + "".join(f"{results[phase, delay]:>7s}" for phase in args.phases))


if __name__ == "__main__":
    main()
