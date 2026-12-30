#!/usr/bin/env python3
"""Triangles a second on the board: a grid of 16 x 16 vertices (450 small
triangles) drawn again and again for half a second, off screen, as a batch with
a list of indices and with strips; with
depth only, with colours, with a texture, and with perspective and mip
levels as well.

    python scripts/bench_grid.py [--link ft245] [--no-display]

The framebuffer is on meanwhile, as in every program: the display reads the
memory too. With --no-display it is off. (Half a second, because the
last answer comes in USB's steps of a millisecond.)

Prints, for each: triangles a second (from the first byte to the FPGA's
last pixel), bytes a triangle on the line, and how much of the time the
FPGA was busy. The numbers of the board in docs/performance.md
are this program's."""
import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "sw" / "host"))
import numpy  # noqa: E402, F401  (the library loads it when it first draws: that would be in the first measurement)
import raster  # noqa: E402
from gfx import FB_CTRL  # noqa: E402
from hostlink import add_link_options, open_link  # noqa: E402

N, STEP, SECONDS = 16, 7.0, 0.5
W, H, AT = 128, 128, 0x300000

def grid(what):
    pts = [(4 + STEP * i + 0.3 * ((i * 7 + j * 3) % 5), 4 + STEP * j + 0.3 * ((i * 5 + j) % 4), 100 + 40 * ((i + j) % 9)) for j in range(N) for i in range(N)]
    cols = [((i * 16) % 256, (j * 16) % 256, 128) for j in range(N) for i in range(N)] if "shade" in what else None
    uvs = [(i * 8.0, j * 8.0) for j in range(N) for i in range(N)] if "texture" in what else None
    ws = [2.0 + 0.2 * j + 0.05 * i for j in range(N) for i in range(N)] if "persp" in what else None
    return pts, cols, uvs, ws

parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
add_link_options(parser)
parser.add_argument("--no-display", action="store_true", help="with the framebuffer off")
args = parser.parse_args()

with open_link(args) as link:
    shown = link.read(FB_CTRL)
    link.write(FB_CTRL, 0 if args.no_display else 1)
    r = raster.Raster(link, AT, W, H)
    link.mem_write(AT + W * H + 4096, raster.texture_words(raster.texture_tiles(64)))
    at = lambda i, j: j * N + i
    tris = [t for j in range(N - 1) for i in range(N - 1) for t in ((at(i, j), at(i + 1, j), at(i, j + 1)), (at(i + 1, j), at(i + 1, j + 1), at(i, j + 1)))]
    strips = [at(i, j + k) | (0 if i or k else raster.INDEX_RESTART) for j in range(N - 1) for i in range(N) for k in (0, 1)]
    for what in (("depth",), ("shade",), ("shade", "texture"), ("shade", "texture", "persp", "levels")):
        pts, cols, uvs, ws = grid(what)
        r.texture(AT + W * H + 4096, 64, filter=True, levels="levels" in what)
        r.trilinear("levels" in what)
        out = []
        for how in ("list", "strips"):
            r.clear_depth(); r.sync(); r.clear_stats()
            sent, t0, count = link.sent, time.perf_counter(), 0
            while time.perf_counter() - t0 < SECONDS:
                r.clear_depth()
                indices, topology = ([n for t in tris for n in t], "list") if how == "list" else (strips, "strip")
                count += r.draw_batch(pts, indices, topology, cols, uvs, ws)
            r.sync()
            seconds = time.perf_counter() - t0
            stats = r.stats()
            out.append(f"{how}: {count / seconds:6.0f} triangles a second, {(link.sent - sent) / count:5.1f} bytes a triangle, FPGA busy {100 * stats['clocks'] / (seconds * 83.333e6):3.0f}%, drew {stats['triangles']}")
        print(" + ".join(what))
        for line in out:
            print("   ", line)
    link.write(FB_CTRL, shown)
