"""Triangles with the FPGA's rasteriser (rtl/rast/rasteriser.sv) from the PC.

    from hostlink import HostLink
    from gfx import Gfx, rgb
    from raster import Raster

    with HostLink() as link:
        g, r = Gfx(link), Raster(link)
        g.clear(0)
        r.clear_depth()
        r.triangle((160, 20, 100), (300, 200, 100), (20, 220, 100), rgb(255, 160, 0))
        g.show()

A vertex is (x, y, z): x and y in pixels, fractions welcome, with pixel (0, 0)
covering 0..1 in both directions, so its centre is at (0.5, 0.5); z is the
depth, 0 (near) to 65535 (far).

The FPGA draws trapezoids: rows of pixels between a left and a right edge.
This file cuts a triangle into at most two and works out the numbers each
needs. What the FPGA does with them is defined by sim/models/raster_model.py.

Which pixels a triangle covers
------------------------------
Those whose centre is inside it. A centre exactly on an edge belongs to the
triangle if that is a left edge, or a horizontal top edge, and not otherwise
(the "top-left rule"). So two triangles that share an edge share no pixel and
leave none out between them, whatever the order they are drawn in.

To make that exact, vertex positions are first rounded to sixteenths of a
pixel, and from there on every number is a whole number: no rounding error
decides a pixel.

    row y is drawn        if  top <= y + 0.5 < bottom
    pixel x of that row   if  left(y + 0.5) <= x + 0.5 < right(y + 0.5)

So in each row the first pixel is x = ceil(left - 0.5) and the first pixel
*not* drawn is ceil(right - 0.5): the same formula for both edges. Edge.words
gives that x for the first row, and how it changes from a row to the next,
as a whole step plus a fraction n/d kept exactly.

From the shell (after `source scripts/env.sh`), on the board:

    python sw/host/raster.py demo          # solids turning, 60 frames a second
    python sw/host/raster.py check         # random triangles, compared with the model
"""

import math
import sys
from fractions import Fraction
from pathlib import Path

RAST = 0x0500
RAST_CTRL = RAST + 0x00
RAST_DST_BASE = RAST + 0x04
RAST_DST_SIZE = RAST + 0x08
RAST_MODE = RAST + 0x0C
RAST_PARAM = RAST + 0x10

CTRL_CLEAR_DEPTH = 1
MODE_DEPTH_TEST = 1
MODE_DEPTH_WRITE = 2
PARAMS = 19          # words per trapezoid, see sim/models/raster_model.py

SUB = 16             # vertex positions are in 1/SUB of a pixel
HALF = SUB // 2      # a pixel's centre, in the same units
MAX_COORD = 32767    # in sub-pixels: 2047 pixels either way
M16 = 0xFFFF
M32 = 0xFFFFFFFF

# See gfx.py: after about this many clocks' worth of drawing with no reply,
# wait for the FPGA to catch up, so that its input buffer cannot overflow.
SYNC_CLOCKS = 300_000


