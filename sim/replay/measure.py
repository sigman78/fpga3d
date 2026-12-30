"""Workloads on the rasteriser's RTL: what each sends, what the PC takes for it and how long the drawing takes. See `make replay`.

    python sim/replay/measure.py build/replay/sim/replay [--pak ~/games/quake2-demo/baseq2/pak0.pak] [NAME ...]

A table with a row for each scene; all numbers are means over its frames:

    triangles, vertices, batches   sent, after clipping and culling; a batch is one load of the vertex buffer
    bytes                          all that goes over the link for a triangle
    prepare, send                  the library's time on this PC, without the link
    frame, busy                    on the RTL: from the first byte to the last pixel, and how much of that the rasteriser works
    pixels                         a digest: the same for two designs means that they wrote the same pixels in the same order
"""

import argparse
import csv
import subprocess
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from statistics import fmean

from capture import QUAKE, WORKLOADS, capture, timed

CLOCK_KHZ = 83333


def replayed(program, path, link):
    """A dictionary for each frame."""
    out = subprocess.run([program, str(path), "--link", str(link), "--csv"], check=True, capture_output=True, text=True).stdout
    return list(csv.DictReader(out.splitlines()))


def main():
    parser = argparse.ArgumentParser(description="Draw workloads on the rasteriser's RTL and say what they take.")
    parser.add_argument("program", help="sim/replay/replay.cpp, built")
    parser.add_argument("names", nargs="*", metavar="NAME", help=f"which: {', '.join(WORKLOADS)}, {', '.join(QUAKE)} (default: all)")
    parser.add_argument("--pak", help="the game's pak0.pak; without it the Quake 2 level is left out")
    parser.add_argument("--link", type=float, default=6.5, help="clocks a byte takes on the link; 0: all is there at once (default 6.5, the FT232H)")
    parser.add_argument("--dir", default="build/replay", help="where the captured frames go")
    parser.add_argument("--no-times", action="store_true", help="leave out how long the PC takes")
    args = parser.parse_args()
    names = args.names or [*WORKLOADS, *(QUAKE if args.pak else ())]
    for name in names:
        if name not in WORKLOADS and not (name in QUAKE and args.pak):
            parser.error(f"no workload {name!r}" + (": it needs --pak" if name in QUAKE else ""))

    paths = [Path(args.dir) / f"{name.replace(' ', '_')}.bin" for name in names]
    Path(args.dir).mkdir(parents=True, exist_ok=True)
    with ProcessPoolExecutor() as pool:
        sent = list(pool.map(capture, names, paths, [args.pak] * len(names)))
    print("| Workload | Triangles | Vertices a triangle | Batches | Bytes a triangle | Prepare, ms | Send, ms | Frame, ms | Busy, ms | Pixels |\n|" + " --- |" * 10)
    for name, path, counts in zip(names, paths, sent):
        rows = replayed(args.program, path, args.link)
        triangles, vertices, batches = (fmean(column) for column in zip(*counts))
        prepare, send = ("-", "-") if args.no_times else (f"{ms:.1f}" for ms in timed(name, args.pak))
        frame, busy = (fmean(int(row[what]) for row in rows) / CLOCK_KHZ for what in ("clocks", "busy"))
        digest = 0
        for row in rows:
            digest = (digest * 31 + int(row["digest"], 16)) % 2**64
        print(f"| {name} | {triangles:.0f} | {vertices / triangles:.2f} | {batches:.0f} | {fmean(int(row['bytes']) for row in rows) / triangles:.1f} "
              f"| {prepare} | {send} | {frame:.2f} | {busy:.2f} | {digest:016x} |", flush=True)


if __name__ == "__main__":
    main()
