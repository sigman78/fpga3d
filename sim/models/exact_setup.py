"""Triangle setup by its definitions, in exact arithmetic: what the reference model's setup is compared with.

raster_model.py works out a triangle's edges, gradients and triangle LOD as the FPGA does: with numbers of a fixed size, a reciprocal
in place of the divisions, a logarithm from a table. The model and the hardware can agree and both be wrong. So the tests
hold the model to this file, which takes nothing from it: whole numbers of any size and fractions, straight from what an
edge, a plane and a mip level are.

Vertices are (x, y) in sixteenths of a pixel; a pixel's centre is at 8 of them, both ways.

    Triangle(a, b, c, height)   which rows it has, and which pixels in each
    plane(...)                  an attribute's start and its two gradients, to the nearest 1/65536
    lod_at_the_middle(...)      the triangle LOD, in floating point
    random_triangles(...)       triangles with everything, for trying it on

How precise the hardware has to be
----------------------------------
  - The edges are exact, always: which pixels a triangle has does not depend on how anything was rounded.
  - Each of an attribute's three quotients by the triangle's area (the gradient per pixel; the gradient straight down; the way from the
    top vertex's value to the first pixel's) is within 1 in the last bit, 2**-16, of the exact quotient. So the start and
    the gradient per pixel are within 1 of the exact ones; the gradient per row, which is the gradient straight down plus
    the long edge's whole step times the gradient per pixel, is as far off as those two make it.
  - Where a gradient does not fit its 32 bits (a triangle thinner than a pixel, whose gradients are a difference divided by next to nothing) it wraps
    around, and nothing is promised. Such a triangle has a few pixels or none.
  - The triangle LOD is within two sixteenths of a level.
"""

import math
from fractions import Fraction

SUB, HALF = 16, 8
MAX_COORD = 32767


def area2(a, b, c):
    """Twice the triangle's area, above 0 if a, b, c go clockwise on the screen (y goes down)."""
    return (b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1])


def nearest(value):
    """A Fraction to the nearest whole number, halves up."""
    return math.floor(value + Fraction(1, 2))


