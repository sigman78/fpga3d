"""Mip levels for the second texture: what do they save, and what do they cost?   (docs/second-texture-mip-levels.md)

    python sim/models/lod2_study.py [--out DIR]       the table, about half a minute; with --out the pictures too

A study, not part of the design. The corridor of sw/host/corridor.py, its
walls with a detail texture in the place of the light maps, on the reference
model with its texture cache. The second texture's mip levels are added here,
in a class of its own: its triangle LOD is made as the first one's is, from S2,
T2 and Q, and a pixel's level goes by it.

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
    way = "none"
    lod2, visits, textured = 0, 0, 0
    offset = None            # sixteenths: the second LOD is the first and this, in place of its own

    def _setup(self, odd=None):
        both = lambda at: [self.params[k] | self.params[k + 1] << 16 for k in range(at, at + 6, 2)]  # noqa: E731
        if rm.two_textures_on(self.mode) and self.way != "none":
            q = both(rm.P_Q) if self.mode & rm.MODE_PERSP else [rm.Q_ONE] * 3
            area = rm.edge_setup_words(self.params[:6], self.dst_h)       # (None: nothing is drawn)
            if area is not None:
                self.lod2 = rm.triangle_lod_word(self.params[:6], (both(rm.P_U2), both(rm.P_V2), q), self.way == "nearest", 0)
                if self.offset is not None:
                    self.lod2 = rm.triangle_lod_word(self.params[:6], (both(rm.P_U), both(rm.P_V), q), self.way == "nearest", self.offset & 0xFFF)
        super()._setup(odd)

    def points2(self, here):
        q = here[-1] if self.mode & rm.MODE_PERSP else rm.Q_ONE
        u, v = self.second_point(here)
        own, after, frac = rm.mip_levels(q, self.lod2, max(self.tex2.nu, self.tex2.nv))
        return {"none": ([(u, v, 0)], 0), "nearest": ([(u, v, own)], 0), "trilinear": ([(u, v, own), (u, v, after)], frac)}[self.way]

    def _pixel(self, x, row, here, shade, texture):
        self.here = here
        rm.RasterModel._pixel(self, x, row, here, shade, texture)
        if texture:
            self.textured += 1
            two = rm.two_textures_on(self.mode)
            firsts, seconds = self.texture_points(here)[0], self.points2(here)[0] if two else []
            self.visits += len(firsts) + len(seconds)
            for point in firsts:
                self.looked_up(self._blocks(self.texels_around(*point)[0]), 0 if two else None)
            for point in seconds:
                self.looked_up(self._blocks(self.texels_around(*point, second=True)[0]), 1)

    def texel(self, u, v, level=0, second=False):
        if not second:
            return super().texel(u, v, level)
        points, frac = self.points2(self.here)
        colours = [super(Levels2, self).texel(*point, second=True) for point in points]
        return [a + (((b - a) * frac) >> 4) for a, b in zip(colours[0], colours[-1])]


def detail(size=64):
    """Grain round a grey in the middle, which "add signed" leaves as it is."""
    rnd = random.Random(5)
    return [[rgb(*[min(255, max(0, 128 + rnd.choice([-70, -30, 0, 30, 70])))] * 3) for _ in range(size)] for _ in range(size)]


def scene(job):
    size, density, way, first, eye, offset, stretch = job
    link = corridor.ModelLink()
    model = Levels2(link.mem)
    model.way, model.offset = way, offset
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
    r.texture2(grain, combine="add_signed")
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
