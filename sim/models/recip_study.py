"""Attribute setup with one reciprocal of the area in place of a division for
each word: what changes in the words, and what that does to the pixels?

    python sim/models/recip_study.py words [triangles, default 100000]
    python sim/models/recip_study.py pixels [triangles, default 3000]
    python sim/models/recip_study.py pictures
    python sim/models/recip_study.py rule [triangles, default 100000]

A study, not part of the design. Attribute setup as built
(rtl/rast/rast_attr_setup.sv) divides three times for each attribute, 70
clocks a division. The other way is one reciprocal of the area a triangle,
and a multiplication where a division was. setup_study.py looked at that on
4,000 triangles and compared with the exact words; this one asks what it
means for a pixel, and compares with the words of the design as built
(`fixed` in setup_study.py: the same sums as `attr_setup_words` in
raster_model.py), since that is what a change would be measured against.

The ways, each named as in setup_study.py:

  recip R    inverse = 2**(R + bits of the area) // area: R bits and one
             more. A word is (dividend * inverse + a half) >> the same
             shift, with the whole dividend (53 bits for a gradient, 66 for
             a start value).
  r R n N    the same with the dividend cut to its upper N bits first: an N
             by R + 1 bit multiplication.
  design     the arithmetic of docs/attribute-reciprocal.md, as the hardware
             is to do it (class Design): the area moved left until its bit
             31 is set, a reciprocal of 34 bits of that, the whole dividend
             times it, moved right and rounded. No half of the area in the
             dividend. It is `recip 33` but for areas that are a power of
             two.

Three parts:

  words      on many triangles: how many get the words of today, and the
             largest difference of a word, in its last bit. Values whose
             gradient does not fit 32 bits (a triangle thinner than a
             pixel: the words wrap around) are counted apart.
  pixels     on fewer triangles, every pixel: how many get another depth
             (16 bits) or another colour part (8 bits) than today, and by
             how much; and for a sample of pixels the texture coordinates
             as the hardware divides them (raster_model.perspective: 12
             bits, sixteenths of a texel).
  pictures   scenes drawn on the model each way: pixels whose colour or
             depth differs from today's. One scene is made to be hard: pairs
             of triangles in nearly the same plane, where which one a pixel
             shows hangs on the last depth step.
  rule       for `design` only: each of a value's three quotients (per
             pixel, per row before the step's product is added, the start)
             against the exact quotient: how far apart at most.
"""

import math
import random
import sys
from fractions import Fraction

import numpy as np

import setup_study as ss
from setup_study import SUB, raster, rm, cache_study

W, H = cache_study.W, cache_study.H
KINDS = ("depth", "colour", "texture")


class Design(ss.Fixed):
    """The arithmetic of the design: see the top."""
    name = "design"
    BITS = 34

    @classmethod
    def reciprocal(cls, area):
        """(inverse, n): the area moved left n bits has bit 31 set, and
        inverse is 2**65 - 1 divided by that: 34 bits, the top one set."""
        n = 32 - area.bit_length()
        return ((1 << (31 + cls.BITS)) - 1) // (area << n), n

    @classmethod
    def quotients(cls, across, down, along, area):
        inverse, n = cls.reciprocal(area)

        def quotient(dividend):
            return ((dividend * inverse >> (30 + cls.BITS - n)) + 1) >> 1

        return quotient(across * SUB), quotient(down * SUB), quotient(along)

    def plane(self, a, b, c, part, x, row, step, bias):
        across, down, area, _ = self.steps(a, b, c, part)
        along = across * (SUB * x + ss.HALF - a[0]) + down * (SUB * row + ss.HALF - a[1])
        per_px, down_q, start_q = self.quotients(across, down, along, area)
        return ss.six(part[0][0] + bias * 32768 + start_q, down_q + step * per_px, per_px)


def ways():
    return [Design(), ss.Recip(24), ss.Recip(28), ss.Recip(32), ss.Recip(33), ss.Recip(36), ss.Recip(40), ss.Recip(50),
            ss.Recip(32, 32), ss.Recip(33, 34), ss.Recip(36, 36), ss.Recip(40, 40), ss.Recip(50, 34), ss.Recip(33, 51)]


def signed32(value):
    value &= 0xFFFFFFFF
    return value - (1 << 32) if value >> 31 else value


