"""A corridor lit by light maps: a scene for docs/two-textures.md.

    python sw/host/corridor.py --out corridor.png           # on the board, and its picture read back
    python sw/host/corridor.py --model --out corridor.png   # on the reference model: no board
    python sw/host/corridor.py --compare                    # on both, and the pictures compared
    python sw/host/corridor.py --one-pass                   # both textures on every pixel, where the design has that
    python sw/host/corridor.py --show walls                 # without the light maps; or `lights`, those alone

Every surface has a texture of its own kind (brick, floor, ceiling, crate)
and a light map, a coarse picture of how much light falls on it: a texel of
the light map for each 16 x 16 texels of the wall, all of them parts of one
texture of 256 x 256.

It is drawn in two passes: the walls, and then the same triangles again
with their light maps in the multiplying blend mode (BLD-10), where the depth
is equal. That is how a light map is drawn without a second texture on a
pixel, and it is the picture to hold a design with one (TEX-02) against. With
--one-pass it is drawn that way: each pixel once, its texture times its light.

sim/models/cache_study.py uses the same corridor to count texture fetches.
"""

import argparse
import math
import random
import sys
from pathlib import Path

import raster
from gfx import BLT, Gfx, rgb

W, H = 320, 240
FOCAL, NEAR = 160.0, 16.0
LENGTH = 1024          # units; a unit is a texel of a wall's texture
SQUARE = 128           # the surfaces are squares of this many units, or half of one
LUXEL = 16             # units to a texel of a light map
ATLAS = 256            # the light maps are parts of one texture, 256 x 256
SLOT = 10              # the part for one: 9 x 9 texels, at the corners of 8 x 8 squares, and before them one more
PER_LINE = ATLAS // SLOT
EYE = 100              # how far along the corridor the eye is
FLOOR, CEILING = 56, -136      # y goes down, and the eye is at 0

# Lamps: where, their colour, how bright, and at what distance half of that is left.
LAMPS = [((0, -112, 230), (1.0, 0.86, 0.62), 1.6, 110.0),
         ((-100, -40, 520), (1.0, 0.42, 0.22), 1.3, 80.0),
         ((0, -112, 800), (0.62, 0.78, 1.0), 1.8, 130.0)]
AMBIENT = 0.09


