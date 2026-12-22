"""How many texture blocks would the FPGA fetch, with a cache of another size or kind?

    python sim/models/cache_study.py
    python sim/models/cache_study.py collisions

A few scenes are drawn on the reference model (no board, no simulator). The
model notes, pixel by pixel, which blocks of 64 texture words the hardware's
cache is asked for (CachedRasterModel in raster_model.py). That list is then
played to caches of several sizes, with one place for each block ("1 way",
what the hardware has) or two, and the fetches are counted: for the first
frame, when the cache is empty, and for the frame after it, which is what
every later frame costs.

A fetch is about 78 clocks of 83.33 MHz, 0.94 microseconds.

The second half is for a design that is not built (docs/light-maps.md): a
pixel takes a texel of a wall's texture and then one of a light map, and the
two share the cache, or have half of it each, or the light map has a small
cache of its own. `collisions` plays the same scenes to caches that try to
keep blocks from throwing each other out: hashed places, two ways, a victim
cache; and to one in which a block can be anywhere, which has no collisions.

The scenes are drawn in several processes at once: half a minute in all.
"""

import math
import os
import random
import sys
from collections import OrderedDict
from concurrent.futures import ProcessPoolExecutor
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
    `mem` if frame is 0). Returns the lines to print."""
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
    lines = [f"\n{name}\n  {pixels} textured pixels a frame, from {different} different blocks",
             "  cache              first frame   every later frame"]
    for sets, ways in CACHES:
        first, later = fetches(asked, sets, ways)[:2]
        lines.append(f"  {(1 << sets) * ways:5d} blocks, {ways} way{'s' if ways > 1 else ' '}  {first:7d}      {later:7d}  "
                     f"({later * FETCH_US / 1000:6.2f} ms, {later * 77 / pixels:5.2f} clocks a pixel)")
    return "\n".join(lines)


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


# ---- a wall's texture and a light map (docs/light-maps.md) ----------------------------
ATLAS = 256            # the light maps are parts of one texture, 256 x 256
SLOT = 10              # the part for one: 9 x 9 texels are used, at the corners of 8 x 8 squares
PER_LINE = ATLAS // SLOT
FOCAL, NEAR = 160.0, 16.0
OFFSETS = [131 * k for k in range(8)]      # the light maps moved on by so many blocks in the memory


class NotingPixels(Noting):
    """Notes the blocks of each pixel together, however many texels it takes."""

    def _pixel(self, *args):
        self.asked.append([])
        super()._pixel(*args)

    def looked_up(self, blocks):
        self.asked[-1].extend(blocks)


class SharedCache:
    """One cache for both."""

    def __init__(self, sets, ways=1):
        self.both = rm.BlockCache(sets, ways)

    def use(self, wall, light):
        return sum(map(self.both.use, wall)), sum(map(self.both.use, light))


class SplitCache:
    """A part for each: half of the cache, or a cache of its own."""

    def __init__(self, wall_sets, light_sets):
        self.wall, self.light = rm.BlockCache(wall_sets), rm.BlockCache(light_sets)

    def use(self, wall, light):
        return sum(map(self.wall.use, wall)), sum(map(self.light.use, light))


LIGHT_CACHES = [("shared, 1024 blocks", lambda: SharedCache(10)), ("shared, 512 x 2 ways", lambda: SharedCache(9, 2)),
                ("split, 512 + 512", lambda: SplitCache(9, 9)), ("1024, and 64 more", lambda: SplitCache(10, 6)),
                ("1024, and 256 more", lambda: SplitCache(10, 8))]


# ---- against collisions ----------------------------------------------------------------
# Hashes: what a block's place is XORed with, made of the bits of its number
# above the place. The place's lowest two bits stay as they are, so that a
# pixel's own four blocks still have four places. (The tag stays the same:
# it has those upper bits, and with them the lower ones follow from the place.)
def folded(upper, sets):
    """The upper bits onto the place's bits from bit 2 up."""
    return upper << 2 & (1 << sets) - 1


