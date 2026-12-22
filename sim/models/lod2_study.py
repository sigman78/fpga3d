"""Mip levels for the second texture: what do they save, and what do they cost?   (docs/second-texture-mip-levels.md)

    python sim/models/lod2_study.py [--out DIR]       the table, about half a minute; with --out the pictures too

A study, not part of the design. The corridor of sw/host/corridor.py, its
walls with a detail texture in the place of the light maps, on the reference
model with its texture cache. (The study was made with the second texture's
mip levels in a class here; since then the model has them itself.)

Clocks are not simulated. "visits" are the clocks that the pixels take in the
pipeline: one for each texture and level. "about" adds CLOCKS_A_BLOCK for each
block fetched, which is what the board needed for the corridor in one pass
(docs/two-textures.md: 26,647 clocks more for 327 blocks more). "Sparkle": by
how much a pixel's green (0 to 63) changes when the eye goes one unit on, the
mean of all pixels; the less the calmer."""
import argparse
import random
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "sim" / "models"), str(ROOT / "sw" / "host")]
import corridor  # noqa: E402
import raster  # noqa: E402
import raster_model as rm  # noqa: E402
from gfx import rgb  # noqa: E402

CLOCKS_A_BLOCK = 81
WAYS = ("none", "nearest", "trilinear")


class Levels2(rm.CachedRasterModel):
    visits, textured = 0, 0
    offset = None            # sixteenths: the second LOD is the first and this, in place of its own

    def level_from(self, second=False):
        if second and self.offset is not None:
            half = (not self.mode & rm.MODE_TRILINEAR) - (not self.tex2_bits & rm.TEX2_TRILINEAR)      # in the first's, and not for this one
            return self.params[rm.P_LOD] - 8 * half + self.offset & 0xFFFF, False
        return super().level_from(second)

    def looked_up(self, blocks, half=None):
        self.visits += 1
        super().looked_up(blocks, half)

    def _pixel(self, x, row, here, shade, texture):
        self.textured += texture
        super()._pixel(x, row, here, shade, texture)


def detail(size=64):
    """Grain round a grey in the middle, which "add signed" leaves as it is."""
    rnd = random.Random(5)
    return [[rgb(*[min(255, max(0, 128 + rnd.choice([-70, -30, 0, 30, 70])))] * 3) for _ in range(size)] for _ in range(size)]


def scene(job):
    size, density, way, first, eye, offset, stretch = job
    link = corridor.ModelLink()
    model = Levels2(link.mem)
    model.offset = offset
    link.units[1] = (raster.RAST, model)
    r = raster.Raster(link, 0, corridor.W, corridor.H)
    pieces = corridor.by_kind(corridor.corridor(len(corridor.TEXTURES)))
    textures = raster.Textures(r, 2 * corridor.W * corridor.H)
    walls = [textures.add(make()) for make in corridor.TEXTURES]
    grain = textures.add(detail(size), second=True)
    r.fog(False)
    r.blend(False)
    r.filter(True)
    r.dither(True)
    r.near_plane(corridor.NEAR)
    r.clear_depth()
    r.trilinear(first == "trilinear")
    r.texture2(grain._replace(levels=way != "none"), combine="add_signed", trilinear=way == "trilinear")
    corridor.draw_corridor(r, pieces, eye, lambda n: r.texture(walls[n]), lambda a, b, _p: (a, b), True,
                           lambda a, b, _p: (a * density, b * density * stretch))
    r.sync()
    return model.textured, model.visits, len(model.fetched), link.mem_read(0, corridor.W * corridor.H)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    kinds = [(64, 4, way, first) for first in ("nearest", "trilinear") for way in WAYS]
    kinds += [(size, density, way, "nearest") for size, density in ((64, 1), (256, 1), (256, 4)) for way in WAYS]
    jobs = [(*kind, corridor.EYE + further, None, 1) for kind in kinds for further in (0, 1)]
    print("second texture   of its texels to one   the first's   its      visits    blocks    clocks a pixel   sparkle")
    print("                 of the first's         levels        levels   a pixel   fetched   about")
    with ProcessPoolExecutor(12) as pool:
        drawn = list(pool.map(scene, jobs))
    for (size, density, way, first), now, later in zip(kinds, drawn[::2], drawn[1::2]):
        pixels, visits, blocks, words = now
        sparkle = sum(abs((a >> 5 & 63) - (b >> 5 & 63)) for a, b in zip(words, later[3])) / len(words)
        print(f"{size:3} x {size:3} {density:16}{'':16}{first:14}{way:9} {visits / pixels:5.0f} {blocks:11}"
              f" {(visits + CLOCKS_A_BLOCK * blocks) / pixels:12.2f} {sparkle:14.2f}")
        if args.out:
            corridor.save(words, args.out / f"{first}-{size}-{density}-{way}.png")

    print("\nthe second LOD as the first and an offset, against its own: pixels that differ, trilinear")
    pairs = [(64, density, "trilinear", "nearest", corridor.EYE, offset, stretch)
             for density, stretch in ((1, 1), (4, 1), (1, 8)) for offset in (None, 16 * (density.bit_length() - 1))]
    with ProcessPoolExecutor(12) as pool:
        drawn = [words for *_, words in pool.map(scene, pairs)]
    for (_size, density, *_, stretch), own, other in zip(pairs[::2], drawn[::2], drawn[1::2]):
        off = [max(abs((a >> 11) - (b >> 11)), abs((a >> 5 & 63) - (b >> 5 & 63)) // 2, abs((a & 31) - (b & 31))) for a, b in zip(own, other)]
        print(f"  u2 = {density} u, v2 = {density * stretch} v: {sum(o > 0 for o in off) / len(off):6.1%} differ,"
              f" {sum(o > 2 for o in off) / len(off):6.1%} by more than 2 of 31")


if __name__ == "__main__":
    main()