def first_row(y):
    """The first row whose centre is at or below `y` (in sub-pixels)."""
    return -((HALF - y) // SUB)


class Edge:
    """A triangle's edge from `a` down to `b`, each (x, y) in sub-pixels."""

    def __init__(self, a, b):
        self.xa, self.ya = a[0], a[1]
        self.dx, self.dy = b[0] - a[0], b[1] - a[1]
        assert self.dy > 0

    def at_row(self, row):
        """The edge's x for a row, ceil(x_edge - 0.5) in pixels, as a whole
        number and a remainder in units of 1 / (SUB * dy) of a pixel.

        x_edge - 0.5 = (xa - HALF + dx * (yc - ya) / dy) / SUB, with yc the
        row's centre; ceil(p / q) is floor((p + q - 1) / q)."""
        q = SUB * self.dy
        p = (self.xa - HALF) * self.dy + self.dx * (SUB * row + HALF - self.ya)
        return divmod(p + q - 1, q)

    def words(self, row):
        """The five parameter words for this edge starting at `row`: x, step,
        remainder, and the fraction n / d added per row.

        Per row the edge moves by dx / dy pixels: `step` whole ones and
        (dx mod dy) / dy more. The remainder counts in 1 / (SUB * dy); that
        and the fraction are divided by what they have in common, so that
        they fit 16 bits for any edge. Rounding the remainder down in doing
        so changes nothing: only its whole multiples of the new unit can
        ever carry into x."""
        x, e = self.at_row(row)
        common = SUB * math.gcd(self.dx, self.dy)
        d = SUB * self.dy // common
        n = SUB * (self.dx % self.dy) // common
        return [x & M16, (self.dx // self.dy) & M16, e // common, n, d]


def to_fixed(value):
    """A depth or depth step as 16.16 fixed point, rounded to nearest."""
    return math.floor(value * 65536 + Fraction(1, 2))


def trapezoids(a, b, c, color, height=1024):
    """The trapezoids for a triangle, as lists of PARAMS words. Vertices are
    (x, y, z) with x and y in sub-pixels. Rows outside 0..height-1 are left
    out here; the FPGA leaves out what is beyond the left and right."""
    a, b, c = sorted((a, b, c), key=lambda v: (v[1], v[0]))   # top to bottom
    for v in (a, b, c):
        if not (abs(v[0]) <= MAX_COORD and abs(v[1]) <= MAX_COORD and 0 <= v[2] <= 65535):
            raise ValueError(f"vertex {v} is out of range")
    area2 = (b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1])
    if area2 == 0:
        return []                                             # no area: no pixels

    # The depth is a plane through the three vertices: z0 + zx * x + zy * y.
    zx = Fraction((b[2] - a[2]) * (c[1] - a[1]) - (c[2] - a[2]) * (b[1] - a[1]), area2)   # per sub-pixel
    zy = Fraction((c[2] - a[2]) * (b[0] - a[0]) - (b[2] - a[2]) * (c[0] - a[0]), area2)
    zx_word = to_fixed(zx * SUB)
    zy_word = to_fixed(zy * SUB)

    long_edge = (a, c)
    out = []
    for upper, lower in ((a, b), (b, c)):
        top, bottom = max(first_row(upper[1]), 0), min(first_row(lower[1]), height)
        if top >= bottom:
            continue
        # area2 > 0: b is to the right of the long edge.
        left, right = (long_edge, (upper, lower)) if area2 > 0 else ((upper, lower), long_edge)
        left, right = Edge(*left), Edge(*right)
        left_words, right_words = left.words(top), right.words(top)

        # Depth at the centre of the first row's first pixel. Half a unit is
        # added so that cutting the fraction off rounds to nearest, and so
        # that the small errors of the rounded steps can never take a depth
        # of 0 below 0, where it would wrap around to "far".
        x_first = left.at_row(top)[0]
        z = to_fixed(a[2] + zx * (SUB * x_first + HALF - a[0]) + zy * (SUB * top + HALF - a[1]) + Fraction(1, 2))
        # Per row: down one row, and along with the left edge's whole step.
        zrow = zy_word + (left.dx // left.dy) * zx_word

        words = [color & M16, top, bottom - top] + left_words + right_words
        for value in (z, zrow, zx_word):
            words += [value & M16, (value >> 16) & M16]
        assert len(words) == PARAMS
        out.append(words)
    return out


def span_estimate(words, width):
    """Roughly how many clocks a trapezoid takes: its rows times its widest
    row, counting what lies left of the surface too (the FPGA steps through
    that), plus a few clocks per row."""
    def signed(value):
        return value - 0x10000 if value & 0x8000 else value
    rows = words[2]
    x_left = signed(words[3]) + min(0, signed(words[4])) * rows
    x_right = signed(words[8]) + max(0, signed(words[9]) + 1) * rows
    return rows * (max(0, min(x_right, width) - x_left) + 6) + 20


class Raster:
    def __init__(self, link, base=0, width=320, height=240):
        """Draws triangles into the surface of `width` x `height` pixels at
        memory word address `base`. `link` is anything with write(addr,
        value) and read(addr); write_block(addr, values) is used if there."""
        self.link = link
        self._sent = {}
        self._work = 0
        self.triangles = 0   # sent so far
        self.trapezoids = 0
        self.width, self.height = width, height
        self.target(base, width, height)
        self.depth()

    def _set(self, addr, value):
        if self._sent.get(addr) != value:
            self.link.write(addr, value)
            self._sent[addr] = value

    def target(self, base, width=None, height=None):
        """The surface drawn into from now on."""
        self.base = base
        self.width = self.width if width is None else width
        self.height = self.height if height is None else height
        self._set(RAST_DST_BASE, base)
        self._set(RAST_DST_SIZE, self.height << 16 | self.width)

    def depth(self, test=True, write=True):
        """Whether pixels are compared with the depth buffer (drawn only if
        nearer), and whether drawn pixels put their depth into it."""
        self._set(RAST_MODE, (MODE_DEPTH_TEST if test else 0) | (MODE_DEPTH_WRITE if write else 0))

    def clear_depth(self):
        """Set the whole depth buffer to "far"."""
        self.link.write(RAST_CTRL, CTRL_CLEAR_DEPTH)
        self._worked(1100)

    def triangle(self, a, b, c, color):
        """A triangle in one colour. Vertices are (x, y, z), see the top of
        this file."""
        corners = [(round(x * SUB), round(y * SUB), round(z)) for x, y, z in (a, b, c)]
        self.triangles += 1
        for words in trapezoids(*corners, color, self.height):
            self.trapezoid(words)

    def trapezoid(self, words):
        """Send one trapezoid's parameter words as they are."""
        if hasattr(self.link, "write_block"):
            self.link.write_block(RAST_PARAM, words)
        else:
            for word in words:
                self.link.write(RAST_PARAM, word)
        self.trapezoids += 1
        self._worked(span_estimate(words, self.width))

    def _worked(self, clocks):
        self._work += clocks
        if self._work > SYNC_CLOCKS:
            self.sync()

    def sync(self):
        """Wait until everything sent so far has been drawn."""
        self.link.write(RAST_CTRL, 0)   # a write waits for the drawing before it
        self.link.read(RAST_CTRL)       # and the reply shows that it has been done
        self._work = 0


# ---- the demo and the on-board check -----------------------------------------
def solid(vertices, faces):
    """A convex solid around the origin: its corners, and its triangles with
    the corners of each in the order that makes the normal point outwards."""
    def normal(a, b, c):
        u = [b[i] - a[i] for i in range(3)]
        v = [c[i] - a[i] for i in range(3)]
        return (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])

    out = []
    for i, j, k in faces:
        a, b, c = vertices[i], vertices[j], vertices[k]
        outwards = sum(n * (a[m] + b[m] + c[m]) for m, n in enumerate(normal(a, b, c))) > 0
        out.append((i, j, k) if outwards else (i, k, j))
    return vertices, out


def neighbours(vertices):
    """The faces of a solid whose faces are all triangles of the same edge
    length: every three corners that are that far from each other."""
    def dist2(a, b):
        return sum((a[i] - b[i]) ** 2 for i in range(3))
    edge = min(dist2(a, b) for a in vertices for b in vertices if a != b)
    near = lambda a, b: abs(dist2(vertices[a], vertices[b]) - edge) < 1e-9  # noqa: E731
    n = len(vertices)
    return [(i, j, k) for i in range(n) for j in range(i + 1, n) for k in range(j + 1, n)
            if near(i, j) and near(j, k) and near(i, k)]


def cube():
    v = [(-1, -1, -1), (1, -1, -1), (1, 1, -1), (-1, 1, -1), (-1, -1, 1), (1, -1, 1), (1, 1, 1), (-1, 1, 1)]
    quads = [(0, 1, 2, 3), (4, 5, 6, 7), (0, 1, 5, 4), (2, 3, 7, 6), (1, 2, 6, 5), (0, 3, 7, 4)]
    return solid(v, [t for a, b, c, d in quads for t in ((a, b, c), (a, c, d))])


def octahedron():
    v = [(1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1)]
    return solid(v, neighbours(v))


def icosahedron():
    g = (1 + 5 ** 0.5) / 2
    v = [p for a in (-1, 1) for b in (-g, g) for p in ((0, a, b), (a, b, 0), (b, 0, a))]
    return solid(v, neighbours(v))


def rotate(p, ax, ay, az):
    x, y, z = p
    y, z = y * math.cos(ax) - z * math.sin(ax), y * math.sin(ax) + z * math.cos(ax)
    x, z = x * math.cos(ay) + z * math.sin(ay), -x * math.sin(ay) + z * math.cos(ay)
    x, y = x * math.cos(az) - y * math.sin(az), x * math.sin(az) + y * math.cos(az)
    return x, y, z


NEAR, FAR_PLANE, FOCAL = 1.0, 30.0, 260.0   # the camera: at the origin, looking along +z


def project(p, width=320, height=240):
    """A point in space to (x, y, depth) on the screen. The depth is taken
    from 1/z: that, not z, is what changes evenly across a flat triangle on
    the screen, so stepping it by a constant per pixel is exact."""
    x, y, z = p
    depth = 65535 * (1 / NEAR - 1 / z) / (1 / NEAR - 1 / FAR_PLANE)
    return width / 2 + FOCAL * x / z, height / 2 - FOCAL * y / z, depth


def draw_solid(r, shape, colour, size, centre, angles, light=(-0.4, 0.7, -0.6)):
    """Draw a solid with flat shading: every triangle in one colour, by how
    much its face is turned towards the light. Returns the triangles drawn."""
    from gfx import rgb

    vertices, faces = shape
    points = [tuple(size * c + centre[i] for i, c in enumerate(rotate(v, *angles))) for v in vertices]
    norm = math.sqrt(sum(c * c for c in light))
    drawn = 0
    for i, j, k in faces:
        a, b, c = points[i], points[j], points[k]
        u = [b[m] - a[m] for m in range(3)]
        v = [c[m] - a[m] for m in range(3)]
        n = (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])
        if sum(n[m] * a[m] for m in range(3)) >= 0:
            continue                      # faces away from the camera: never seen on a closed solid
        length = math.sqrt(sum(m * m for m in n)) or 1.0
        lit = max(0.0, sum(n[m] * light[m] for m in range(3)) / (length * norm))
        shade = 0.25 + 0.75 * lit
        r.triangle(project(a, r.width, r.height), project(b, r.width, r.height), project(c, r.width, r.height),
                   rgb(*(min(255, int(part * shade)) for part in colour)))
        drawn += 1
    return drawn


def demo(link, frames, solids=2):
    """Solids turning through each other, 60 frames a second. The PC turns
    the corners and sends triangles; which pixel of which triangle is in
    front is decided in the FPGA, pixel by pixel, by the depth buffer.
    Two pages are drawn in turn and shown when complete."""
    import time

    from gfx import FRAMES, Gfx, rgb

    W, H = 320, 240
    pages = [0, W * H]
    g, r = Gfx(link, pages[0], W, H), Raster(link, pages[0], W, H)
    sky = rgb(16, 24, 56)
    shapes = [
        # shape, colour, size, where, turns per frame about x, y, z
        (cube(), (230, 120, 40), 1.25, (0.0, 0.0, 6.5), (0.011, 0.017, 0.005)),
        (octahedron(), (60, 170, 230), 2.2, (0.0, 0.0, 6.5), (-0.013, 0.008, 0.019)),
        (icosahedron(), (120, 220, 90), 0.55, None, (0.03, 0.02, 0.01)),
    ][:solids]

    first_frame = link.read(FRAMES)
    started = time.perf_counter()
    back, drawn, triangles = 0, 0, 0
    try:
        while frames is None or drawn < frames:
            g.target(pages[back])
            r.target(pages[back])
            g.clear(sky)
            r.clear_depth()
            for shape, colour, size, centre, turn in shapes:
                if centre is None:    # the small one goes round and through the others
                    centre = (2.6 * math.cos(drawn * 0.02), 0.8 * math.sin(drawn * 0.031),
                              6.5 + 2.6 * math.sin(drawn * 0.02))
                triangles += draw_solid(r, shape, colour, size, centre, tuple(drawn * t for t in turn))
            g.show(pages[back])
            g.next_frame()
            r._work = 0
            back ^= 1
            drawn += 1
    except KeyboardInterrupt:
        pass
    seconds = time.perf_counter() - started
    shown = (link.read(FRAMES) - first_frame) & 0xFFFFFFFF
    print(f"{drawn} frames drawn in {seconds:.1f} s ({drawn / seconds:.1f} a second), {triangles / max(drawn, 1):.1f} "
          f"triangles a frame; the display showed {shown} frames meanwhile")
    return 0


def check(link, rounds, seed=1):
    """Random triangles, and rectangles between them, on the board and on the
    reference models, in a part of the memory that is not on screen; then the
    board's memory is read back and compared with the models'."""
    import random

    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "sim" / "models"))
    import blit_model
    import gfx
    import raster_model

    class Both:
        """Register writes go to the board and to the models."""
        def __init__(self, *units):
            self.units = units

        def _model(self, addr, value):
            for first, model in self.units:
                if first <= addr < first + 0x100:
                    model.write(addr - first, value)

        def write(self, addr, value):
            link.write(addr, value)
            self._model(addr, value)

        def write_block(self, addr, values):
            link.write_block(addr, values)
            for value in values:
                self._model(addr, value)

        def read(self, addr):
            return link.read(addr)

    rng = random.Random(seed)
    failures = 0
    for n in range(rounds):
        width, height = rng.randint(8, 250), rng.randint(8, 150)
        base = rng.randrange(0x100000, 0xF00000)
        mem = dict(enumerate([rng.getrandbits(16) for _ in range(width * height)], base))
        link.mem_write(base, [mem[base + i] for i in range(width * height)])

        both = Both((gfx.BLT, blit_model.BlitModel(mem)), (RAST, raster_model.RasterModel(mem)))
        g, r = gfx.Gfx(both, base, width, height), Raster(both, base, width, height)
        r.clear_depth()
        for _ in range(120):
            kind = rng.random()
            if kind < 0.08:
                r.depth(test=rng.random() < 0.7, write=rng.random() < 0.7)
            elif kind < 0.16:   # a rectangle between the triangles: the two units take turns
                g.fill(rng.randint(-9, width), rng.randint(-9, height), rng.randint(1, width), rng.randint(1, height),
                       rng.getrandbits(16))
            elif kind < 0.19:
                r.clear_depth()
            else:
                spread = rng.choice([1.0, 1.0, 3.0])   # some reach far outside the surface
                tri = [(rng.uniform(-spread * width / 2, (1 + spread / 2) * width),
                        rng.uniform(-spread * height / 2, (1 + spread / 2) * height),
                        rng.choice([0, 65535, rng.randrange(65536)])) for _ in range(3)]
                r.triangle(*tri, color=rng.getrandbits(16))
        got = link.mem_read(base, width * height)   # waits for the drawing by itself
        wrong = [i for i in range(width * height) if got[i] != mem[base + i]]
        failures += bool(wrong)
        detail = ""
        if wrong:
            i = wrong[0]
            detail = (f": {len(wrong)} pixels differ, first at {i % width}, {i // width}: "
                      f"board 0x{got[i]:04x}, model 0x{mem[base + i]:04x}")
        print(f"round {n + 1}: {width}x{height} at 0x{base:06x}, {r.triangles} triangles  "
              f"{'FAIL' + detail if wrong else 'ok'}")
    print("FAILED" if failures else "all ok")
    return 1 if failures else 0


def main():
    import argparse

    from hostlink import HostLink

    parser = argparse.ArgumentParser(description="Draw triangles with the FPGA's rasteriser.")
    parser.add_argument("--port", default="/dev/ttyUSB0")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("demo", help="solids turning through each other; Ctrl-C stops it")
    p.add_argument("--frames", type=int, default=None, help="stop after this many (default: run on)")
    p.add_argument("--solids", type=int, default=2, choices=[1, 2, 3],
                   help="3 is more than the serial line carries in a frame: 30 frames a second")
    p = sub.add_parser("check", help="random triangles off screen, compared with the reference model")
    p.add_argument("--rounds", type=int, default=5)
    p.add_argument("--seed", type=int, default=1)
    args = parser.parse_args()

    with HostLink(args.port) as link:
        if args.command == "demo":
            return demo(link, args.frames, args.solids)
        return check(link, args.rounds, args.seed)


if __name__ == "__main__":
    sys.exit(main())