def turned_round(upper, sets):
    """Their lowest onto the place's top bit, and so on down."""
    return sum((upper >> i & 1) << (sets - 1 - i) for i in range(min(sets - 2, 18 - sets)))


def multiplied(upper, sets):
    """Times an odd number, for a mix of them all."""
    return (upper * 0x9E5 & (1 << (sets - 2)) - 1) << 2


class TrickCache:
    """A cache with a hash of the place, `ways`, and a victim cache of so
    many blocks: the last ones thrown out, any of them anywhere in it."""

    def __init__(self, sets, ways=1, hashed=None, victims=0):
        self.sets, self.ways, self.victims = sets, ways, victims
        self.mixed = [hashed(upper, sets) if hashed else 0 for upper in range(1 << (18 - sets))]
        self.kept = [[] for _ in range(1 << sets)]        # a place's blocks, the one used last at the end
        self.thrown_out = OrderedDict()

    def use(self, block):
        there = self.kept[block % (1 << self.sets) ^ self.mixed[block >> self.sets]]
        if block in there:
            there.remove(block)
            there.append(block)
            return False
        out = there.pop(0) if len(there) == self.ways else None
        there.append(block)
        found = self.thrown_out.pop(block, False)
        if self.victims and out is not None:
            self.thrown_out[out] = True
            if len(self.thrown_out) > self.victims:
                self.thrown_out.popitem(last=False)
        return not found


class AnywhereCache:
    """A block can be in any place; the one used longest ago goes."""

    def __init__(self, blocks):
        self.blocks, self.kept = blocks, OrderedDict()

    def use(self, block):
        if block in self.kept:
            self.kept.move_to_end(block)
            return False
        self.kept[block] = True
        if len(self.kept) > self.blocks:
            self.kept.popitem(last=False)
        return True


class Pair:
    """A cache for the walls and one for the light maps; or one for both."""

    def __init__(self, wall, light=None):
        self.wall, self.light = wall, light or wall

    def use(self, wall, light):
        return sum(map(self.wall.use, wall)), sum(map(self.light.use, light))


def halves(*args, **kwargs):
    return lambda: Pair(TrickCache(*args, **kwargs), TrickCache(*args, **kwargs))


SHARED_TRICKS = [
    ("shared", lambda: Pair(TrickCache(10))),
    ("shared, folded", lambda: Pair(TrickCache(10, hashed=folded))),
    ("shared, turned round", lambda: Pair(TrickCache(10, hashed=turned_round))),
    ("shared, multiplied", lambda: Pair(TrickCache(10, hashed=multiplied))),
    ("shared, 8 victims", lambda: Pair(TrickCache(10, victims=8))),
    ("shared, 2 ways", lambda: Pair(TrickCache(9, 2))),
    ("shared, anywhere", lambda: Pair(AnywhereCache(1024)))]
SPLIT_TRICKS = [
    ("split", halves(9)),
    ("split, folded", halves(9, hashed=folded)),
    ("split, turned round", halves(9, hashed=turned_round)),
    ("split, multiplied", halves(9, hashed=multiplied)),
    ("split, 8 victims", halves(9, victims=8)),
    ("split, 2 ways each", halves(8, 2)),
    ("split, anywhere", lambda: Pair(AnywhereCache(512), AnywhereCache(512)))]


def trick_study(name, draw, frames=3):
    """A scene with one texture on a pixel, on the caches that are not split."""
    model = Noting({})
    r = raster.Raster(Link(model), 0, W, H)
    r.filter(True)
    drawn = []
    for frame in range(frames):
        model.asked = []
        draw(r, model.mem, frame)
        drawn.append(model.asked)
    lines = [f"\n{name}, no light maps: a later frame's fetches"]
    for title, make in SHARED_TRICKS:
        cache = make()
        for asked in drawn:
            count = sum(cache.use(blocks, ())[0] for blocks in asked)
        lines.append(f"  {title:20s}  {count:5d}")
    return "\n".join(lines)


