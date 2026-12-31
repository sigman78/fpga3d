#!/usr/bin/env python3
"""Pixels a second on the board: two triangles that fill 320 x 240, ten times
over, off screen, with nine kinds of drawing.

    python scripts/bench_fill.py [--link ft245] [--no-display]

The framebuffer is on meanwhile, as in every program: the display reads the
memory too. With --no-display it is off.

Prints, for each, the fewest and the most clocks a pixel of three runs, from the
FPGA's own counters (so the link plays no part), pixels a second from the middle
one, and the share of the pixels that went to the memory. The full-screen
numbers in docs/performance.md are this program's."""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "sw" / "host"))
import raster  # noqa: E402
from gfx import FB_CTRL  # noqa: E402
from hostlink import add_link_options, open_link  # noqa: E402

W, H, AT, TIMES, RUNS, CLOCK = 320, 240, 0x300000, 10, 3, 83.333
TILES = (AT + W * H + 4096) & -64    # an RGB565 texture of 64 x 64 with its mip levels
CUTOUT = TILES + 0x4000              # an ARGB1555 one with holes
CORNERS = [(0, 0), (W, 0), (0, H), (W, H)]
COLORS = [(255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 0)]

parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
add_link_options(parser)
parser.add_argument("--no-display", action="store_true", help="with the framebuffer off")
args = parser.parse_args()

with open_link(args) as link:
    shown = link.read(FB_CTRL)
    link.write(FB_CTRL, 0 if args.no_display else 1)
    r = raster.Raster(link, AT, W, H)
    link.mem_write(TILES, raster.texture_words(raster.texture_tiles(64)))
    link.mem_write(CUTOUT, raster.texture_words(raster.texture_lattice(64), format="argb1555"))

    def tiles(**options):
        return lambda: r.texture(TILES, 64, filter=True, **options)

    def trilinear():
        r.texture(TILES, 64, filter=True, levels=True)
        r.trilinear(True)

    def cutout():
        r.texture(CUTOUT, 64, filter=True, format="argb1555")
        r.alpha_test("gequal", 128)

    twice = [(2 * x, 2 * y) for x, y in CORNERS]
    for name, state, vertices in (
            ("opaque, one colour", lambda: None, {}),
            ("opaque, shaded and dithered", lambda: r.dither(True), {"colors": COLORS}),
            ("textured, bilinear", tiles(), {"uvs": CORNERS}),
            ("the same in perspective", tiles(), {"uvs": CORNERS, "ws": [1, 2, 1, 2]}),
            ("textured, trilinear", trilinear, {"uvs": twice}),
            ("cut-out with alpha test", cutout, {"uvs": CORNERS}),
            ("blended, over", lambda: r.blend(True, 128), {}),
            ("blended, additive", lambda: r.blend(True, 128, add=True), {}),
            ("hidden by the depth test", lambda: r.depth(test=True, write=True, func="never"), {})):
        r.blend(False, 255)
        r.alpha_test(False)
        r.dither(False)
        r.trilinear(False)
        r.depth(test=True, write=True, func="always")
        state()
        clocks = []
        for _ in range(RUNS):
            r.sync()
            r.clear_stats()
            for _ in range(TIMES):
                r.draw_batch([(x, y, 1000) for x, y in CORNERS], [0, 1, 2, 2, 1, 3], "list", **vertices)
            stats = r.stats()
            clocks.append(stats["clocks"] / stats["pixels"])
        clocks.sort()
        print(f"{name:28} {clocks[0]:.2f} to {clocks[-1]:.2f} clocks a pixel, {CLOCK / clocks[RUNS // 2]:4.1f} million a second, {100 * stats['written'] / stats['pixels']:3.0f}% written")
    link.write(FB_CTRL, shown)
