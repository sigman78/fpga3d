#!/usr/bin/env python3
"""Triangles a second on the board: a grid of 16 x 16 vertices (450 small
triangles) drawn twelve times over, off screen, sent as vertices with their
attributes, and indexed from the vertex buffer as a list and as strips; with
depth only, with colours, with a texture, and with perspective and mip
levels as well.

    python3 scripts/bench_grid.py [--port /dev/ttyUSB0]

Prints, for each: triangles a second (from the first byte to the FPGA's
last pixel), bytes a triangle on the line, and how much of the time the
FPGA was busy. The numbers in docs/hist/2026-12-20-corners-kept-on-the-board.md
are this program's."""
import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "sw" / "host"))
import raster  # noqa: E402
from hostlink import HostLink  # noqa: E402

N, STEP, REPEAT = 16, 7.0, 12
W, H, AT = 128, 128, 0x300000

def grid(what):
    pts = [(4 + STEP * i + 0.3 * ((i * 7 + j * 3) % 5), 4 + STEP * j + 0.3 * ((i * 5 + j) % 4), 100 + 40 * ((i + j) % 9)) for j in range(N) for i in range(N)]
    cols = [((i * 16) % 256, (j * 16) % 256, 128) for j in range(N) for i in range(N)] if "shade" in what else None
    uvs = [(i * 8.0, j * 8.0) for j in range(N) for i in range(N)] if "texture" in what else None
    ws = [2.0 + 0.2 * j + 0.05 * i for j in range(N) for i in range(N)] if "persp" in what else None
    return pts, cols, uvs, ws

parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
parser.add_argument("--port", default="/dev/ttyUSB0")
args = parser.parse_args()

with HostLink(args.port) as link:
    if raster.format_of(link) != "indexed":
        sys.exit("the design on the board has no vertex buffer")
    r = raster.Raster(link, AT, W, H)
    link.mem_write(AT + W * H + 4096, raster.texture_words(raster.texture_tiles(64)))
    at = lambda i, j: j * N + i
    tris = [t for j in range(N - 1) for i in range(N - 1) for t in ((at(i, j), at(i + 1, j), at(i, j + 1)), (at(i + 1, j), at(i + 1, j + 1), at(i, j + 1)))]
    strips = [[at(i, j + k) for i in range(N) for k in (0, 1)] for j in range(N - 1)]
    for what in (("depth",), ("shade",), ("shade", "texture"), ("shade", "texture", "persp", "levels")):
        pts, cols, uvs, ws = grid(what)
        r.texture(AT + W * H + 4096, 64, filter=True, levels="levels" in what)
        r.trilinear("levels" in what)
        out = []
        for how in ("unindexed", "indexed list", "indexed strips"):
            r.send_as("unindexed" if how == "unindexed" else "indexed")
            r.clear_depth(); r.sync(); r.clear_stats()
            sent, t0, count = link.sent, time.perf_counter(), 0
            for _ in range(REPEAT):
                r.clear_depth()
                if how == "unindexed":
                    for a, b, c in tris:
                        more = {}
                        if cols: more["colors"] = [cols[a], cols[b], cols[c]]
                        if uvs: more["uvs"] = [uvs[a], uvs[b], uvs[c]]
                        if ws: more["ws"] = [ws[a], ws[b], ws[c]]
                        r.triangle(pts[a], pts[b], pts[c], **more)
                    count += len(tris)
                else:
                    r.load_vertices(0, pts, cols, uvs, ws)
                    if how == "indexed list":
                        count += r.draw_indexed([n for t in tris for n in t])
                    else:
                        for strip in strips:
                            count += r.draw_indexed(strip, "strip")
            r.sync()
            seconds = time.perf_counter() - t0
            stats = r.stats()
            out.append(f"{how}: {count / seconds:6.0f} triangles a second, {(link.sent - sent) / count:5.1f} bytes a triangle, FPGA busy {100 * stats['clocks'] / (seconds * 83.333e6):3.0f}%, drew {stats['triangles']}")
        print(" + ".join(what))
        for line in out:
            print("   ", line)