def geometry(args):
    """What every way needs of a triangle: the vertices in order, where the
    interpolation starts, and each attribute's values at the vertices in
    1/65536 as attribute setup gets them: (kind, ([va, vb, vc], 65536), bias)."""
    a, b, c, colors, uvs, height, ws, wrap, _mip = args[:9]
    fixed = ss.Fixed()
    stepped = fixed.perspective(uvs, ws, wrap)
    verts = (a, b, c)
    order = sorted(range(3), key=lambda i: (verts[i][1], verts[i][0]))
    a, b, c = (verts[i] for i in order)
    area2 = (b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1])
    top, bottom = max(raster.first_row(a[1]), 0), min(raster.first_row(c[1]), height)
    middle = min(max(raster.first_row(b[1]), top), bottom)
    left = area2 < 0
    major = raster.Edge(a, c)
    x_first = major.at_row(top)[0] - (1 if left else 0)

    def in_order(part):
        return [part[0][i] for i in order], part[1]

    parts = [("depth", in_order(fixed.ints([v[2] for v in verts])), 1)]
    parts += [("colour", in_order(fixed.ints([colour[n] for colour in colors])), 1) for n in range(3)]
    parts += [("texture", in_order(part), 0) for part in stepped]
    thin = []
    for _kind, part, _bias in parts:
        across, down, area, _ = fixed.steps(a, b, c, part)
        thin.append(max(abs(across), abs(down)) * SUB >= area << 30)
    return dict(a=a, b=b, c=c, top=top, middle=middle, bottom=bottom, major=major, x_first=x_first,
                step=major.dx // major.dy, parts=parts, thin=thin)


def planes(way, g):
    """Each attribute's (start, per row, per pixel) as signed 32-bit numbers."""
    out = []
    for _kind, part, bias in g["parts"]:
        w = way.plane(g["a"], g["b"], g["c"], part, g["x_first"], g["top"], g["step"], bias)
        out.append(tuple(ss.signed(w[i], w[i + 1]) for i in (0, 2, 4)))
    return out


def apart(x, y):
    return abs((x - y + (1 << 31)) % (1 << 32) - (1 << 31))


# ---- words ------------------------------------------------------------------------------
def words(count):
    rng = random.Random(11)
    for name, kind in (("Around a 320 x 240 screen", "on screen"), ("Extreme: huge, slivers, tiny, nearly flat", "extreme")):
        calls = ss.random_triangles(rng, count, kind)
        all_ways = ways()
        same = [0] * len(all_ways)
        most = [dict.fromkeys(KINDS, 0) for _ in all_ways]
        thin_differs = [0] * len(all_ways)
        values = thin_values = 0
        fixed = ss.Fixed()
        for args in calls:
            g = geometry(args)
            today = planes(fixed, g)
            values += len(today)
            thin_values += sum(g["thin"])
            for n, way in enumerate(all_ways):
                got = planes(way, g)
                same[n] += got == today
                for (kind, _part, _bias), thin, new, old in zip(g["parts"], g["thin"], got, today):
                    d = max(apart(x, y) for x, y in zip(new, old))
                    if thin:
                        thin_differs[n] += d != 0
                    else:
                        most[n][kind] = max(most[n][kind], d)
        print(f"\n{name}: {len(calls)} triangles, {values} values, of which {thin_values} have a gradient that does not fit 32 bits")
        print(f"  {'':12} same words   largest difference of a word that fits (2**-16)    values that do not fit")
        print(f"  {'':12} as today     {'depth':>10} {'colour':>10} {'texture':>12}                  and differ")
        for n, way in enumerate(all_ways):
            m = most[n]
            print(f"  {way.name:12} {100 * same[n] / len(calls):7.2f}%    {m['depth']:10d} {m['colour']:10d} {m['texture']:12d} {thin_differs[n]:27d}")


# ---- pixels -----------------------------------------------------------------------------
def spans(g):
    """The triangle's pixels on the screen: arrays of x and row."""
    xs, rows = [], []
    a, b, c = g["a"], g["b"], g["c"]
    upper = raster.Edge(a, b) if g["middle"] > g["top"] else None
    lower = raster.Edge(b, c) if g["bottom"] > g["middle"] else None
    for row in range(g["top"], g["bottom"]):
        one = g["major"].at_row(row)[0]
        other = (upper if row < g["middle"] else lower).at_row(row)[0]
        lo, hi = max(min(one, other), 0), min(max(one, other), W)
        if hi > lo:
            xs.append(np.arange(lo, hi, dtype=np.int64))
            rows.append(np.full(hi - lo, row, dtype=np.int64))
    if not xs:
        return None
    return np.concatenate(xs), np.concatenate(rows)


def at_pixels(plane, g, xs, rows):
    """An attribute's 32-bit number at each pixel, as the drawing adds it up."""
    start, per_row, per_px = plane
    down = signed32(per_row - g["step"] * per_px)
    return (start + (rows - g["top"]) * down + (xs - g["x_first"]) * per_px) & 0xFFFFFFFF


def pixels(count, sample=48):
    rng = random.Random(12)
    calls = ss.random_triangles(rng, count, "on screen")
    all_ways = ways()
    fixed = ss.Fixed()
    stats = [dict(depth=0, depth_most=0, colour=0, colour_most=0, tex=0, tex_most=0, triangles=0) for _ in all_ways]
    total = dict(pixels=0, parts=0, tex=0, skipped=0, triangles=0)
    for args in calls:
        g = geometry(args)
        if any(g["thin"]):
            total["skipped"] += 1
            continue
        where = spans(g)
        if where is None:
            continue
        xs, rows = where
        total["triangles"] += 1
        total["pixels"] += len(xs)
        total["parts"] += 3 * len(xs)
        today = planes(fixed, g)
        base = [at_pixels(plane, g, xs, rows) for plane in today]
        picked = [rng.randrange(len(xs)) for _ in range(min(sample, len(xs)))]
        base_uv = [rm.perspective(*(int(base[k][i]) for k in (4, 5, 6))) for i in picked]
        total["tex"] += len(picked)
        for n, way in enumerate(all_ways):
            got = [at_pixels(plane, g, xs, rows) for plane in planes(way, g)]
            s = stats[n]
            d = np.abs((got[0] >> 16) - (base[0] >> 16))
            hit = int(np.count_nonzero(d))
            s["depth"] += hit
            s["depth_most"] = max(s["depth_most"], int(d.max()))
            s["triangles"] += hit > 0
            for k in (1, 2, 3):
                d = np.abs(((got[k] >> 16) & 0xFF) - ((base[k] >> 16) & 0xFF))
                d = np.minimum(d, 256 - d)
                s["colour"] += int(np.count_nonzero(d))
                s["colour_most"] = max(s["colour_most"], int(d.max()))
            for i, old in zip(picked, base_uv):
                new = rm.perspective(*(int(got[k][i]) for k in (4, 5, 6)))
                if new != old:
                    s["tex"] += 1
                    far = max(min((x - y) % 4096, (y - x) % 4096) for x, y in zip(new, old))
                    s["tex_most"] = max(s["tex_most"], far)
    print(f"\nEvery pixel of {total['triangles']} triangles around a 320 x 240 screen ({total['skipped']} thinner than a pixel left out): "
          f"{total['pixels']} pixels,\n{total['parts']} colour parts; texture coordinates at {total['tex']} of the pixels. Against the words of today:")
    print(f"  {'':12} {'depth (16 bits)':>32}   {'colour part (8 bits)':>24}   {'u or v (sixteenths of a texel)':>32}")
    print(f"  {'':12} {'pixels':>10} {'one in':>10} {'most':>5} {'tris':>5}   {'parts':>10} {'one in':>8} {'most':>4}   {'pixels':>10} {'one in':>10} {'most':>8}")

    def one_in(hits, of):
        return f"{of / hits:,.0f}" if hits else "-"

    for n, way in enumerate(all_ways):
        s = stats[n]
        print(f"  {way.name:12} {s['depth']:10d} {one_in(s['depth'], total['pixels']):>10} {s['depth_most']:5d} {s['triangles']:5d}   "
              f"{s['colour']:10d} {one_in(s['colour'], total['parts']):>8} {s['colour_most']:4d}   "
              f"{s['tex']:10d} {one_in(s['tex'], total['tex']):>10} {s['tex_most']:8d}")


# ---- pictures ---------------------------------------------------------------------------
def nearly_one_plane(seed, pairs=24):
    """Pairs of triangles over the same three points, the second one's
    depths up to 3 steps from the first one's at each vertex: the two planes
    cross inside the triangle, and around the crossing which of the two a
    pixel shows hangs on the last depth step. One of a pair is red, the other
    blue, so a pixel that changes hands shows."""
    rng = random.Random(seed)
    scene = []
    for _ in range(pairs):
        pts = [(rng.uniform(-20, 340), rng.uniform(-20, 260)) for _ in range(3)]
        zs = [rng.randint(8, 65000) for _ in range(3)]
        uvs = [tuple(Fraction(rng.randint(-200 * 256, 200 * 256), 256) for _ in range(2)) for _ in range(3)]
        ws = [2.0 ** rng.uniform(0, math.log2(30.0)) for _ in range(3)]
        scene.append(([(x, y, z) for (x, y), z in zip(pts, zs)], [(255, 40, 40)] * 3, uvs, ws))
        scene.append(([(x, y, z + rng.randint(-3, 3)) for (x, y), z in zip(pts, zs)], [(40, 40, 255)] * 3, uvs, ws))

    def draw(r, mem, frame):
        at = 2 * W * H
        cache_study.put(mem, at, raster.texture_crate(64))
        r.texture(at, 64, levels=True)
        for verts, colors, uvs, ws in scene:
            r.triangle(*verts, colors=colors, uvs=uvs, ws=ws)
    return draw


def pictures():
    original = raster.triangle_words
    scenes = [("the demo, frame 0", cache_study.demo, 0), ("the demo, frame 9", cache_study.demo, 9),
              ("the demo, frame 30", cache_study.demo, 30)]
    scenes += [(f"60 random triangles, seed {seed}", ss.scattered(seed), 0) for seed in (3, 4, 5, 6)]
    scenes += [(f"24 pairs in nearly one plane, seed {seed}", nearly_one_plane(seed), 0) for seed in (1, 2)]
    some = [way for way in ways() if way.name in ("design", "recip 24", "recip 28", "recip 32", "recip 33", "recip 36", "recip 40",
                                                   "r 33 n 34", "r 36 n 36", "r 40 n 40")]

    def draw(way, scene, frame):
        mem = {}
        model = rm.RasterModel(mem)
        r = raster.Raster(cache_study.Link(model), 0, W, H, fmt="pc_setup")
        r.dither(True)
        r.filter(True)
        r.trilinear(True)
        raster.triangle_words = lambda *args: ss.set_up(way, *args[:9])
        try:
            r.clear_depth()
            scene(r, mem, frame)
        finally:
            raster.triangle_words = original
        return [mem.get(at, 0) for at in range(W * H)], list(model.depth[:W * H])

    sums = {way.name: [0, 0, 0] for way in some}
    for name, scene, frame in scenes:
        pixels_today, depths_today = draw(ss.Fixed(), scene, frame)
        print(f"\n{name}: pixels of {W * H} that differ from today's", flush=True)
        print(f"  {'':12} {'colour':>8} {'by more than 1 of a part':>26} {'depth':>8}")
        for way in some:
            got_pixels, got_depths = draw(way, scene, frame)
            colour = far = 0
            for g, e in zip(got_pixels, pixels_today):
                if g != e:
                    colour += 1
                    far += max(abs(((g >> s) & m) - ((e >> s) & m)) for s, m in ((11, 31), (5, 63), (0, 31))) > 1
            depth = sum(g != e for g, e in zip(got_depths, depths_today))
            for i, v in enumerate((colour, far, depth)):
                sums[way.name][i] += v
            print(f"  {way.name:12} {colour:8d} {far:26d} {depth:8d}", flush=True)
    print(f"\nAll {len(scenes)} scenes together ({len(scenes) * W * H} pixels):")
    for name, (colour, far, depth) in sums.items():
        print(f"  {name:12} {colour:8d} {far:26d} {depth:8d}")


def rule(count):
    """The design's three quotients against the exact ones (rounded to the
    nearest, halves up, as today), for values whose gradient fits."""
    rng = random.Random(13)
    fixed = ss.Fixed()
    for name, kind in (("Around a 320 x 240 screen", "on screen"), ("Extreme: huge, slivers, tiny, nearly flat", "extreme")):
        most = {"per pixel": 0, "per row": 0, "start": 0}
        apart_by = {"per pixel": 0, "per row": 0, "start": 0}
        values = 0
        for args in ss.random_triangles(rng, count, kind):
            g = geometry(args)
            a, b, c = g["a"], g["b"], g["c"]
            for (_kind, part, _bias), thin in zip(g["parts"], g["thin"]):
                if thin:
                    continue
                values += 1
                across, down, area, _ = fixed.steps(a, b, c, part)
                along = across * (SUB * g["x_first"] + ss.HALF - a[0]) + down * (SUB * g["top"] + ss.HALF - a[1])
                exact = (ss.rdiv(across * SUB, area), ss.rdiv(down * SUB, area), ss.rdiv(along, area))
                for what, new, old in zip(most, Design.quotients(across, down, along, area), exact):
                    most[what] = max(most[what], abs(new - old))
                    apart_by[what] += new != old
        print(f"\n{name}: {values} values that fit. A quotient of the design against the exact one:")
        for what in most:
            print(f"  {what:10} differs in {apart_by[what]:8d} ({100 * apart_by[what] / values:.3f} %), by at most {most[what]}")


if __name__ == "__main__":
    part = sys.argv[1] if len(sys.argv) > 1 else "words"
    number = int(sys.argv[2]) if len(sys.argv) > 2 else None
    if part == "words":
        words(number or 100000)
    elif part == "pixels":
        pixels(number or 3000)
    elif part == "pictures":
        pictures()
    elif part == "rule":
        rule(number or 100000)
    else:
        sys.exit(__doc__)
