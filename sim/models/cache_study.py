"""How many texture blocks would the FPGA fetch, with a cache of another size or kind?

    python sim/models/cache_study.py

A few scenes are drawn on the reference model (no board, no simulator). The
model notes, pixel by pixel, which blocks of 64 texture words the hardware's
cache is asked for (CachedRasterModel in raster_model.py). That list is then
played to caches of several sizes, with one place for each block ("1 way",
what the hardware has) or two, and the fetches are counted: for the first
frame, when the cache is empty, and for the frame after it, which is what
every later frame costs.

A fetch is about 78 clocks of 83.33 MHz, 0.94 microseconds.
"""

import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "sw" / "host"))
sys.path.insert(0, str(ROOT / "sim" / "models"))

import raster  # noqa: E402
import raster_model as rm  # noqa: E402

W, H = 320, 240
FETCH_US = 78 / 83.33
CACHES = [(9, 1), (10, 1), (8, 2), (9, 2), (11, 1)]     # (log2 of the places, ways)


class Noting(rm.CachedRasterModel):
    """Notes every pixel's blocks and keeps no cache of its own."""

    def __init__(self, mem):
        super().__init__(mem)
        self.asked = []

    def looked_up(self, blocks):
        self.asked.append(blocks)


class Link:
    def __init__(self, model):
        self.model = model

    def write(self, addr, value):
        if raster.RAST <= addr < raster.RAST + 0x100:
            self.model.write(addr - raster.RAST, value)

    def read(self, addr):
        return 0


def fetches(frames, sets, ways):
    """The fetches of each frame, for one cache that lives through all of them."""
    cache = rm.BlockCache(sets, ways)
    return [sum(cache.use(block) for blocks in frame for block in blocks) for frame in frames]


def study(name, draw, frames=2):
    """`draw(r, mem, frame)` draws one frame (and puts the textures into
    `mem` if frame is 0)."""
    mem = {}
    model = Noting(mem)
    r = raster.Raster(Link(model), 0, W, H)
    r.dither(True)
    r.filter(True)
    asked = []
    for frame in range(frames):
        r.clear_depth()
        draw(r, mem, frame)
        asked.append(model.asked)
        model.asked = []
    pixels = len(asked[-1])
    different = len({block for blocks in asked[-1] for block in blocks})
    print(f"\n{name}\n  {pixels} textured pixels a frame, from {different} different blocks")
    print("  cache              first frame   every later frame")
    for sets, ways in CACHES:
        first, later = fetches(asked, sets, ways)[:2]
        print(f"  {(1 << sets) * ways:5d} blocks, {ways} way{'s' if ways > 1 else ' '}  {first:7d}      {later:7d}  "
              f"({later * FETCH_US / 1000:6.2f} ms, {later * 77 / pixels:5.2f} clocks a pixel)")


def put(mem, base, picture):
    for n, word in enumerate(raster.texture_words(picture)):
        mem[base + n] = word


def turned(r, x0, y0, x1, y1, angle, scale, shift=0.0):
    """A rectangle of two triangles that shows the texture turned by
    `angle` degrees, `scale` texels to a pixel."""
    c, s = math.cos(math.radians(angle)) * scale, math.sin(math.radians(angle)) * scale
    uv = lambda x, y: (c * x - s * y + shift, s * x + c * y + shift)  # noqa: E731
    r.triangle((x0, y0, 0), (x1, y0, 0), (x0, y1, 0), uvs=[uv(x0, y0), uv(x1, y0), uv(x0, y1)])
    r.triangle((x1, y0, 0), (x1, y1, 0), (x0, y1, 0), uvs=[uv(x1, y0), uv(x1, y1), uv(x0, y1)])


# ---- the scenes --------------------------------------------------------------------
def demo(r, mem, frame, tex=64):
    """What `raster.py demo` draws: two solids and the floor."""
    room, at = 2 * tex * tex, 2 * W * H
    if frame == 0:
        for n, picture in enumerate([raster.texture_crate(tex), raster.texture_tiles(tex), raster.texture_tiles(tex)]):
            put(mem, at + n * room, picture)
    solids = [(raster.cube(), (255, 250, 240), 1.25, (0.0, 0.0, 6.5), (0.011, 0.017, 0.005), False),
              (raster.octahedron(), (255, 255, 255), 2.2, (0.0, 0.0, 6.5), (-0.013, 0.008, 0.019), False)]
    for n, (shape, colour, size, centre, turn, round_) in enumerate(solids):
        r.texture(at + n * room, tex, levels=True)
        raster.draw_solid(r, shape, colour, size, centre, tuple((40 + frame) * t for t in turn), True, round_, tex, True)
    r.texture(at + 2 * room, tex, levels=True)
    raster.draw_floor(r, tex, True, slide=(40 + frame) * 0.02)


def large(scale):
    def draw(r, mem, frame):
        """One 256 x 256 texture all over the screen, turned by 25 degrees."""
        at = 2 * W * H
        if frame == 0:
            put(mem, at, raster.texture_tiles(256))
        r.texture(at, 256, levels=True)
        turned(r, 0, 0, W, H, 25, scale, shift=3.0 * frame)
    return draw


def many(count, apart):
    def draw(r, mem, frame):
        """`count` textures of 64 x 64 on 64 small rectangles, a different
        one on each next to the other; the textures `apart` words from each
        other in the memory."""
        at = 0x40000
        if frame == 0:
            for n in range(count):
                put(mem, at + n * apart, raster.texture_crate(64) if n % 2 else raster.texture_tiles(64))
        for j in range(8):
            for i in range(8):
                r.texture(at + ((3 * i + 5 * j) % count) * apart, 64, levels=True)
                turned(r, 40 * i, 30 * j, 40 * i + 40, 30 * j + 30, 10 * i, 1.0, shift=frame)
    return draw


if __name__ == "__main__":
    packed = -(-rm.pyramid_words(6) // rm.TEX_BLOCK) * rm.TEX_BLOCK       # a 64 x 64 texture and its mip levels, in whole blocks
    study("The demo: two solids and the floor, three textures of 64 x 64", demo)
    study("One texture of 256 x 256 all over the screen, a texel to a pixel, turned 25 degrees", large(1.0))
    study("The same, three texels to a pixel (drawn from a mip level)", large(3.0))
    study("The same, enlarged: a third of a texel to a pixel", large(1 / 3))
    study("8 textures of 64 x 64 on 64 rectangles, 0x8000 words apart in the memory", many(8, 0x8000))
    study(f"The same 8 textures, one right after the other ({packed} words apart)", many(8, packed))
    study("16 textures of 64 x 64, one right after the other", many(16, packed))
