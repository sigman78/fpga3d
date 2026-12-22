"""Triangle setup without exact fractions: how good is it, and how fast?

    python sim/models/setup_study.py [triangles per random set, default 4000]
    python sim/models/setup_study.py hunt [triangles, default 100000]
                    only: does 64-bit floating point ever give other words?

A study, not part of the design. When it was written the PC worked out a
triangle's parameter words with exact fractions: right to the last bit, and
slow. If the FPGA is to take vertices ("x, y, z, colour, u, v, w" for each)
and work the words out itself, it has to do that with numbers of a fixed
size. This file sets the same triangles up in several ways and compares each
with the exact words:

  exact    the definitions with whole numbers of any size (class Whole).
           The reference. How long the numbers get is printed: that is
           what "exact" costs.
           (At first the reference was the library's own fraction
           arithmetic, and Whole a way like the others: it gave the
           fractions' words for every one of 110,000 triangles. The library
           then took the `float` way from here and its fractions were
           dropped: docs/hist/2026-12-20-float-setup.md.)
  library  raster.triangle_words as it is now: 64-bit floating point.
  float    64-bit floating point, as a PC would do it without thinking.
  float32  the same with 32-bit floating point (24 bits of mantissa).
  fixed    what an FPGA could do: each vertex's attributes rounded to 16.16
           first (32-bit words, as they would be sent), then whole-number
           arithmetic on those, one division for each word. The sizes of
           the numbers it needs are printed.
  recip R  like fixed, but with one division for the whole triangle: the
           reciprocal of its area to R bits, and multiplications after.
  r R n N  the same, and what is multiplied by the reciprocal is cut to its
           upper N bits first: an N by R bit multiplication, which is what
           floating point with an N-bit mantissa comes to.

What is compared:

  words    how many triangles get exactly the exact words; for the others,
           the largest difference of a word, in its last bit (2**-16).
  value    what matters in the end: how far the value the hardware would
           interpolate is from the true one, at the triangle's vertices
           (the error is largest there). In the last bit of the value's
           16.16 form; the exact words have such an error too, from rounding
           the gradients once, and that is the yardstick.
  picture  the demo's frames, and scenes of random triangles, drawn on the
           model with each way: pixels that differ from the exact way's.
  time     microseconds a triangle, in Python.

The edges' words are whole-number arithmetic already (raster.Edge) and are
the same in all of them.
"""

import math
import random
import struct
import sys
import time
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "sw" / "host"))
sys.path.insert(0, str(ROOT / "sim" / "models"))

import raster  # noqa: E402
import raster_model as rm  # noqa: E402
import cache_study  # noqa: E402

SUB, HALF, M16, M32 = raster.SUB, raster.HALF, raster.M16, raster.M32
Q_NEAR, Q_ONE = raster.Q_NEAR, raster.Q_ONE


library_words = raster.triangle_words        # kept: parts of the study put another in its place for a while


def exact_words(*args, way=None, **more):
    """The reference: the setup in whole numbers of any size."""
    return set_up(way or Whole(), *args, **more)


def rdiv(n, d):
    """floor(n / d + 1/2) for whole numbers, d above 0: to the nearest, halves up."""
    return (2 * n + d) // (2 * d)


def rdiv_even(n, d):
    """n / d to the nearest whole number, halves to the even one (Python's round)."""
    q, r = divmod(2 * n + d, 2 * d)
    return q - 1 if r == 0 and q % 2 else q


def six(start, per_row, per_px):
    return [word for value in (start, per_row, per_px) for word in (value & M16, (value >> 16) & M16)]


def ratio(number):
    """A number as (numerator, denominator), whole numbers."""
    if isinstance(number, int):
        return number, 1
    if isinstance(number, float):
        return number.as_integer_ratio()
    return number.numerator, number.denominator