def corridor(textures, in_order, length=1024):
    """Squares of 128 x 128 units, a unit being a texel of the wall's
    texture: (corner, one side's direction, the other's, their lengths, which
    texture, which part of the light maps' texture)."""
    rnd = random.Random(1)
    parts = list(range(PER_LINE * PER_LINE)) if in_order else rnd.sample(range(PER_LINE * PER_LINE), 200)
    out = []

    def add(corner, one, other, la, lb):
        out.append((corner, one, other, la, lb, rnd.randrange(textures), parts[len(out)]))

    for z in range(0, length, 128):
        for x in (-128, 0):                                   # floor and ceiling
            add((x, 56, z), (1, 0, 0), (0, 0, 1), 128, 128)
            add((x, -136, z), (1, 0, 0), (0, 0, 1), 128, 128)
        for x in (-128, 128):                                 # the sides
            add((x, -136, z), (0, 0, 1), (0, 1, 0), 128, 128)
            add((x, -8, z), (0, 0, 1), (0, 1, 0), 128, 64)
    for x in (-128, 0):                                       # the end
        add((x, -136, length), (1, 0, 0), (0, 1, 0), 128, 128)
        add((x, -8, length), (1, 0, 0), (0, 1, 0), 128, 64)
    return out


def draw_corridor(r, scene, eye, bind, coordinates):
    """The corridor seen from `eye` along it. `bind(texture)` chooses the
    texture, `coordinates(a, b, part)` gives u and v at a place of a square."""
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
        if len(seen) < 3:
            continue
        bind(texture)
        at = [(W / 2 + FOCAL * x / z, H / 2 + FOCAL * y / z, 65535 * (1 - NEAR / z)) for x, y, z, _a, _b in seen]
        uvs = [coordinates(a, b, part) for _x, _y, _z, a, b in seen]
        ws = [p[2] for p in seen]
        for n in range(1, len(seen) - 1):
            r.triangle(at[0], at[n], at[n + 1], uvs=[uvs[0], uvs[n], uvs[n + 1]], ws=[ws[0], ws[n], ws[n + 1]])