# ---- the scene ---------------------------------------------------------------------
def corridor(textures, in_order=False, length=LENGTH):
    """The surfaces: (corner, one side's direction, the other's, their
    lengths, which of `textures` textures, which part of the light maps'
    texture). The parts are given out at random, as they come out when a
    whole level is packed, or `in_order`."""
    rnd = random.Random(1)
    parts = list(range(PER_LINE * PER_LINE)) if in_order else rnd.sample(range(PER_LINE * PER_LINE), 200)
    out = []

    def add(corner, one, other, la, lb):
        out.append((corner, one, other, la, lb, rnd.randrange(textures), parts[len(out)]))

    for z in range(0, length, SQUARE):
        for x in (-SQUARE, 0):
            add((x, FLOOR, z), (1, 0, 0), (0, 0, 1), SQUARE, SQUARE)
            add((x, CEILING, z), (1, 0, 0), (0, 0, 1), SQUARE, SQUARE)
        for x in (-SQUARE, SQUARE):                           # the sides
            add((x, CEILING, z), (0, 0, 1), (0, 1, 0), SQUARE, SQUARE)
            add((x, CEILING + SQUARE, z), (0, 0, 1), (0, 1, 0), SQUARE, SQUARE // 2)
    for x in (-SQUARE, 0):                                    # the end
        add((x, CEILING, length), (1, 0, 0), (0, 1, 0), SQUARE, SQUARE)
        add((x, CEILING + SQUARE, length), (1, 0, 0), (0, 1, 0), SQUARE, SQUARE // 2)
    return out


def clipped(points, inside):
    """A flat piece without what is beyond a plane: `inside(point)` is above
    0 on the side that stays, and changes evenly from point to point."""
    out = []
    for p, q in zip(points, points[1:] + points[:1]):
        dp, dq = inside(p), inside(q)
        if dp >= 0:
            out.append(p)
        if (dp >= 0) != (dq >= 0):
            f = dp / (dp - dq)
            out.append(tuple(a + f * (b - a) for a, b in zip(p, q)))
    return out


# The view's four sides, a little outside the screen's.
SIDES = [lambda p, s=s: (W / 2 + 4) / FOCAL * p[2] + s * p[0] for s in (1, -1)] + \
        [lambda p, s=s: (H / 2 + 4) / FOCAL * p[2] + s * p[1] for s in (1, -1)]


def draw_corridor(r, scene, eye, bind, coordinates, clip=False, second=None):
    """The corridor seen from `eye` along it. `bind(texture)` chooses the
    texture, `coordinates(a, b, part)` gives u and v at a place of a surface,
    and `second`, the same way, those in a second texture (Raster.texture2).
    With `clip` the surfaces are clipped to the view and not only at the near
    plane: the rasteriser steps over what is beside the screen, a clock a
    pixel."""
    for corner, one, other, la, lb, texture, part in scene:
        square = []
        for i, j in ((0, 0), (1, 0), (1, 1), (0, 1)):
            x, y, z = (corner[k] + one[k] * la * i + other[k] * lb * j for k in range(3))
            square.append((x, y, z - eye, la * i, lb * j))
        seen = []                                             # clipped at the near plane
        for p, q in zip(square, square[1:] + square[:1]):
            if p[2] >= NEAR:
                seen.append(p)
            if (p[2] >= NEAR) != (q[2] >= NEAR):
                f = (NEAR - p[2]) / (q[2] - p[2])
                seen.append(tuple(a + f * (b - a) for a, b in zip(p, q)))
        if clip:
            for side in SIDES:
                seen = clipped(seen, side)
        if len(seen) < 3:
            continue
        bind(texture)
        at = [(W / 2 + FOCAL * x / z, H / 2 + FOCAL * y / z, 65535 * (1 - NEAR / z)) for x, y, z, _a, _b in seen]
        uvs = [coordinates(a, b, part) for _x, _y, _z, a, b in seen]
        uvs2 = [second(a, b, part) for _x, _y, _z, a, b in seen] if second else None
        ws = [p[2] for p in seen]
        for n in range(1, len(seen) - 1):
            r.triangle(at[0], at[n], at[n + 1], uvs=[uvs[0], uvs[n], uvs[n + 1]], ws=[ws[0], ws[n], ws[n + 1]],
                       uvs2=[uvs2[0], uvs2[n], uvs2[n + 1]] if second else None)


def on_light_map(a, b, part):
    """Where a place of a surface is in the light maps' texture: from the
    centre of its first texel to the centre of its last. Its part has one
    texel before the first, the same as that: in perspective a coordinate
    can come out a sixteenth of a texel too small (rtl/rast/rast_persp.sv),
    and the filter then takes a sixteenth of the texel before. Without it
    there are faint seams between the surfaces."""
    return (part % PER_LINE) * SLOT + 1.5 + a / LUXEL, (part // PER_LINE) * SLOT + 1.5 + b / LUXEL


# ---- light -------------------------------------------------------------------------
def light_at(place, normal):
    """The light that falls on a surface at `place`: red, green, blue, 0 to 1.
    (Nothing stands in its way: there are no shadows.)"""
    total = [AMBIENT] * 3
    for lamp, colour, bright, reach in LAMPS:
        to = [lamp[k] - place[k] for k in range(3)]
        distance = math.sqrt(sum(d * d for d in to))
        facing = sum(d * n for d, n in zip(to, normal)) / max(distance, 1.0)
        if facing > 0:
            for k in range(3):
                total[k] += colour[k] * bright * facing / (1 + (distance / reach) ** 2)
    return [min(1.0, part) for part in total]


def light_maps(scene):
    """The texture of all light maps: rows of 16-bit colours."""
    rows = [[0] * ATLAS for _ in range(ATLAS)]
    for corner, one, other, la, lb, _texture, part in scene:
        normal = [one[1] * other[2] - one[2] * other[1], one[2] * other[0] - one[0] * other[2],
                  one[0] * other[1] - one[1] * other[0]]
        inside = [0 - corner[0] - one[0] * la / 2 - other[0] * lb / 2, -40 - corner[1] - one[1] * la / 2 - other[1] * lb / 2,
                  LENGTH / 2 - corner[2]]
        if sum(n * d for n, d in zip(normal, inside)) < 0:
            normal = [-n for n in normal]
        left, top = (part % PER_LINE) * SLOT, (part // PER_LINE) * SLOT
        for j in range(SLOT):
            for i in range(SLOT):         # (before the first one the first again, beyond the last the last)
                a, b = min(max(i - 1, 0) * LUXEL, la), min(max(j - 1, 0) * LUXEL, lb)
                light = light_at([corner[k] + one[k] * a + other[k] * b for k in range(3)], normal)
                rows[top + j][left + i] = rgb(*(round(255 * v) for v in light))
    return rows


# ---- the walls' textures ---------------------------------------------------------------
def texture_bricks(size=64):
    rnd = random.Random(2)
    shade = [[rnd.randint(-22, 22) for _ in range(2)] for _ in range(4)]
    rows = []
    for y in range(size):
        row = []
        for x in range(size):
            course, down = divmod(y, size // 4)
            brick, along = divmod((x + (course % 2) * size // 4) % size, size // 2)
            if down < 2 or along < 2:
                level, warm = 120 + rnd.randint(-8, 8), 0.95
            else:
                level, warm = 205 + shade[course][brick] + rnd.randint(-12, 12), 0.72
            row.append(rgb(level, int(level * warm), int(level * (warm - 0.12))))
        rows.append(row)
    return rows


def texture_slabs(size=64):
    rnd = random.Random(3)
    rows = []
    for y in range(size):
        row = []
        for x in range(size):
            joint = x % (size // 2) < 1 or y % (size // 2) < 1
            tone = 14 * ((x // (size // 2) + y // (size // 2)) % 2)
            level = 95 if joint else 190 + tone + rnd.randint(-14, 14)
            row.append(rgb(level, level, int(level * 0.93)))
        rows.append(row)
    return rows


def texture_boards(size=64):
    rnd = random.Random(4)
    streak = [rnd.randint(-14, 14) for _ in range(size)]
    rows = []
    for y in range(size):
        row = []
        for x in range(size):
            level = 80 if x % (size // 4) == 0 else 185 + streak[x] + rnd.randint(-6, 6)
            row.append(rgb(level, int(level * 0.8), int(level * 0.58)))
        rows.append(row)
    return rows


TEXTURES = [texture_bricks, texture_slabs, texture_boards, raster.texture_crate]


def by_kind(scene):
    """The scene with each surface's texture chosen by what it is."""
    out = []
    for corner, one, other, la, lb, _texture, part in scene:
        kind = 3 if corner[2] == LENGTH else 0 if other == (0, 1, 0) else 1 if corner[1] == FLOOR else 2
        out.append((corner, one, other, la, lb, kind, part))
    return out


# ---- drawing it ------------------------------------------------------------------------
class ModelLink:
    """The reference models in the place of the board: registers and memory."""

    def __init__(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "sim" / "models"))
        import blit_model
        import raster_model
        self.mem = {}
        self.units = [(BLT, blit_model.BlitModel(self.mem)), (raster.RAST, raster_model.CachedRasterModel(self.mem))]

    def write(self, addr, value):
        for first, unit in self.units:
            if first <= addr < first + 0x100:
                unit.write(addr - first, value)

    def read(self, addr):
        for first, unit in self.units:
            if first <= addr < first + 0x100:
                return unit.read(addr - first)
        return 0

    def mem_write(self, addr, words):
        self.mem.update(enumerate(words, addr))

    def mem_read(self, addr, count):
        return [self.mem.get(addr + n, 0) for n in range(count)]


def draw(link, show="both", eye=EYE, trilinear=False, clip=True, fmt="indexed", say=print, one_pass=False, dither=True):
    """Draw the corridor into the first page and return its words. `show`:
    "walls", "lights" or "both"; with `one_pass` "both" is one pass with two
    textures on every pixel."""
    g, r = Gfx(link, 0, W, H), raster.Raster(link, 0, W, H)
    r.send_as(fmt)
    scene = by_kind(corridor(len(TEXTURES)))
    textures = raster.Textures(r, 2 * W * H)
    walls = [textures.add(make()) for make in TEXTURES]
    lights = textures.add(light_maps(scene), levels=False, second=True)
    g.clear(0)
    g.show()
    r.fog(False)
    r.blend(False)
    r.filter(True)
    r.dither(dither)
    r.near_plane(NEAR)
    r.clear_depth()

    def draw_all(name, bind, coordinates, second=None):
        r.sync()
        r.clear_stats()
        draw_corridor(r, scene, eye, bind, coordinates, clip, second)
        n = r.stats()
        say(f"{name}: {n['triangles']} triangles, {n['pixels']} pixels, {n['written']} written, {n['fetched']} blocks fetched"
            + (f", {n['clocks']} clocks: {n['clocks'] / max(1, n['pixels']):.2f} a pixel" if n["clocks"] else ""))

    if show == "both" and one_pass:
        r.trilinear(trilinear)
        r.texture2(lights)
        draw_all("walls with their light maps", lambda n: r.texture(walls[n]), lambda a, b, _part: (a, b), on_light_map)
        r.texture2(None)
        r.trilinear(False)
        return link.mem_read(0, W * H)
    if show in ("walls", "both"):
        r.trilinear(trilinear)
        r.depth(func="less")
        draw_all("walls", lambda n: r.texture(walls[n]), lambda a, b, _part: (a, b))
    r.trilinear(False)
    if show == "both":
        r.depth(write=False, func="equal")
        r.blend(True, mode="multiply")
    if show in ("lights", "both"):
        draw_all("light maps", lambda _n: r.texture(lights), on_light_map)
    r.blend(False, mode="over")
    r.depth(func="less")
    r.sync()
    return link.mem_read(0, W * H)


def save(words, path):
    """The picture as a file, twice as large, as the display shows it."""
    from PIL import Image
    image = Image.new("RGB", (W, H))
    image.putdata([((w >> 11) * 255 // 31, (w >> 5 & 63) * 255 // 63, (w & 31) * 255 // 31) for w in words])
    image.resize((2 * W, 2 * H), Image.NEAREST).save(path)


def main():
    from hostlink import HostLink

    parser = argparse.ArgumentParser(description="A corridor with light maps, drawn in two passes or in one.")
    parser.add_argument("--port", default="/dev/ttyUSB0")
    parser.add_argument("--show", choices=("both", "walls", "lights"), default="both")
    parser.add_argument("--eye", type=float, default=EYE, help=f"how far along the corridor the eye is (default {EYE})")
    parser.add_argument("--trilinear", action="store_true", help="trilinear filtering on the walls")
    parser.add_argument("--one-pass", action="store_true", help="walls and light maps together, with two textures on every pixel")
    parser.add_argument("--no-clip", action="store_true",
                        help="surfaces clipped at the near plane only: they reach far past the screen, which takes time")
    parser.add_argument("--out", metavar="FILE", help="save the picture")
    parser.add_argument("--model", action="store_true", help="draw on the reference model: no board")
    parser.add_argument("--compare", action="store_true", help="draw on the board and on the model, and compare")
    args = parser.parse_args()

    what = (args.show, args.eye, args.trilinear, not args.no_clip)
    if args.model:
        words = draw(ModelLink(), *what, one_pass=args.one_pass)
    else:
        with HostLink(args.port) as link:
            if not raster.has_blend_modes(link) or not raster.has_depth_state(link):
                sys.exit("the design on the board has no multiplying blend mode")
            if args.one_pass and not raster.has_two_textures(link):
                sys.exit("the design on the board has one texture a pixel: leave --one-pass out, or add --model")
            fmt = raster.format_of(link)
            words = draw(link, *what, fmt=fmt, one_pass=args.one_pass)
        if args.compare:
            wrong = sum(a != b for a, b in zip(words, draw(ModelLink(), *what, fmt=fmt, one_pass=args.one_pass,
                                                          say=lambda _text: None)))
            print(f"{wrong} of {len(words)} pixels differ from the model's" if wrong else "the same as the model's, every pixel")
            if wrong:
                return 1
    if args.out:
        save(words, args.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