def common(numbers):
    """Numbers as whole numbers over one denominator: ([n, ...], d)."""
    pairs = [ratio(number) for number in numbers]
    d = math.lcm(*(pair[1] for pair in pairs))
    return [n * (d // den) for n, den in pairs], d


# ---- the ways ----------------------------------------------------------------------
# An attribute at the three vertices is a "part": (three numbers, what goes with them).
class Whole:
    """Whole numbers of any size: a part is ([n, n, n], d), the values n / d."""
    name = "exact"

    def __init__(self):
        self.longest = 0

    def ints(self, values):
        return list(values), 1

    def plain(self, uvs):
        numbers, d = common([part for uv in uvs for part in uv])
        return [(numbers[0::2], d), (numbers[1::2], d)]

    def perspective(self, uvs, ws, wrap):
        ws = [ratio(w) for w in ws]
        nearest = ws[0]
        for w in ws[1:]:
            if w[0] * nearest[1] < nearest[0] * w[1]:
                nearest = w
        qs = [rdiv_even(Q_NEAR * nearest[0] * w[1], nearest[1] * w[0]) for w in ws]
        numbers, d = common([part for uv in uvs for part in uv])
        us, vs = numbers[0::2], numbers[1::2]
        if wrap:
            across, down = (wrap, wrap) if isinstance(wrap, int) else wrap
            us = [u - across * d * ((min(us) + max(us) + across * d) // (2 * across * d)) for u in us]
            vs = [v - down * d * ((min(vs) + max(vs) + down * d) // (2 * down * d)) for v in vs]
        return [([u * q for u, q in zip(us, qs)], d * 65536 * 4096),
                ([v * q for v, q in zip(vs, qs)], d * 65536 * 4096),
                (qs, 65536)]

    def for_mip(self, parts):
        return parts

    @staticmethod
    def steps(a, b, c, part):
        """The part's gradients per sub-pixel to the right and down, and the
        triangle's doubled area, as numerator, numerator, denominator (above 0)."""
        (na, nb, nc), d = part
        area2 = (b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1])
        across = (nb - na) * (c[1] - a[1]) - (nc - na) * (b[1] - a[1])
        down = (nc - na) * (b[0] - a[0]) - (nb - na) * (c[0] - a[0])
        if area2 < 0:
            return -across, -down, -area2, -area2 * d
        return across, down, area2, area2 * d

    def plane(self, a, b, c, part, x, row, step, bias):
        across, down, area, den = self.steps(a, b, c, part)
        per_px = rdiv(across * SUB * 65536, den)
        per_row = rdiv(down * SUB * 65536, den) + step * per_px
        here = part[0][0] * area + across * (SUB * x + HALF - a[0]) + down * (SUB * row + HALF - a[1])
        start = (2 * here * 65536 + (bias * 65536 + 1) * den) // (2 * den)       # bias: 1 is half a unit
        self.longest = max(self.longest, (2 * here * 65536).bit_length(), den.bit_length())
        return six(start, per_row, per_px)

    def mip(self, a, b, c, parts, bias):
        if len(parts) == 2:
            parts = parts + [([Q_ONE] * 3, 65536)]
        (s, sd), (t, td), (q, qd) = parts
        q_sum = sum(q)
        most = 0.0
        for way in (0, 1):
            ns, nt, nq = (self.steps(a, b, c, part)[way] for part in parts)
            area = self.steps(a, b, c, parts[0])[2]
            u_step = (SUB * (ns * q_sum - sum(s) * nq)) / (area * sd * q_sum)
            v_step = (SUB * (nt * q_sum - sum(t) * nq)) / (area * td * q_sum)
            most = max(most, math.hypot(u_step, v_step) * 4096 / (q_sum / (3 * qd)))
        if most == 0:
            return 0x8000
        level = math.log2(most) + bias + 0.5 - raster.LOG_ERROR
        word = round(16 * level - 32 * (31 - math.log2((q_sum * 65536) / (3 * qd))))
        return min(max(word, -32768), 32767) & M16


class Fixed(Whole):
    """Per-vertex values rounded to 16.16, then whole numbers of a known size."""
    name = "fixed"

    def __init__(self):
        super().__init__()
        self.sizes = {"area": 0, "step's dividend": 0, "start's dividend": 0}
        self.unrounded = None

    def note(self, what, number):
        self.sizes[what] = max(self.sizes[what], number.bit_length())

    def ints(self, values):
        return [value << 16 for value in values], 65536

    def rounded(self, parts):
        self.unrounded = parts
        return [([rdiv(n * 65536, d) for n in numbers], 65536) for numbers, d in parts]

    def plain(self, uvs):
        return self.rounded(super().plain(uvs))

    def perspective(self, uvs, ws, wrap):
        return self.rounded(super().perspective(uvs, ws, wrap))

    def for_mip(self, parts):
        """The triangle LOD stays the PC's in this study: from the values as they were."""
        return self.unrounded

    def plane(self, a, b, c, part, x, row, step, bias):
        across, down, area, _ = self.steps(a, b, c, part)
        per_px = rdiv(across * SUB, area)
        per_row = rdiv(down * SUB, area) + step * per_px
        here = part[0][0] * area + across * (SUB * x + HALF - a[0]) + down * (SUB * row + HALF - a[1])
        start = (2 * here + (bias * 65536 + 1) * area) // (2 * area)
        self.note("area", area)
        self.note("step's dividend", max(abs(across), abs(down)) * SUB * 2)
        self.note("start's dividend", abs(2 * here))
        return six(start, per_row, per_px)


class Recip(Fixed):
    """As Fixed, but dividing once: by the area, to `bits` bits. With
    `keep`, what is multiplied by that is cut to its upper `keep` bits."""

    def __init__(self, bits, keep=None):
        super().__init__()
        self.bits, self.keep = bits, keep
        self.name = f"r {bits} n {keep}" if keep else f"recip {bits}"

    def cut(self, number):
        spare = abs(number).bit_length() - self.keep if self.keep else 0
        return (number >> spare) << spare if spare > 0 else number

    def plane(self, a, b, c, part, x, row, step, bias):
        across, down, area, _ = self.steps(a, b, c, part)
        shift = self.bits + area.bit_length()
        inverse = (1 << shift) // area                  # 1 / area, `bits` bits and one more
        half = 1 << (shift - 1)
        per_px = (self.cut(across * SUB) * inverse + half) >> shift
        per_row = ((self.cut(down * SUB) * inverse + half) >> shift) + step * per_px
        along = across * (SUB * x + HALF - a[0]) + down * (SUB * row + HALF - a[1])
        start = part[0][0] + bias * 32768 + ((self.cut(along) * inverse + half) >> shift)
        return six(start, per_row, per_px)


class Float:
    """64-bit floating point: a part is ([f, f, f], None)."""
    name = "float"

    @staticmethod
    def r(x):
        return x

    def ints(self, values):
        return [float(value) for value in values], None

    def plain(self, uvs):
        return [([float(uv[0]) for uv in uvs], None), ([float(uv[1]) for uv in uvs], None)]

    def perspective(self, uvs, ws, wrap):
        r = self.r
        ws = [r(float(w)) for w in ws]
        nearest = min(ws)
        qs = [r(round(r(r(Q_NEAR * nearest) / w)) / 65536) for w in ws]
        us, vs = [r(float(uv[0])) for uv in uvs], [r(float(uv[1])) for uv in uvs]
        if wrap:
            across, down = (wrap, wrap) if isinstance(wrap, int) else wrap
            us = [u - across * math.floor((min(us) + max(us)) / 2 / across + 0.5) for u in us]
            vs = [v - down * math.floor((min(vs) + max(vs)) / 2 / down + 0.5) for v in vs]
        return [([r(r(u * q) / 4096) for u, q in zip(us, qs)], None),
                ([r(r(v * q) / 4096) for v, q in zip(vs, qs)], None),
                (qs, None)]

    def for_mip(self, parts):
        return parts

    def steps(self, a, b, c, part):
        r = self.r
        va, vb, vc = part[0]
        area2 = float((b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1]))
        across = r(r(r(vb - va) * (c[1] - a[1])) - r(r(vc - va) * (b[1] - a[1])))
        down = r(r(r(vc - va) * (b[0] - a[0])) - r(r(vb - va) * (c[0] - a[0])))
        return r(across / area2), r(down / area2)

    def plane(self, a, b, c, part, x, row, step, bias):
        r = self.r
        per_x, per_y = self.steps(a, b, c, part)
        per_px = math.floor(r(r(per_x * (SUB * 65536)) + 0.5))
        per_row = math.floor(r(r(per_y * (SUB * 65536)) + 0.5)) + step * per_px
        here = r(r(part[0][0] + r(per_x * (SUB * x + HALF - a[0]))) + r(per_y * (SUB * row + HALF - a[1])))
        start = math.floor(r(r(r(here + bias * 0.5) * 65536) + 0.5))
        return six(start, per_row, per_px)

    def mip(self, a, b, c, parts, bias):
        if len(parts) == 2:
            parts = parts + [([Q_ONE / 65536] * 3, None)]
        s, t, q = (sum(part[0]) / 3 for part in parts)
        most = 0.0
        for way in (0, 1):
            s_step, t_step, q_step = (self.steps(a, b, c, part)[way] * SUB for part in parts)
            most = max(most, math.hypot(s_step - s / q * q_step, t_step - t / q * q_step) * 4096 / q)
        if most == 0:
            return 0x8000
        level = math.log2(most) + bias + 0.5 - raster.LOG_ERROR
        word = round(16 * level - 32 * (31 - math.log2(q * 65536)))
        return min(max(word, -32768), 32767) & M16


class Float32(Float):
    """The same, each result rounded to 32-bit floating point."""
    name = "float32"

    @staticmethod
    def r(x):
        return struct.unpack("<f", struct.pack("<f", x))[0]


def set_up(way, a, b, c, colors=None, uvs=None, height=1024, ws=None, wrap=None, mip=None):
    """raster.triangle_words, with the arithmetic of `way`. (Without its
    checks of the ranges: the study gives it what the exact one took.)"""
    stepped = None
    if uvs and ws:
        stepped = way.perspective(uvs, ws, wrap)
    elif uvs:
        stepped = way.plain(uvs)
    verts = (a, b, c)
    order = sorted(range(3), key=lambda i: (verts[i][1], verts[i][0]))
    a, b, c = (verts[i] for i in order)
    area2 = (b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1])
    if area2 == 0:
        return None
    top, bottom = max(raster.first_row(a[1]), 0), min(raster.first_row(c[1]), height)
    if top >= bottom:
        return None
    middle = min(max(raster.first_row(b[1]), top), bottom)
    to_the_left = area2 < 0
    major = raster.Edge(a, c)
    words = [raster.FLAG_DIR if to_the_left else 0, top, middle - top, bottom - middle]
    words += major.words(top)
    words += raster.Edge(a, b).words(top) if middle > top else [0] * 5
    words += raster.Edge(b, c).words(middle) if bottom > middle else [0] * 5
    x_first = major.at_row(top)[0] - (1 if to_the_left else 0)
    step = major.dx // major.dy

    def in_order(part):
        return [part[0][i] for i in order], part[1]

    words += way.plane(a, b, c, in_order(way.ints([v[2] for v in verts])), x_first, top, step, 1)
    for n in range(3 if colors else 0):
        words += way.plane(a, b, c, in_order(way.ints([colour[n] for colour in colors])), x_first, top, step, 1)
    for part in stepped or []:
        words += way.plane(a, b, c, in_order(part), x_first, top, step, 0)
    if stepped and mip is not None:
        words.append(way.mip(a, b, c, [in_order(part) for part in way.for_mip(stepped)], mip))
    return words


# ---- the yardstick: how far a triangle's words are from the true values -------------------
def signed(lo, hi):
    value = lo | hi << 16
    return value - (1 << 32) if value >> 31 else value


def truth(a, b, c, colors=None, uvs=None, height=1024, ws=None, wrap=None, mip=None):
    """For the exact way: the vertices in order, where the interpolation
    starts, and each interpolated attribute's true number at the vertices
    (with its bias)."""
    if uvs and ws:
        uvs = list(zip(*[[Fraction(n, d) for n in numbers] for numbers, d in Whole().perspective(uvs, ws, wrap)]))
    verts = sorted([(tuple(v), tuple(colors[i]) if colors else (), tuple(uvs[i]) if uvs else ())
                      for i, v in enumerate((a, b, c))], key=lambda v: (v[0][1], v[0][0]))
    (a, _, _), (b, _, _), (c, _, _) = verts
    top = max(raster.first_row(a[1]), 0)
    major = raster.Edge(a, c)
    x_first = major.at_row(top)[0] - (1 if (b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1]) < 0 else 0)
    values = [("depth", [Fraction(vert[0][2]) for vert in verts], Fraction(1, 2))]
    values += [("colour", [Fraction(vert[1][n]) for vert in verts], Fraction(1, 2)) for n in range(len(verts[0][1]))]
    values += [("texture", [Fraction(vert[2][n]) for vert in verts], Fraction(0)) for n in range(len(verts[0][2]))]
    return (a, b, c), top, x_first, major.dx // major.dy, values


def value_errors(words, known):
    """For each interpolated attribute: (kind, the largest distance at a
    vertex between what the words interpolate to and the true value, in
    2**-16), or None for the distance if a gradient does not fit its 32 bits
    (a triangle thinner than a pixel: the hardware's numbers wrap around,
    the exact ones too)."""
    (a, b, c), top, x_first, step, values = known
    out = []
    for n, (kind, per_vertex, bias) in enumerate(values):
        w = words[19 + 6 * n: 25 + 6 * n]
        start, per_row, per_px = signed(w[0], w[1]), signed(w[2], w[3]), signed(w[4], w[5])
        va, vb, vc = per_vertex
        area2 = (b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1])
        per_x = ((vb - va) * (c[1] - a[1]) - (vc - va) * (b[1] - a[1])) / area2         # per sub-pixel, exactly
        per_y = ((vc - va) * (b[0] - a[0]) - (vb - va) * (c[0] - a[0])) / area2
        if max(abs(per_x), abs(per_y)) * SUB * 65536 >= 1 << 30:
            out.append((kind, None))
            continue
        worst = Fraction(0)
        for vert, true in zip((a, b, c), per_vertex):
            x, row = Fraction(vert[0] - HALF, SUB), Fraction(vert[1] - HALF, SUB)
            down = (per_row - step * per_px + (1 << 31)) % (1 << 32) - (1 << 31)      # per row, straight down
            stepped = start + (row - top) * down + (x - x_first) * per_px
            error = stepped - (true + bias) * 65536
            error -= (1 << 32) * math.floor(error / (1 << 32) + Fraction(1, 2))
            worst = max(worst, abs(error))
        out.append((kind, float(worst)))
    return out


# ---- triangles ------------------------------------------------------------------------
def demo_triangles(frames):
    """The arguments of every raster.triangle_words call of the demo's frames."""
    calls = []
    original = raster.triangle_words

    def note(*args):
        calls.append(args)
        return original(*args)

    class Nowhere:
        def write(self, addr, value):
            pass

        def read(self, addr):
            return 0

    raster.triangle_words = note
    try:
        r = raster.Raster(Nowhere(), 0, cache_study.W, cache_study.H, fmt="pc_setup")
        r.trilinear(True)
        for frame in range(frames):
            cache_study.demo(r, {}, 7 * frame)
    finally:
        raster.triangle_words = original
    return calls


def random_triangles(rng, count, kind):
    """`count` triangles with everything (depth, colours, texture in
    perspective, mip levels) that the exact way accepts and draws."""
    calls = []
    while len(calls) < count:
        if kind == "on screen":
            pts = [(rng.randint(-40 * SUB, 360 * SUB), rng.randint(-40 * SUB, 280 * SUB)) for _ in range(3)]
            reach, far, height = 200, 30.0, 240
        else:
            shape = rng.choice(["huge", "sliver", "tiny", "shallow"])
            if shape == "huge":
                pts = [(rng.randint(-32767, 32767), rng.randint(-32767, 32767)) for _ in range(3)]
            elif shape == "sliver":
                p, q = [(rng.randint(0, 320 * SUB), rng.randint(0, 240 * SUB)) for _ in range(2)]
                t = rng.random()
                pts = [p, q, (round(p[0] + t * (q[0] - p[0])) + rng.randint(-3, 3), round(p[1] + t * (q[1] - p[1])) + rng.randint(-3, 3))]
            elif shape == "tiny":
                p = (rng.randint(0, 320 * SUB), rng.randint(0, 240 * SUB))
                pts = [p] + [(p[0] + rng.randint(-32, 32), p[1] + rng.randint(-32, 32)) for _ in range(2)]
            else:
                y = rng.randint(0, 240 * SUB)
                pts = [(rng.randint(-32767, 32767), y + rng.randint(-20, 20)) for _ in range(3)]
            reach, far, height = 2048, 4096.0, 1024
        verts = [(x, y, rng.randint(0, 65535)) for x, y in pts]
        colors = [tuple(rng.randint(0, 255) for _ in range(3)) for _ in range(3)]
        uvs = [tuple(Fraction(rng.randint(-reach * 256, reach * 256), 256) for _ in range(2)) for _ in range(3)]
        ws = [2.0 ** rng.uniform(0, math.log2(far)) for _ in range(3)]
        args = (*verts, colors, uvs, height, ws, None if kind != "on screen" else 64, 0)
        try:
            if library_words(*args) is not None:        # the library says which are in range
                calls.append(args)
        except ValueError:
            pass
    return calls


# ---- the comparisons --------------------------------------------------------------------
def ways():
    return [Float(), Float32(), Fixed(), Recip(24), Recip(32), Recip(40), Recip(32, 32), Recip(24, 24)]


def compare(name, calls):
    whole = Whole()
    exact = [exact_words(*args, way=whole) for args in calls]
    known = [truth(*args) for args in calls]
    kinds = ("depth", "colour", "texture")

    def worst(all_words):
        most, thin = dict.fromkeys(kinds, 0.0), 0
        for words, k in zip(all_words, known):
            for kind, error in value_errors(words, k):
                if error is None:
                    thin += 1
                else:
                    most[kind] = max(most[kind], error)
        return most, thin

    base, thin = worst(exact)
    print(f"\n{name}: {len(calls)} triangles ({thin} of their values have a step that does not fit 32 bits and are left out of 'value')")
    print(f"  {'':10} same words   largest difference of a word (2**-16)     value: largest error at a vertex (2**-16)   triangle LOD")
    print(f"  {'':10}              {'depth':>10} {'colour':>10} {'texture':>12}     {'depth':>10} {'colour':>10} {'texture':>12}     differs")
    print(f"  {'exact':10} {'':12} {'':10} {'':10} {'':12}     {base['depth']:10.1f} {base['colour']:10.1f} {base['texture']:12.1f}")
    print(f"  {'':10} longest number: {whole.longest} bits")
    for way in ["library"] + ways():
        got = [library_words(*args) if way == "library" else set_up(way, *args) for args in calls]
        same = sum(g == e for g, e in zip(got, exact))
        head = sum(g[:19] != e[:19] for g, e in zip(got, exact))
        apart, level = dict.fromkeys(kinds, 0), 0
        for g, e, k in zip(got, exact, known):
            for n, (kind, _, _) in enumerate(k[4]):
                for i in range(19 + 6 * n, 25 + 6 * n, 2):
                    d = (signed(g[i], g[i + 1]) - signed(e[i], e[i + 1]) + (1 << 31)) % (1 << 32) - (1 << 31)
                    apart[kind] = max(apart[kind], abs(d))
            level += len(g) > 19 + 6 * len(k[4]) and g[-1] != e[-1]
        most, _ = worst(got)
        print(f"  {getattr(way, 'name', way):10} {100 * same / len(calls):6.1f}%      {apart['depth']:10d} {apart['colour']:10d} {apart['texture']:12d}     "
              f"{most['depth']:10.1f} {most['colour']:10.1f} {most['texture']:12.1f}     {level:5d}"
              + ("   EDGES DIFFER" if head else ""))
        if isinstance(way, Fixed) and not isinstance(way, Recip):
            print(f"  {'':10} sizes in bits: " + ", ".join(f"{what} {bits}" for what, bits in way.sizes.items()))


def timing(calls):
    print(f"\nTime for the demo's {len(calls)} triangles, microseconds each (best of 3):")
    runs = [("exact", lambda args: exact_words(*args)), ("library", lambda args: library_words(*args))]
    runs += [(way.name, lambda args, way=way: set_up(way, *args)) for way in ways() if not isinstance(way, (Recip, Float32))]
    for name, run in runs:
        best = float("inf")
        for _ in range(3):
            start = time.perf_counter()
            for args in calls:
                run(args)
            best = min(best, time.perf_counter() - start)
        print(f"  {name:10} {1e6 * best / len(calls):7.1f}")


def scattered(seed, count=60):
    """A scene of `count` random triangles around the screen, each with
    depth, colours and a 64 x 64 texture in perspective with its mip
    levels."""
    calls = random_triangles(random.Random(seed), count, "on screen")

    def draw(r, mem, frame):
        at = 2 * cache_study.W * cache_study.H
        cache_study.put(mem, at, raster.texture_crate(64))
        r.texture(at, 64, levels=True)
        for a, b, c, colors, uvs, _height, ws, _wrap, _mip in calls:
            r.triangle(*[(x / SUB, y / SUB, z) for x, y, z in (a, b, c)], colors=colors, uvs=uvs, ws=ws)
    return draw


def pictures(name, scene, frames):
    """Frames of a scene on the model, set up each way: pixels and depths
    that differ from the exact way's."""
    original = raster.triangle_words

    def draw(way, frame):
        mem = {}
        model = rm.RasterModel(mem)
        r = raster.Raster(cache_study.Link(model), 0, cache_study.W, cache_study.H, fmt="pc_setup")
        r.dither(True)
        r.filter(True)
        r.trilinear(True)
        raster.triangle_words = exact_words if way is None else original if way == "library" else (lambda *args: set_up(way, *args))
        try:
            r.clear_depth()
            scene(r, mem, frame)
        finally:
            raster.triangle_words = original
        size = cache_study.W * cache_study.H
        return [mem.get(at, 0) for at in range(size)], list(model.depth[:size])

    print(f"\n{name}, {len(frames)} frames of {cache_study.W} x {cache_study.H}: pixels that differ from the exact way's")
    print(f"  {'':10} {'colour':>8} {'by more than 1 of a part':>26} {'depth':>8}")
    exact = [draw(None, frame) for frame in frames]
    for way in ["library"] + ways():
        colour = far = depth = 0
        for frame, (pixels, depths) in zip(frames, exact):
            got_pixels, got_depths = draw(way, frame)
            for g, e in zip(got_pixels, pixels):
                if g != e:
                    colour += 1
                    parts = [abs(((g >> s) & m) - ((e >> s) & m)) for s, m in ((11, 31), (5, 63), (0, 31))]
                    far += max(parts) > 1
            depth += sum(g != e for g, e in zip(got_depths, depths))
        print(f"  {getattr(way, 'name', way):10} {colour:8d} {far:26d} {depth:8d}")


def hunt(count):
    """The library's setup (64-bit floating point) against the exact way,
    words only, on many triangles."""
    rng = random.Random(2)
    for kind in ("on screen", "extreme"):
        calls = random_triangles(rng, count, kind)
        differ, most, words = 0, 0, 0
        for args in calls:
            exact, got = exact_words(*args), library_words(*args)
            words += len(exact)
            if got != exact:
                differ += 1
                most = max([most] + [abs((signed(got[i], got[i + 1]) - signed(exact[i], exact[i + 1]) + (1 << 31)) % (1 << 32) - (1 << 31))
                                     for i in range(19, len(exact) - 1, 2)] + [abs(got[-1] - exact[-1])])
        print(f"the library, {kind}: {differ} of {len(calls)} triangles ({words} words) with a word that differs; the largest difference {most}")


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "hunt":
        hunt(int(sys.argv[2]) if len(sys.argv) > 2 else 100000)
        sys.exit()
    count = int(sys.argv[1]) if len(sys.argv) > 1 else 4000
    rng = random.Random(1)
    demo = demo_triangles(40)
    compare("The demo, 40 frames", demo)
    compare("Random triangles around a 320 x 240 screen", random_triangles(rng, count, "on screen"))
    compare("Extreme triangles: huge, slivers, tiny, nearly flat; w up to 4096 times apart", random_triangles(rng, count, "extreme"))
    timing(demo)
    pictures("The demo's picture", cache_study.demo, [0, 9, 30])
    pictures("60 random triangles, textured in perspective", scattered(3), [0])
    pictures("60 more", scattered(4), [0])