def light_study(name, size, textures, in_order=False, trilinear=False, frames=3, caches=None):
    """The corridor with `textures` textures of `size` x `size`, and a light
    map on everything. It is drawn with the walls' textures and then with the
    light maps, and the two lists of blocks are played to a cache together,
    pixel by pixel: the order in which one texture unit that each pixel
    visits twice would ask. Returns the lines to print."""
    model = NotingPixels({})
    r = raster.Raster(Link(model), 0, W, H)
    r.filter(True)
    start = 2 * W * H
    room = raster.texture_room(size, True)
    atlas = start + textures * room
    scene = corridor(textures, in_order)

    def lit(a, b, part):
        return (part % PER_LINE) * SLOT + 0.5 + a / 16, (part // PER_LINE) * SLOT + 0.5 + b / 16

    def on_wall(a, b, part):              # a quarter of a 256 x 256 texture, or all of a smaller one
        return a + 128 * (part & 1), b + 128 * (part >> 1 & 1)

    drawn = []
    for frame in range(frames):
        eye = 100 + 12 * frame
        r.trilinear(trilinear)
        model.asked = []
        draw_corridor(r, scene, eye, lambda n: r.texture(start + n * room, size, levels=True), on_wall)
        wall = model.asked
        r.trilinear(False)
        model.asked = []
        draw_corridor(r, scene, eye, lambda n: r.texture(atlas, ATLAS, levels=False), lit)
        assert len(wall) == len(model.asked)
        drawn.append(list(zip(wall, model.asked)))

    last = drawn[-1]
    kinds = [len({block for pixel in last for block in pixel[n]}) for n in (0, 1)]
    lines = [f"\n{name}\n  {len(last)} pixels a frame, from {kinds[0]} blocks of walls and {kinds[1]} of light maps",
             "  cache                 a later frame's fetches: middle of 8 places of the light maps    the worst"]
    for title, make in caches or LIGHT_CACHES:
        counts = []
        for offset in OFFSETS:
            cache = make()
            for frame in drawn:
                walls = lights = 0
                for wall, light in frame:
                    w, li = cache.use(wall, [block + offset for block in light])
                    walls, lights = walls + w, lights + li
            counts.append((walls + lights, walls, lights))
        total, walls, lights = sorted(counts)[len(counts) // 2]
        lines.append(f"  {title:20s}  {total:5d} ({walls:5d} walls, {lights:4d} light maps; {total * FETCH_US / 1000:5.2f} ms)"
                     f"      {max(counts)[0]:5d} ({max(counts)[0] * FETCH_US / 1000:5.2f} ms)")
    alone = rm.BlockCache(10)
    for frame in drawn:
        walls = sum(alone.use(block) for wall, _light in frame for block in wall)
    lines.append(f"  {'no light maps, 1024':20s}  {walls:5d}")
    return "\n".join(lines)


PACKED = -(-rm.pyramid_words(6) // rm.TEX_BLOCK) * rm.TEX_BLOCK       # a 64 x 64 texture and its mip levels, in whole blocks
STUDIES = [
    lambda: study("The demo: two solids and the floor, three textures of 64 x 64", demo),
    lambda: study("One texture of 256 x 256 all over the screen, a texel to a pixel, turned 25 degrees", large(1.0)),
    lambda: study("The same, three texels to a pixel (drawn from a mip level)", large(3.0)),
    lambda: study("The same, enlarged: a third of a texel to a pixel", large(1 / 3)),
    lambda: study("8 textures of 64 x 64 on 64 rectangles, 0x8000 words apart in the memory", many(8, 0x8000)),
    lambda: study(f"The same 8 textures, one right after the other ({PACKED} words apart)", many(8, PACKED)),
    lambda: study("16 textures of 64 x 64, one right after the other", many(16, PACKED)),
]
LIGHT_SCENES = [
    ("Light maps: a corridor, 8 textures of 64 x 64", 64, 8, {}),
    ("Light maps: 24 textures of 64 x 64", 64, 24, {}),
    ("Light maps: 8 textures of 128 x 128", 128, 8, {}),
    ("Light maps: 16 textures of 128 x 128", 128, 16, {}),
    ("Light maps: 4 textures of 256 x 256", 256, 4, {}),
    ("Light maps: 4 textures of 256 x 256, trilinear filtering on the walls", 256, 4, {"trilinear": True}),
    ("Light maps: 24 textures of 64 x 64, trilinear filtering on the walls", 64, 24, {"trilinear": True}),
    ("Light maps: 24 textures of 64 x 64, the light maps in the order of the walls", 64, 24, {"in_order": True}),
]


def lit(number, caches=None):
    name, size, textures, more = LIGHT_SCENES[number]
    return light_study(name, size, textures, caches=caches, **more)


# What to run: a function's name here and what it is given, so that another process can be told.
RUNS = [("STUDIES", n) for n in range(len(STUDIES))] + [("lit", n) for n in range(len(LIGHT_SCENES))]
COLLISIONS = [(kind, n) for n in range(len(LIGHT_SCENES)) for kind in ("shared", "split")] + [("one", n) for n in range(2)]


def run(job):
    kind, n = job
    if kind == "STUDIES":
        return STUDIES[n]()
    if kind == "one":
        return trick_study(*[("One texture of 256 x 256", large(1.0)),
                             ("8 textures of 64 x 64, 0x8000 words apart", many(8, 0x8000))][n])
    return lit(n, {"lit": None, "shared": SHARED_TRICKS, "split": SPLIT_TRICKS}[kind])


if __name__ == "__main__":
    jobs = COLLISIONS if "collisions" in sys.argv[1:] else RUNS
    with ProcessPoolExecutor(max_workers=min(12, os.cpu_count() or 1)) as pool:
        for text in pool.map(run, jobs):
            print(text, flush=True)