def ceiling(n, d):
    """n / d, d above 0, rounded up."""
    return -(-n // d)


def first_centre(at):
    """The first pixel (or row) whose centre is at or after this place: at / 16 - 1/2, rounded up."""
    return ceiling(at - HALF, SUB)


def edge_at(a, b, row):
    """The edge from `a` to `b` in a row: the first pixel whose centre is at or to the right of it."""
    down = b[1] - a[1]
    return ceiling(a[0] * down + (b[0] - a[0]) * (SUB * row + HALF - a[1]) - HALF * down, SUB * down)


class Triangle:
    """The vertices from top to bottom, `a`, `b`, `c` (of two with the same y the one further left first); `drawn`: whether it has an area and a
    row's centre on the surface between its top and its bottom; `left`: the long edge is the right one, and
    pixels go to the left from it; `top`, the first row; `rows1` and `rows2`, the rows beside the upper short edge and
    beside the lower one."""

    def __init__(self, *verts, height):
        self.a, self.b, self.c = a, b, c = sorted(verts, key=lambda vert: (vert[1], vert[0]))
        self.area = area2(a, b, c)
        self.top = max(first_centre(a[1]), 0)
        end = min(first_centre(c[1]), height)
        self.drawn = self.area != 0 and self.top < end
        if self.drawn:
            middle = min(max(first_centre(b[1]), self.top), end)
            self.left = self.area < 0
            self.rows1, self.rows2 = middle - self.top, end - middle
            self.step = (c[0] - a[0]) // (c[1] - a[1])          # the whole pixels that the long edge moves in a row
            self.first_x = edge_at(a, c, self.top) - self.left  # the first row's first pixel

    def edges(self):
        """The three edges, each in its rows: the long one, the upper short one, the lower."""
        rows = range(self.top, self.top + self.rows1 + self.rows2)
        return ([edge_at(self.a, self.c, row) for row in rows], [edge_at(self.a, self.b, row) for row in rows[:self.rows1]],
                [edge_at(self.b, self.c, row) for row in rows[self.rows1:]])


def quotients(tri, values):
    """An attribute's change for a pixel to the right, for a row straight down, and from the top vertex to the first row's
    first pixel's centre: exact, for `values` at a, b and c."""
    a, b, c = tri.a, tri.b, tri.c
    va, vb, vc = values
    right = Fraction((vb - va) * (c[1] - a[1]) - (vc - va) * (b[1] - a[1]), tri.area)         # for a sixteenth of a pixel
    down = Fraction((vc - va) * (b[0] - a[0]) - (vb - va) * (c[0] - a[0]), tri.area)
    return SUB * right, SUB * down, right * (SUB * tri.first_x + HALF - a[0]) + down * (SUB * tri.top + HALF - a[1])


def plane(tri, values, half=False):
    """An attribute's start, gradient per row and gradient per pixel, as whole numbers of any size; `half` a unit (of 65536) is added to the start."""
    right, down, way = (nearest(part) for part in quotients(tri, values))
    return values[0] + way + (0x8000 if half else 0), down + tri.step * right, right


def fits(tri, values):
    """Whether the gradients fit 32 bits."""
    return all(-(1 << 31) <= nearest(part) < 1 << 31 for part in quotients(tri, values)[:2])


def lod_at_the_middle(tri, stq):
    """The triangle LOD in sixteenths of a level, not rounded; None if the texture does not move across the triangle. `stq`: S, T and Q at a, b
    and c, as the numbers they are (Q 2**28 everywhere without perspective).

    A pixel's level is log2 of the number of texels that a step of one pixel crosses, to the right or down, whichever
    is more, rounded to the nearest: half a level is added, and the pixel rounds down. The pixel itself puts in the 2 * (31 - log2 of its
    Q). The log2 that it uses is too small by 0 to 0.086, and counts twice: the middle of what that comes to, 0.086 of a level, is taken off here."""
    q = Fraction(sum(stq[2]), 3)
    most = 0.0
    for way in (0, 1):
        moves = [quotients(tri, part)[way] for part in stq]
        # u is 4096 * S / Q; how it changes with S and Q changing together.
        u, v = (4096 * (move - Fraction(sum(part), 3) / q * moves[2]) / q for move, part in zip(moves[:2], stq[:2]))
        most = max(most, math.hypot(u, v))
    if most == 0:
        return None
    return 16 * (math.log2(most) + 0.5 - 0.086) - 32 * (31 - math.log2(q))


def random_triangles(rng, count, kind):
    """`count` triangles that are drawn, with everything: three of (x, y, depth, (red, green, blue, alpha), u, v, w), u and v in 1/65536 of a texel, and
    the height of the surface. `kind`: "on screen"; or "extreme": huge ones, slivers, some smaller than a pixel, some nearly flat, with w up to
    4096 times apart."""
    found = 0
    while found < count:
        reach, far, height = (200, 30.0, 240) if kind == "on screen" else (2048, 4096.0, 1024)
        shape = "any" if kind == "on screen" else rng.choice(["huge", "sliver", "tiny", "shallow"])
        if shape == "any":
            points = [(rng.randint(-40 * SUB, 360 * SUB), rng.randint(-40 * SUB, 280 * SUB)) for _ in range(3)]
        elif shape == "huge":
            points = [(rng.randint(-MAX_COORD, MAX_COORD), rng.randint(-MAX_COORD, MAX_COORD)) for _ in range(3)]
        elif shape == "sliver":
            p, q = [(rng.randint(0, 320 * SUB), rng.randint(0, 240 * SUB)) for _ in range(2)]
            t = rng.random()
            points = [p, q, tuple(round(p[i] + t * (q[i] - p[i])) + rng.randint(-3, 3) for i in (0, 1))]
        elif shape == "tiny":
            p = (rng.randint(0, 320 * SUB), rng.randint(0, 240 * SUB))
            points = [p] + [(p[0] + rng.randint(-32, 32), p[1] + rng.randint(-32, 32)) for _ in range(2)]
        else:
            y = rng.randint(0, 240 * SUB)
            points = [(rng.randint(-MAX_COORD, MAX_COORD), y + rng.randint(-20, 20)) for _ in range(3)]
        if Triangle(*points, height=height).drawn:
            found += 1
            yield [(x, y, rng.choice([0, 65535, rng.randrange(65536)]), tuple(rng.randrange(256) for _ in range(4)),
                    *(rng.randint(-reach * 256, reach * 256) << 8 for _ in range(2)), 2.0 ** rng.uniform(0, math.log2(far))) for x, y in points], height
