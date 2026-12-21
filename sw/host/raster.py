"""Triangles with the FPGA's rasteriser (rtl/rast/rasteriser.sv) from the PC.

    from hostlink import HostLink
    from gfx import Gfx, rgb
    from raster import Raster, texture_words

    with HostLink() as link:
        g, r = Gfx(link), Raster(link)
        g.clear(0)
        r.clear_depth()
        r.triangle((160, 20, 100), (300, 200, 100), (20, 220, 100), rgb(255, 160, 0))
        r.triangle((10, 10, 50), (90, 20, 50), (40, 90, 50),
                   colors=[(255, 0, 0), (0, 255, 0), (0, 0, 255)])     # a colour per corner
        link.mem_write(0x40000, texture_words(picture))                # 64 x 64 words, somewhere off screen
        r.textures_changed()
        r.texture(0x40000, 64, levels=True)
        r.triangle((200, 10, 50), (300, 10, 50), (200, 110, 50),
                   uvs=[(0, 0), (64, 0), (0, 64)])                     # a place in the texture per corner
        r.triangle((10, 120, 50), (150, 120, 50), (60, 230, 30),
                   uvs=[(0, 0), (64, 0), (32, 64)], ws=[9, 9, 3])      # and each corner's distance from the eye
        g.show()

A vertex is (x, y, z): x and y in pixels, fractions welcome, with pixel (0, 0)
covering 0..1 in both directions, so its centre is at (0.5, 0.5); z is the
depth, 0 (near) to 65535 (far).

The FPGA walks along the triangle's edges row by row and fills the pixels
between them, adding a constant to the depth (and to red, green and blue)
from each pixel to the next. This file works out the numbers it needs for
that: everything that takes a division. What the FPGA does with them is
defined by sim/models/raster_model.py.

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

(Raster.corners(True) sends the three corners' x and y in place of all that,
and the FPGA works rows and edges out, the same ones: for a design that has
it, which has_corners(link) finds out. docs/edges-in-fpga.md.)

Values across a triangle
------------------------
Depth, colour and the place in the texture are given at the corners; in
between they lie on a plane through the three (class Plane). The FPGA needs
the plane's slope per pixel and per row, and its value at the first pixel.
These are rounded to 16.16 fixed point; over a whole triangle the rounding
adds up to far less than one step of an 8-bit colour or a 16-bit depth, and
to less than a tenth of a texel.

How precise
-----------
The rule, for this library and for anything else that makes the words (the
C++ player, later the FPGA itself):

  - The edges' words are exact, always: which pixels a triangle has does not
    depend on how anything was rounded.
  - A stepped value's words (start, per row, per pixel) are within 1 in the
    last bit, 2**-16, of the exact ones.
  - For a triangle thinner than a pixel (its height over its longest side is
    under one pixel) nothing is promised about the stepped values. Its steps
    are a difference divided by next to nothing; they may not even fit their
    32 bits, and then they wrap around. Such a triangle has a few pixels or
    none, and a step is applied over part of a pixel only.

"Exact" is the arithmetic in whole numbers of any size, class Whole of
sim/models/setup_study.py; a test holds the library to the rule.

(Raster.values(True) sends each value as it is at the three corners, for
the FPGA to work the words out: docs/values-in-fpga.md, for a design that
has it, which way_of(link) finds out. The words are then exact for the corner values as they
are sent: depth and colour are whole numbers there anyway, and the texture's
numbers are rounded to 2**-16 at each corner, as the start word is at the
first pixel now.)

Corners kept in the FPGA
------------------------
(docs/corners-kept.md; for a design that has it, which way_of(link) finds
out.) The FPGA has a memory of 256 corners. Raster.keep() writes corners
there, each with what is given at it: the place on the screen, depth,
colour, the place in the texture, and how near it is. Raster.draw() then
draws triangles by the corners' numbers, two bytes a number: every three a
triangle, or a strip, or a fan. A corner that six triangles meet in is sent
once. The FPGA sorts a triangle's corners, scales Q for it and makes S and
T; of that only the level's word is still worked out here, and for it the
sort and the scaling are done here once more.

Textures
--------
A texture is a picture 1 to 256 pixels wide and 1 to 256 high (each a power
of two; it need not be square), of 16-bit colours like the framebuffer's, in
the FPGA's memory at an address that is a multiple of 64, as texture_words
gives it: not row after row but square within square ("Morton order"), so
that 64 words in a row are an 8 x 8 square of it (16 x 4 of a picture that
is 4 high, and so on: no word is left empty for a thin picture). Where a
size is asked for, it is one number for a square or (width, height). Raster.texture makes one the texture that triangles are
drawn with. That costs nothing: the FPGA fetches the squares a triangle
needs when it needs them, and keeps them (of all textures together, 1024
squares, 65,536 texels). uvs gives each corner its place in the texture, in
texels; places beyond the texture repeat it.

    textures = Textures(r, 2 * 320 * 240)      # where they go: behind the two pages
    crate = textures.add(picture)              # rows of 16-bit colours
    r.texture(crate, filter=True)

Textures puts them one right after the other, and that is not only to save
room: where a square is kept in the FPGA is decided by the lowest ten bits
of its number in the memory (its address / 64), so two textures at round
addresses, 0x40000 and 0x50000, would want the same places and push each
other's squares out with every triangle. One after the other, up to 1024
squares' worth of textures have a place each. (By hand: link.mem_write of
texture_words, then textures_changed(), which tells the FPGA that what it
keeps may be out of date.)

A texture can also be drawn: Textures.room gives a place without writing
anything, Raster.target(that) makes triangles go there, in the texture's
order, and Raster.make_levels draws its smaller copies.

Perspective
-----------
Between the corners the place in the texture is filled in evenly across the
*screen*. That is right for a triangle that faces the viewer. On one seen at
an angle the far end takes fewer pixels than the near end, so equal steps on
the screen are unequal steps on the surface, and the texture comes out bent.
ws gives each corner's distance from the eye (in any unit: only the ratios
count), and the triangle is then drawn right: u/w, v/w and 1/w, which do
change evenly across the screen, are what the FPGA steps, and it divides the
first two by the third for every pixel. What is sent:

    Q = 1/w, scaled so that the nearest corner's is 2**31
    S = u * Q / 4096,  T = v * Q / 4096

The FPGA's u is 4096 * S / Q. Q is made as large as it can be because the
precision of the division is that of Q; S and T then fit 32 bits for u and v
up to 4096 texels either way. To stay well within that for a texture that
repeats many times, u and v of all three corners are first moved by a whole
number of textures, which changes nothing, so that they lie around 0.

Smaller copies ("MIP levels")
-----------------------------
A texture drawn small, far away or on a small triangle, has more texels
than there are pixels for them. Each pixel then shows whichever texel its
centre happens to hit, a different one in the next frame: the surface
sparkles. The cure is to keep the texture at half its size as well, at a
quarter, and so on down to one texel, each texel the mean of four of the
level before, and to take each pixel's colour from the level whose texels
are about a pixel large on the screen.

    words = texture_words(picture, 64)     # the texture, then its smaller copies
    link.mem_write(0x40000, words)
    r.texture(0x40000, 64, levels=True)

Triangles are drawn as before; mip(False) switches it off for a comparison.
The FPGA picks the level for every pixel, from the distance that perspective
gives it anyway. What it cannot know is how large the texture is on the
triangle to begin with, so one number per triangle comes from here
(mip_base): the level that is right at the triangle's middle. It is the
log2 of how many texels a step of one pixel crosses there, in the direction
(across or down the screen) where that is more.

Between two copies ("trilinear")
--------------------------------
Where a floor goes from one copy of its texture to the next smaller one,
there is a line at which it gets blurrier. With

    r.trilinear()

each pixel is a mix of the two copies nearest to its size, and the line is
gone. The FPGA then takes two clocks for a pixel and not one, and looks up
twice as many texels. It is for textures that have their smaller copies and
are drawn with them; for the rest it changes nothing.

Fog
---
With fog, what is far away fades into one colour: each pixel's colour is
moved towards the fog's, by an amount that goes by the pixel's depth.

    r.fog(color=rgb(16, 24, 56), amounts=lambda depth: (depth - 50000) / 15000)

The amounts are a table of 64 in the FPGA, one for every 1024 depths, and
between them it goes evenly; the function is asked at those depths. It
costs no bytes per triangle. Depths here are what the corners are given
(0 to 65535), which the demo takes from 1/distance: so most of the table
covers what is near, and a fog that begins far away has few entries to
itself (the demo's, five).

From the shell (after `source scripts/env.sh`), on the board:

    python sw/host/raster.py demo          # solids turning over a tiled floor
    python sw/host/raster.py demo --no-fog # the same without fog: see the floor end at a hard edge
    python sw/host/raster.py demo --affine # the same without perspective: see the textures bend
    python sw/host/raster.py demo --no-mip # the same without smaller copies: see the far floor sparkle
    python sw/host/raster.py demo --no-frieze  # without the band at the back, whose texture is 128 x 16
    python sw/host/raster.py demo --slow   # a frame being made, triangle by triangle, on the screen
    python sw/host/raster.py check         # random triangles, compared with the model
    python sw/host/raster.py check --screen --slow   # the same where it can be watched
"""

import collections
import math
import sys
import time
from pathlib import Path

RAST = 0x0500
RAST_CTRL = RAST + 0x00
RAST_DST_BASE = RAST + 0x04
RAST_DST_SIZE = RAST + 0x08
RAST_MODE = RAST + 0x0C
RAST_PARAM = RAST + 0x10
RAST_COLOR = RAST + 0x14
RAST_TEX_BASE = RAST + 0x18
RAST_TEX_SIZE = RAST + 0x1C
RAST_TEX_FETCHES = RAST + 0x20
# Counters, see Raster.stats: the registers from RAST + 0x24 on, in this order.
COUNTERS = ("triangles", "pixels", "written", "fetched", "clocks", "cache_clocks")
RAST_COUNTERS = RAST + 0x24
CLOCK_HZ = 500_000_000 / 6   # the FPGA's clock, as the bitstream is built: SYS_DIV in the Makefile
RAST_FOG_COLOR = RAST + 0x3C
RAST_FOG_TABLE = RAST + 0x40
RAST_CORNER_AT = RAST + 0x44   # the number of the kept corner written next
RAST_CORNER = RAST + 0x48      # a kept corner's next word
RAST_KIND = RAST + 0x4C        # how numbers make triangles, and which are left out
RAST_DRAW = RAST + 0x50        # a kept corner's number: the one that completes a triangle draws it
KEPT = 256                     # corners that the FPGA keeps
KINDS = {"list": 0, "strip": 1, "fan": 2}
KIND_CULL = 4                  # leave triangles out by the way their corners go round
KIND_OTHERS = 8                # those that do not go clockwise on the screen (without: those that do)
DRAW_ANEW = 0x8000             # with a number: forget the numbers before it

CTRL_CLEAR_DEPTH = 1
CTRL_FLUSH_TEX = 2
CTRL_ZERO = 4
MODE_MORTON = 256    # the surface is in Morton order, as textures are: see Raster.target
MODE_FOG = 512
MODE_TRILINEAR = 1024
MODE_CORNERS = 2048  # the parameter list begins with the corners
MODE_VALUES = 4096   # and has each stepped value as it is at the corners
CACHE_BLOCKS = 1024  # blocks of TEX_BLOCK words that the FPGA keeps
TEX_BLOCK = 64       # the FPGA fetches a texture 64 words at a time; a texture's address is a multiple
MODE_DEPTH_TEST = 1
MODE_DEPTH_WRITE = 2
MODE_SHADE = 4
MODE_DITHER = 8
MODE_TEXTURE = 16
MODE_FILTER = 32
MODE_PERSP = 64
MODE_MIP = 128
TEX_LEVELS = 256     # RAST_TEX_SIZE: the texture's smaller copies follow it in the memory
FLAG_DIR = 1         # first parameter word: the long edge is the right one

SUB = 16             # vertex positions are in 1/SUB of a pixel
HALF = SUB // 2      # a pixel's centre, in the same units
MAX_COORD = 32767    # in sub-pixels: 2047 pixels either way
M16 = 0xFFFF
M32 = 0xFFFFFFFF

MAX_UV = 16384       # texels: the 16.16 values keep some room above
MAX_UV_PERSP = 2048  # with perspective, after moving u and v towards 0: S and T keep a bit of room
MAX_W_RATIO = 4096   # farthest corner's w by the nearest's: Q keeps 19 bits at least
Q_NEAR = 1 << 31     # Q at the corner nearest the eye
Q_ONE = 1 << 28      # the Q that the FPGA takes for a triangle without perspective
LOG_ERROR = 0.086    # the FPGA's log2 is too small by 0 to this much (of a doubling)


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


# The arithmetic from here on is 64-bit floating point. The values that are
# stepped have 32 bits and a float's mantissa 53, so 21 are to spare for what
# the rounding of each operation leaves.
#
# Until 2026-12-20 it was exact fractions, nine times slower (157 against 18
# microseconds a triangle). The words are the same: of 100,000 random
# triangles around a screen and 100,000 slivers and other extremes, none has
# a word that differs. (The rule asks for less: see "How precise" at the
# top.) The fraction code is in the history (last in commit f40f303, as
# `exact=True`) and described in docs/hist/2026-12-20-float-setup.md. The
# same definitions in whole numbers of any size are class Whole of
# sim/models/setup_study.py, which gave the fractions' words for every one
# of 110,000 triangles; a test compares the words made here with those.
class Plane:
    """A value given at a triangle's three corners, and in between on the
    plane through them. Corners are (x, y, ...) in sub-pixels."""

    def __init__(self, a, b, c, values):
        va, vb, vc = (float(value) for value in values)
        # The change per sub-pixel to the right and down, times the area.
        self.across = (vb - va) * (c[1] - a[1]) - (vc - va) * (b[1] - a[1])
        self.down = (vc - va) * (b[0] - a[0]) - (vb - va) * (c[0] - a[0])
        self.area = float((b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1]))     # twice the triangle's, signed
        self.per_x, self.per_y = self.across / self.area, self.down / self.area
        self.corner, self.value = a, va

    def words(self, x, row, step, bias=0.5):
        """The six parameter words: the value at pixel x of `row`, what is
        added per row when the long edge moves `step` pixels, and what is
        added per pixel. Each as 16.16 fixed point, rounded to nearest.

        `bias` is added to the value. Half a unit, for a value of which the
        FPGA uses the whole part: cutting the fraction off then rounds to
        nearest, and the small errors of the rounded steps can never take a
        value of 0 below 0, where it would wrap around to the largest value
        there is."""
        per_px = math.floor(self.per_x * (SUB * 65536) + 0.5)
        per_row = math.floor(self.per_y * (SUB * 65536) + 0.5) + step * per_px
        # The way from the corner to the pixel's centre is weighed before the
        # division, not after: a thin triangle's steps are huge, and what the
        # division rounds off in them would be multiplied by the way. (Taken
        # from the C++ player's encode(), which had it so.)
        here = self.value + (self.across * (SUB * x + HALF - self.corner[0])
                             + self.down * (SUB * row + HALF - self.corner[1])) / self.area
        start = math.floor((here + bias) * 65536 + 0.5)
        return [word for value in (start, per_row, per_px) for word in (value & M16, (value >> 16) & M16)]


def around_zero(values, period):
    """The three values moved by one whole multiple of `period`, so that the
    middle of their range is within half a period of 0."""
    middle = (min(values) + max(values)) / 2
    shift = period * math.floor(middle / period + 0.5)
    return [value - shift for value in values]


def near_corners(uvs, ws, wrap=None):
    """A triangle's corners for perspective: their u, their v, and how near
    each is, as a whole number that is 2**31 at the nearest of the three.
    `uvs` are the corners' (u, v) in texels and `ws` their distances from the
    eye; `wrap` is the texture's (width, height), or one number for both, if
    u and v may be moved by multiples of them."""
    ws = [float(w) for w in ws]
    nearest = min(ws)
    if nearest <= 0:
        raise ValueError(f"distances {ws} must be above 0: cut the triangle off in front of the eye")
    if max(ws) > MAX_W_RATIO * nearest:
        raise ValueError(f"distances {ws} are too far apart")
    us, vs = [float(uv[0]) for uv in uvs], [float(uv[1]) for uv in uvs]
    if wrap:
        across, down = (wrap, wrap) if isinstance(wrap, int) else wrap
        us, vs = around_zero(us, across), around_zero(vs, down)
    if max(abs(part) for part in us + vs) > MAX_UV_PERSP:
        raise ValueError(f"texture coordinates {uvs} are out of range")
    return us, vs, [round(Q_NEAR * nearest / w) for w in ws]


def perspective_values(uvs, ws, wrap=None):
    """What the FPGA steps across a triangle drawn in perspective: S, T and
    Q at the three corners, as the values whose 16.16 fixed point form is
    sent. `uvs`, `ws` and `wrap`: see near_corners."""
    us, vs, near = near_corners(uvs, ws, wrap)
    # Q as whole numbers, 2**31 at the nearest corner; then as 16.16 values.
    qs = [q / 65536 for q in near]
    return ([u * q / 4096 for u, q in zip(us, qs)], [v * q / 4096 for v, q in zip(vs, qs)], qs)


Kept = collections.namedtuple("Kept", "x y z colour u v w")
Kept.__doc__ = """A corner as the FPGA keeps it: x and y in sub-pixels, depth;
(red, green, blue) or None; u and v as whole numbers of 1/65536 of a texel,
or None; w, how near, a whole number that is 2**31 at the nearest distance
there is, or None."""


def kept_corner(point, colour=None, uv=None, near=None):
    """A Kept from a corner (x, y, z) in sub-pixels, with what is given at
    it: (red, green, blue), 0..255 each; (u, v) in texels; and how near it
    is, a whole number, 2**31 at most."""
    x, y, z = point
    if not (abs(x) <= MAX_COORD and abs(y) <= MAX_COORD and 0 <= z <= 65535):
        raise ValueError(f"corner {point} is out of range")
    if colour is not None and not all(0 <= part <= 255 for part in colour):
        raise ValueError(f"colour {colour} is out of range")
    if uv is not None and max(abs(part) for part in uv) > (MAX_UV if near is None else MAX_UV_PERSP):
        raise ValueError(f"texture coordinates {uv} are out of range")
    if near is not None and not 1 <= near <= Q_NEAR:
        raise ValueError("a corner is nearer than the nearest distance, or too far away for it")
    u, v = (math.floor(part * 65536 + 0.5) for part in uv) if uv is not None else (None, None)
    return Kept(x, y, z, tuple(colour) if colour is not None else None, u, v, near if uv is not None else None)


def kept_words(corner):
    """The words of a Kept, as they are written to RAST_CORNER in the mode
    that has what it has."""
    words = [corner.x & M16, corner.y & M16, corner.z]
    if corner.colour is not None:
        words += [corner.colour[0] << 8 | corner.colour[1], corner.colour[2]]
    if corner.u is not None:
        words += [corner.u & M16, (corner.u >> 16) & M16, corner.v & M16, (corner.v >> 16) & M16]
    if corner.w is not None:
        words += [corner.w & M16, corner.w >> 16]
    return words


def by_numbers(numbers, kind):
    """The triangles that a run of corners' numbers makes, as a "list" (every
    three), a "strip" (each with the two before it) or a "fan" (each with the
    first and the one before it): for each, the place in the run of the
    number that completes it, and its three numbers in the order the FPGA
    takes them in. (A strip's every second triangle goes round the other
    way; the FPGA knows.)"""
    if kind == "list":
        return [(at + 2, tuple(numbers[at:at + 3])) for at in range(0, len(numbers) - 2, 3)]
    if kind == "strip":
        return [(at + 2, tuple(numbers[at:at + 3])) for at in range(len(numbers) - 2)]
    return [(at + 2, (numbers[0], numbers[at + 1], numbers[at + 2])) for at in range(len(numbers) - 2)]


def gathered(three, perspective):
    """What the FPGA makes of three kept corners, in the order their numbers
    came (rtl/rast/rast_gather.sv; `gather` in sim/models/raster_model.py):
    the corners (x, y) from top to bottom, and from left to right where two
    have the same y; and at each what is stepped across the texture, as
    mip_base wants it: (u, v), or (S, T, Q) with `perspective`. For that the
    three w are moved left by the same number of bits, as far as the largest
    stays below 2**31, and are Q; S is u * Q / 2**28 to the nearest whole
    number, and T the same of v."""
    a, b, c = sorted(three, key=lambda corner: (corner.y, corner.x))
    if not perspective:
        return [(k.x, k.y) for k in (a, b, c)], [(k.u / 65536, k.v / 65536) for k in (a, b, c)]
    most, n = a.w | b.w | c.w, 0
    while n < 30 and not (most << n) & 0xC0000000:
        n += 1
    stepped = []
    for k in (a, b, c):
        q = (k.w << n) & M32
        stepped.append((((k.u * q + (1 << 27)) >> 28) / 65536, ((k.v * q + (1 << 27)) >> 28) / 65536, q / 65536))
    return [(k.x, k.y) for k in (a, b, c)], stepped


def mip_base(a, b, c, stepped, bias=0, still=False):
    """The parameter word that says which of the texture's smaller copies a
    triangle is drawn with. `stepped` is what the FPGA steps across it, at
    each corner: (u, v) in texels, or (S, T, Q) with perspective; corners are
    in sub-pixels. `bias` is added to the level: 1 for a level smaller
    (smoother), -1 for one larger (sharper).

    The FPGA's level for a pixel is (word + 32 * (31 - log2 Q)) // 16, with
    Q the pixel's 32-bit number: the level changes with the distance, by two
    for each doubling, and the word says from where. Here the level that is
    right at the triangle's middle is worked out and the word made to fit.
    Right is the log2 of the number of texels that a step of one pixel
    crosses, to the right or down, whichever is more: where a pixel covers
    two texels each way the level is 1, the copy at half the size. Rounded
    to the nearest level, so half a level is added: the FPGA rounds down.

    `still`: the texture does not move across the triangle (its corners are
    at one and the same place in it). The caller says so, because the
    arithmetic cannot: in perspective S and Q each have a step, and "S's
    step less S / Q times Q's step" leaves a crumb where 0 should be."""
    if len(stepped[0]) == 2:                 # no perspective: the FPGA's Q is the same everywhere
        stepped = [(u, v, Q_ONE / 65536) for u, v in stepped]
    planes = [Plane(a, b, c, values) for values in zip(*stepped)]
    s, t, q = (sum(values) / 3 for values in zip(*stepped))              # at the middle
    most = 0.0
    for way in ("per_x", "per_y"):
        s_step, t_step, q_step = (getattr(plane, way) * SUB for plane in planes)
        # u is 4096 * S / Q; how it changes with S and Q changing together.
        u_step, v_step = s_step - s / q * q_step, t_step - t / q * q_step
        most = max(most, math.hypot(u_step, v_step) * 4096 / q)
    if most == 0 or still:
        return 0x8000                        # one texel all over: the lowest number there is, level 0
    # (Half the error of the FPGA's log2 is taken off, so that it is out
    # evenly both ways.)
    level = math.log2(most) + bias + 0.5 - LOG_ERROR
    word = round(16 * level - 32 * (31 - math.log2(q * 65536)))
    return min(max(word, -32768), 32767) & M16


def morton(u, v):
    """The place of texel u, v in a square picture as the FPGA wants it in
    the memory: the bits of u and v in turn, u's lowest bit lowest. Every 4,
    16, 64 ... words in a row are then a square of the picture."""
    at = 0
    for bit in range(12):
        at |= ((u >> bit) & 1) << (2 * bit) | ((v >> bit) & 1) << (2 * bit + 1)
    return at


def sides(size):
    """A texture's width and height, from one number (a square) or from
    (width, height). Each is 1, 2, 4, ... 256."""
    width, height = (size, size) if isinstance(size, int) else size
    for side in (width, height):
        if not isinstance(side, int) or side & (side - 1) or not 1 <= side <= 256:
            raise ValueError("a texture is 1, 2, 4, ... 256 texels wide, and high")
    return width, height


def place_in(width, height, u, v):
    """The place of texel u, v in a picture of width x height (powers of
    two) as the FPGA wants it: u and v take turns for as many bits as the
    shorter side has, and what the longer side has left follows above. So
    the picture is a row or a column of squares, each in Morton order."""
    turns = min(width, height).bit_length() - 1
    low = (1 << turns) - 1
    return morton(u & low, v & low) | ((u | v) >> turns) << (2 * turns)


def level_sizes(size, levels=True):
    """The (width, height) of a texture and, with `levels`, of each of its
    smaller copies: half as wide and half as high each time, but not less
    than 1, down to 1 x 1."""
    width, height = sides(size)
    out = [(width, height)]
    while levels and (width, height) != (1, 1):
        width, height = max(width // 2, 1), max(height // 2, 1)
        out.append((width, height))
    return out


def texture_words(rows, size=None, levels=True):
    """A texture's words as the FPGA wants them in the memory, to be written
    at an address that is a multiple of 64: the picture in the FPGA's order
    (see place_in), followed, with `levels`, by its smaller copies, each in
    that order too: half the size, a quarter, ... down to one texel, as
    Raster.texture takes them with levels=True. `rows` are rows of 16-bit
    colours, or all the words in one list, row after row, with `size`. A
    texel of a smaller copy is the mean of those it covers (four, or two
    where the picture is down to one row or column), worked out with
    fractions and rounded for each level alone, so the rounding does not
    add up from level to level."""
    words = [word for row in rows for word in row] if size is None else list(rows)
    width, height = sides((len(rows[0]), len(rows)) if size is None else size)
    if len(words) != width * height:
        raise ValueError("a texture's rows are all as long, and there are as many words as its size says")

    def in_order(picture, width, height):
        out = [0] * (width * height)
        for v in range(height):
            for u in range(width):
                out[place_in(width, height, u, v)] = picture[v * width + u]
        return out

    level = [((word >> 11) / 31, ((word >> 5) & 63) / 63, (word & 31) / 31) for word in words]
    out = in_order(words, width, height)
    for half_w, half_h in level_sizes((width, height), levels)[1:]:
        across, down = width // half_w, height // half_h      # texels of the level before under each: 2 or 1
        level = [tuple(sum(level[(down * y + dy) * width + across * x + dx][part]
                           for dy in range(down) for dx in range(across)) / (across * down) for part in range(3))
                 for y in range(half_h) for x in range(half_w)]
        out += in_order([round(r * 31) << 11 | round(g * 63) << 5 | round(b * 31) for r, g, b in level], half_w, half_h)
        width, height = half_w, half_h
    return out


def triangle_words(a, b, c, colors=None, uvs=None, height=1024, ws=None, wrap=None, mip=None, corners=False, values=False):
    """The parameter words for a triangle, or None if it has no pixels.
    Vertices are (x, y, z) with x and y in sub-pixels; `colors` are three
    (red, green, blue), 0..255 each, for a colour per corner; `uvs` are three
    (u, v) in texels, for a textured triangle; `ws` with them are the three
    distances from the eye, for perspective (`wrap`: see perspective_values);
    `mip` with them is a number for a triangle drawn with the texture's
    smaller copies, 0 normally (the `bias` of mip_base).
    Rows outside 0..height-1 are left out here; the FPGA leaves out what is
    beyond the left and right.

    The edges are whole-number arithmetic: which pixels a triangle has is
    exact. The values that change across it are worked out in 64-bit
    floating point (see above class Plane).

    `corners`: the list for mode bit MODE_CORNERS, which begins with the
    three corners' x and y, top to bottom, in place of the nineteen words
    about rows and edges. The values' words are the same either way: they
    count from the long edge's first pixel, which is worked out here as the
    FPGA does it.

    `values`: the list for mode bits MODE_CORNERS and MODE_VALUES: the
    corners, then each value as it is at the top, the middle and the bottom
    corner. Depth, one word a corner; colour, two words a corner (red and
    green, then blue; depth and colour to the nearest whole number); u and
    v, or S, T and Q, each rounded to 2**-16, two words a corner, low half
    first. The level's word is the same as in the other lists."""
    for v in (a, b, c):
        if not (abs(v[0]) <= MAX_COORD and abs(v[1]) <= MAX_COORD and 0 <= v[2] <= 65535):
            raise ValueError(f"vertex {v} is out of range")
    if colors and not all(0 <= part <= 255 for colour in colors for part in colour):
        raise ValueError(f"colours {colors} are out of range")
    if uvs and not all(abs(part) <= MAX_UV for uv in uvs for part in uv):
        raise ValueError(f"texture coordinates {uvs} are out of range")

    still = bool(uvs) and tuple(uvs[0]) == tuple(uvs[1]) == tuple(uvs[2])     # the texture does not move: for mip_base

    # With perspective, S, T and Q take the place of u and v.
    if uvs and ws:
        uvs = list(zip(*perspective_values(uvs, ws, wrap)))

    # Each corner with everything that is given at it, sorted from top to bottom.
    given = [(tuple(v), tuple(colors[i]) if colors else (), tuple(uvs[i]) if uvs else ())
             for i, v in enumerate((a, b, c))]
    (a, colour_a, uv_a), (b, colour_b, uv_b), (c, colour_c, uv_c) = sorted(given, key=lambda v: (v[0][1], v[0][0]))
    area2 = (b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1])
    if area2 == 0:
        return None                                            # no area: no pixels

    top, bottom = max(first_row(a[1]), 0), min(first_row(c[1]), height)
    if top >= bottom:
        return None
    middle = min(max(first_row(b[1]), top), bottom)            # the first row of the second short edge

    # The long edge runs from the top corner to the bottom one. area2 > 0: the
    # middle corner is to its right, so the long edge is the left one and the
    # FPGA walks to the right from it; otherwise it walks to the left.
    to_the_left = area2 < 0
    major = Edge(a, c)
    words = [FLAG_DIR if to_the_left else 0, top, middle - top, bottom - middle]
    words += major.words(top)
    words += Edge(a, b).words(top) if middle > top else [0] * 5
    words += Edge(b, c).words(middle) if bottom > middle else [0] * 5
    if corners or values:
        words = [part & M16 for corner in (a, b, c) for part in corner[:2]]
    if values:
        words += [round(corner[2]) for corner in (a, b, c)]
        if colour_a:
            for red, green, blue in (colour_a, colour_b, colour_c):
                words += [round(red) << 8 | round(green), round(blue)]
        for part in range(len(uv_a)):                                                          # u, v; or S, T, Q
            for value in (uv_a[part], uv_b[part], uv_c[part]):
                whole = math.floor(value * 65536 + 0.5)
                words += [whole & M16, (whole >> 16) & M16]
        if uv_a and mip is not None:
            words.append(mip_base(a, b, c, (uv_a, uv_b, uv_c), mip, still))
        return words

    # The first row's first pixel: at the long edge, on the triangle's side of it.
    x_first = major.at_row(top)[0] - (1 if to_the_left else 0)
    step = major.dx // major.dy
    words += Plane(a, b, c, (a[2], b[2], c[2])).words(x_first, top, step)                     # depth
    for part in range(len(colour_a)):                                                          # red, green, blue
        words += Plane(a, b, c, (colour_a[part], colour_b[part], colour_c[part])).words(x_first, top, step)
    for part in range(len(uv_a)):                                                              # u, v; or S, T, Q
        # (No bias: the FPGA uses fractions of these, and a texel has no "nearest".)
        words += Plane(a, b, c, (uv_a[part], uv_b[part], uv_c[part])).words(x_first, top, step, bias=0)
    if uv_a and mip is not None:
        words.append(mip_base(a, b, c, (uv_a, uv_b, uv_c), mip, still))
    return words


Texture = collections.namedtuple("Texture", "base size levels")
Texture.__doc__ = """A texture in the memory: its address, its size (texels
a side, or (width, height) if it is not square), and whether its smaller
copies follow it."""


def texture_room(size, levels=True):
    """The words that a texture takes in the memory, in whole blocks."""
    words = sum(width * height for width, height in level_sizes(size, levels))
    return -(-words // TEX_BLOCK) * TEX_BLOCK


class Textures:
    """Where textures go in the memory: one right after the other from
    `start` (rounded up to a block), each from a new block. So their blocks
    have numbers that follow each other, and as long as there are no more of
    them than the FPGA keeps (CACHE_BLOCKS; see `crowded`), no two want the
    same place there."""

    def __init__(self, raster, start):
        self.raster = raster
        self.start = self.next = -(-start // TEX_BLOCK) * TEX_BLOCK
        self.all = []

    def room(self, size, levels=True):
        """Room for a texture of `size` texels a side, or of (width,
        height), and with `levels` its smaller copies. Nothing is written:
        for a texture that is drawn (Raster.target, Raster.make_levels)."""
        width, height = sides(size)
        texture = Texture(self.next, width if width == height else (width, height), bool(levels))
        self.next += texture_room(size, levels)
        self.all.append(texture)
        return texture

    def add(self, rows, size=None, levels=True):
        """Put a picture into the memory as a texture (rows of 16-bit
        colours, or all the words in one list with `size`), with `levels`
        its smaller copies after it, and tell the FPGA that texture words
        have changed. Returns the Texture, for Raster.texture."""
        words = texture_words(rows, size, levels)
        texture = self.room((len(rows[0]), len(rows)) if size is None else size, levels)
        self.raster.link.mem_write(texture.base, words)
        self.raster.textures_changed()
        return texture

    @property
    def blocks(self):
        """How many of the FPGA's blocks all the textures take together."""
        return (self.next - self.start) // TEX_BLOCK

    @property
    def crowded(self):
        """True if the textures are more than the FPGA keeps at a time:
        some then share a place, and drawing with both in turn fetches them
        again and again. It is slower, never wrong."""
        return self.blocks > CACHE_BLOCKS


# How a triangle is sent: as rows and edges and each value's steps, all
# worked out here; as its three corners, with the values' steps; with each
# value as it is at the corners too; or as three corners written into the
# FPGA's memory of corners, and their numbers. Each later way needs a design
# that has it.
WAYS = ("edges", "corners", "values", "kept")
SENT_AS = {"edges": "rows and edges", "corners": "corners", "values": "corners with their values",
           "kept": "numbers of corners kept in the FPGA"}


def way_of(link):
    """The last of WAYS that the design on the board has: its mode register
    keeps bit 11 if it takes a triangle as its three corners
    (docs/edges-in-fpga.md), and bit 12 if it takes the stepped values as
    they are at the corners (docs/values-in-fpga.md); and it has a register
    RAST_KIND if it keeps corners (docs/corners-kept.md). Both registers are
    left as they were (a strip or fan that was begun is not: writing
    RAST_KIND begins anew)."""
    before = link.read(RAST_MODE)
    link.write(RAST_MODE, before | MODE_CORNERS | MODE_VALUES)
    kept = link.read(RAST_MODE)
    link.write(RAST_MODE, before)
    kind = link.read(RAST_KIND)
    link.write(RAST_KIND, kind ^ 1)
    keeps = link.read(RAST_KIND) == kind ^ 1
    link.write(RAST_KIND, kind)
    return "kept" if keeps else "values" if kept & MODE_VALUES else "corners" if kept & MODE_CORNERS else "edges"


def has_corners(link):
    """Whether the design on the board takes a triangle as its three corners."""
    return way_of(link) != "edges"


class Raster:
    def __init__(self, link, base=0, width=320, height=240):
        """Draws triangles into the surface of `width` x `height` pixels at
        memory word address `base`. `link` is anything with write(addr,
        value) and read(addr); write_block(addr, values) is used if there."""
        self.link = link
        self._sent = {}
        self._mode = MODE_DEPTH_TEST | MODE_DEPTH_WRITE
        self._tex_size = None
        self._tex_levels = False
        self._mip = 0        # what is added to the level, or None for no smaller copies
        self._level = None   # the copy to draw from whatever the size, see mip()
        self._drawn = False  # triangles have gone to a surface in Morton order: a texture has changed
        self._pause = 0      # seconds to wait after each triangle, see slow()
        self._by_numbers = False   # triangle() writes its corners into the FPGA's memory and draws by numbers
        self._kept = {}      # what keep() has written: number -> Kept
        self._kept_at = None       # the corner that the FPGA writes next, if known
        self._next = 0       # where triangle() keeps its next three corners
        self._nearest = 1.0  # see nearest()
        self.triangles = 0   # sent so far (those with no pixels are not sent)
        self.width, self.height, self.morton = width, height, False
        # Whatever a program before this one left in the FPGA's parameter
        # list (it may have been stopped halfway through a triangle) would
        # be taken for the start of this one's first triangle: any write
        # to the control register starts the list afresh.
        link.write(RAST_CTRL, 0)
        self.target(base, width, height)
        self._set(RAST_MODE, self._mode)

    def _set(self, addr, value):
        if self._sent.get(addr) != value:
            self.link.write(addr, value)
            self._sent[addr] = value

    def _set_mode(self, bits, on):
        for bit, value in zip(bits, on):
            self._mode = self._mode | bit if value else self._mode & ~bit
        self._set(RAST_MODE, self._mode)

    def target(self, base, width=None, height=None, morton=False):
        """The surface drawn into from now on: `width` x `height` pixels at
        memory address `base`, row after row.

        Or a texture: target(a Texture) draws into it (not into its smaller
        copies: make_levels() does those afterwards). `morton` is what that
        sets: the surface's sides are powers of two, and its pixels are in
        the order of a texture's texels and not row after row. When
        the drawing then goes somewhere else again, the FPGA is told that a
        texture has changed. The depth buffer is one for all surfaces, as
        ever: clear it when going from one to another."""
        if isinstance(base, Texture):
            (width, height), base, morton = sides(base.size), base.base, True
        width = self.width if width is None else width
        height = self.height if height is None else height
        if morton and (width & (width - 1) or height & (height - 1) or not width or not height):
            raise ValueError("a surface in a texture's order has sides that are powers of two")
        if self._drawn:
            self.textures_changed()
        self.base, self.width, self.height, self.morton = base, width, height, bool(morton)
        self._set(RAST_DST_BASE, base)
        self._set(RAST_DST_SIZE, self.height << 16 | self.width)
        self._set_mode((MODE_MORTON,), (morton,))

    def depth(self, test=True, write=True):
        """Whether pixels are compared with the depth buffer (drawn only if
        nearer), and whether drawn pixels put their depth into it."""
        self._set_mode((MODE_DEPTH_TEST, MODE_DEPTH_WRITE), (test, write))

    def corners(self, on=True):
        """Send a triangle's three corners in place of its rows and edges,
        and let the FPGA work those out: 13 words less a triangle. For a
        design that has that (docs/edges-in-fpga.md; has_corners(link) says
        whether): an older one would take such a list for one of the other
        kind. The demo and the check here send corners if the design has
        them."""
        self._set_mode((MODE_CORNERS, MODE_VALUES), (on, on and bool(self._mode & MODE_VALUES)))
        self._by_numbers = False

    def values(self, on=True):
        """Send each value (depth, colour, the place in the texture) as it
        is at the three corners, and let the FPGA work out what it steps
        with: with everything on, 34 words a triangle for 49. That is on
        top of corners(), which this turns on too; values(False) leaves the
        corners on. For a design that has it (docs/values-in-fpga.md;
        way_of(link) says)."""
        self._set_mode((MODE_CORNERS, MODE_VALUES), (on or bool(self._mode & MODE_CORNERS), on))
        self._by_numbers = False

    def send_as(self, way):
        """Send triangles one of WAYS from now on. (With "kept", triangle()
        writes its three corners into the FPGA's memory of corners and
        draws them by their numbers: nothing is shared, but it is drawn
        that way. keep() and draw() are there for sharing.)"""
        self._set_mode((MODE_CORNERS, MODE_VALUES), (way != "edges", way in ("values", "kept")))
        self._by_numbers = way == "kept"

    @property
    def by_numbers(self):
        """Whether triangles go as kept corners and their numbers
        (send_as("kept")). A program that has corners to share then does
        better with keep() and draw() than with triangle()."""
        return self._by_numbers

    def free(self, count):
        """The first of `count` numbers in a row that triangle() will not
        take for its own corners (it takes three for each triangle, round
        and round all 256), for keep()."""
        if not 0 < count <= KEPT:
            raise ValueError(f"1 to {KEPT} corners")
        first = self._next
        self._next = (self._next + count) % KEPT
        return first

    def nearest(self, distance):
        """The distance from the eye that no corner given to keep() is
        nearer than (1 at first): a corner there is kept with w = 2**31,
        one twice as far with half that. Corners up to some thousand times
        as far keep enough of w (4,096 times: 19 bits). Corners kept before
        are not changed: set it before the first."""
        if distance <= 0:
            raise ValueError("the nearest distance is above 0")
        self._nearest = float(distance)

    def _block(self, addr, words):
        if hasattr(self.link, "write_block"):
            self.link.write_block(addr, words)
        else:
            for word in words:
                self.link.write(addr, word)

    def _keep(self, first, corners):
        """Write Kepts, which all have the same things given, from number
        `first` on."""
        if not corners:
            return
        has = corners[0]
        self._set_mode((MODE_SHADE, MODE_TEXTURE, MODE_PERSP), (has.colour is not None, has.u is not None, has.w is not None))
        first %= KEPT
        if self._kept_at != first:
            self.link.write(RAST_CORNER_AT, first)
        self._block(RAST_CORNER, [word for corner in corners for word in kept_words(corner)])
        self._kept.update(((first + i) % KEPT, corner) for i, corner in enumerate(corners))
        self._kept_at = (first + len(corners)) % KEPT

    def keep(self, first, points, colors=None, uvs=None, ws=None):
        """Write corners into the FPGA's memory of corners, numbers `first`,
        `first` + 1 and so on (after 255 comes 0). `points` are (x, y, z)
        as for triangle(); `colors`, `uvs` and `ws`, if given, have one
        entry for each: (red, green, blue), 0..255; the place in the
        texture, (u, v) in texels; the distance from the eye, not nearer
        than nearest() says. A corner stays as it is until it is written
        again, and draw() draws triangles of them.

        With `ws` (perspective), u and v are within 2,048 texels of 0: they
        are not moved by whole textures here, as triangle() does it, since
        a corner has one place in the texture for all its triangles."""
        points = list(points)
        if any(given is not None and len(given) != len(points) for given in (colors, uvs, ws)):
            raise ValueError("one entry for each corner")
        if uvs is None:
            ws = None
        corners = []
        for i, (x, y, z) in enumerate(points):
            near = None
            if ws is not None:
                if ws[i] < self._nearest:
                    raise ValueError(f"a corner at distance {ws[i]} is nearer than the nearest, {self._nearest}")
                near = round(Q_NEAR * self._nearest / ws[i])
            corners.append(kept_corner((round(x * SUB), round(y * SUB), round(z)),
                                       [round(part) for part in colors[i]] if colors is not None else None,
                                       [round(part * 256) / 256 for part in uvs[i]] if uvs is not None else None, near))
        self._keep(first, corners)

    def draw(self, numbers, kind="list", leave_out=None, color=0xFFFF):
        """Draw triangles of kept corners: `numbers` are the corners'
        numbers, and `kind` says how they make triangles: "list", every
        three are one; "strip", each with the two before it; "fan", each
        with the first and the one before it. Returns how many.

        What is drawn goes by what the corners were kept with: colours,
        the texture, perspective, each if all of them have it. Without
        colours every triangle has `color`, 16 bits.

        `leave_out`: "clockwise" or "anticlockwise": triangles whose
        corners go round that way on the screen, in the order of their
        numbers, are not drawn (for a strip, the order of its first
        triangle: every second one is turned over in a strip). For a
        closed solid whose faces are all given the same way round, that is
        the faces on its far side."""
        numbers = [number % KEPT for number in numbers]
        triangles = by_numbers(numbers, kind)
        if not triangles:
            return 0
        missing = [number for number in numbers if number not in self._kept]
        if missing:
            raise ValueError(f"corner {missing[0]} has not been kept")
        used = [self._kept[number] for number in numbers]
        shade = all(corner.colour is not None for corner in used)
        texture = all(corner.u is not None for corner in used)
        persp = texture and all(corner.w is not None for corner in used)
        mip = self._mip if texture and self._tex_levels else None
        if mip is not None and self._mode & MODE_TRILINEAR:
            mip -= 0.5                   # (see triangle())
        if not shade:
            self._set(RAST_COLOR, color & M16)
        self._set_mode((MODE_SHADE, MODE_TEXTURE, MODE_PERSP, MODE_MIP), (shade, texture, persp, mip is not None))
        self._set(RAST_KIND, KINDS[kind] | {None: 0, "clockwise": KIND_CULL, "anticlockwise": KIND_CULL | KIND_OTHERS}[leave_out])
        words = [number | (DRAW_ANEW if at == 0 else 0) for at, number in enumerate(numbers)]
        if mip is not None:
            # The level's word of each triangle goes after the number that completes it.
            for at, three in reversed(triangles):
                words.insert(at + 1, self._level_word([self._kept[number] for number in three], mip, persp))
        self._block(RAST_DRAW, words)
        self.triangles += len(triangles)
        self._drawn = self._drawn or self.morton
        if self._pause:
            self.sync()
            time.sleep(self._pause)
        return len(triangles)

    def _level_word(self, three, mip, persp):
        """The level's base for a triangle of three Kepts (see mip_base)."""
        if self._level is not None and not persp:
            return (round(16 * self._level) - 96) & M16          # (see triangle())
        (a, b, c), stepped = gathered(three, persp)
        if (b[0] - a[0]) * (c[1] - a[1]) == (c[0] - a[0]) * (b[1] - a[1]):
            return 0                     # no area: nothing is drawn
        still = len({(corner.u, corner.v) for corner in three}) == 1
        return mip_base(a, b, c, stepped, mip, still)

    def texture(self, base, size=None, filter=None, levels=False):
        """Draw textured triangles with a Texture (from Textures), or with
        the picture of `size` x `size` words (or of `size`'s width x height)
        at memory address `base`, a multiple of 64, where it is as
        texture_words makes it.
        `filter`: see filter(). `levels`: its smaller copies follow it
        there, and triangles are drawn with them: see mip(). Going from one
        texture to another costs nothing."""
        if isinstance(base, Texture):
            base, size, levels = base
        width, height = sides(size)
        if base % TEX_BLOCK:
            raise ValueError(f"a texture's address is a multiple of {TEX_BLOCK}")
        self._set(RAST_TEX_BASE, base)
        self._tex_size, self._tex_levels = (width, height), bool(levels)
        self._set(RAST_TEX_SIZE, width.bit_length() - 1 | (height.bit_length() - 1) << 4 | (TEX_LEVELS if levels else 0))
        if filter is not None:
            self.filter(filter)

    def textures_changed(self):
        """Say that texture words in the memory have been written since the
        FPGA may have fetched them: it forgets all that it keeps, and
        fetches again what the next triangles need."""
        self.link.write(RAST_CTRL, CTRL_FLUSH_TEX)
        self._drawn = False

    def make_levels(self, texture):
        """Draw the smaller copies of a Texture that was drawn (one that
        has room for them: Textures.room). Each copy is drawn from the one
        before it, as a rectangle in which every pixel's centre is where
        four texels of that one meet: with filtering that is their mean.
        (Where the copies are down to one row or column, two texels: the
        other two are the same ones again.) Target, texture and modes are
        afterwards as they were; the depth buffer is not used."""
        base, size, levels = texture
        if not levels:
            raise ValueError("this texture has no room for smaller copies")
        was = (self.base, self.width, self.height, self.morton, self._mode, self._mip, self._level,
               self._sent.get(RAST_TEX_BASE), self._tex_size, self._tex_levels)
        self.depth(test=False, write=False)
        self.dither(False)
        self.fog(False)
        self.trilinear(False)
        self.texture(base, size, filter=True, levels=True)
        at = base
        (width, height), *copies = level_sizes(size)
        before = width * height
        for level, (w, h) in enumerate(copies, 1):
            at += before                              # this copy comes after the one before
            before = w * h
            self.target(at, w, h, morton=True)        # (and the copy before is known to have changed)
            self.mip(level=level - 1)
            self.triangle((0, 0, 0), (w, 0, 0), (0, h, 0), uvs=[(0, 0), (width, 0), (0, height)])
            self.triangle((w, 0, 0), (w, h, 0), (0, h, 0), uvs=[(width, 0), (width, height), (0, height)])
        self.target(*was[:4])
        self._mip, self._level = was[5:7]
        if was[7] is not None:
            self._set(RAST_TEX_BASE, was[7])
            self._tex_size, self._tex_levels = was[8:10]
            self._set(RAST_TEX_SIZE, was[8][0].bit_length() - 1 | (was[8][1].bit_length() - 1) << 4
                      | (TEX_LEVELS if was[9] else 0))
        self._mode = was[4]
        self._set(RAST_MODE, self._mode)

    def fetches(self):
        """How many blocks of 64 texture words the FPGA has fetched from the
        memory since textures_changed() was last called (or since reset)."""
        return self.link.read(RAST_TEX_FETCHES)

    def stats(self):
        """What the FPGA has counted since clear_stats() (or reset), after
        waiting for everything sent to be drawn:
            triangles     started
            pixels        of them, on the surface
            written       of those, the ones that went to the memory; the
                          others were behind something (depth test)
            fetched       blocks of 64 texture words fetched from the memory
            clocks        clocks in which the rasteriser was busy, of
                          CLOCK_HZ a second
            cache_clocks  of those, the clocks spent waiting for texture
                          words to be fetched (or forgotten)
        Each is 32 bits and goes round to 0 after 4,294,967,295: the clocks
        do that in 51 seconds of drawing without a break."""
        self.sync()
        return {name: self.link.read(RAST_COUNTERS + 4 * n) for n, name in enumerate(COUNTERS)}

    def clear_stats(self):
        """Set the counters to 0."""
        self.link.write(RAST_CTRL, CTRL_ZERO)

    def mip(self, on=True, bias=0, level=None):
        """Whether a texture that has its smaller copies is drawn with them:
        each pixel from the copy whose texels are about a pixel large there.
        `bias` moves the choice: 1 is a level smaller (smoother), -0.5 half
        a level larger (sharper, sparkles sooner). `level` instead names the
        copy, 0 for the texture itself, whatever the size on the screen;
        that is for triangles without perspective. (With trilinear() it may
        have a fraction, to a sixteenth: 2.5 is half copy 2, half copy 3.)"""
        self._mip = bias if on else None
        self._level = level if on else None

    def trilinear(self, on=True):
        """Whether a pixel is a mix of two copies of the texture, the two
        nearest to its size on the screen, and not taken from one: no line
        where one copy gives way to the next. For a texture that has its
        smaller copies and is drawn with them (see mip()); a pixel then
        takes the FPGA two clocks, and twice the texels."""
        self._set_mode((MODE_TRILINEAR,), (on,))

    def filter(self, on=True):
        """Whether a pixel takes a mix of the four texels around it (smooth)
        or the one it lies in (blocky when the texture is enlarged)."""
        self._set_mode((MODE_FILTER,), (on,))

    def dither(self, on=True):
        """Whether colours between two of the memory's 16-bit colours are
        drawn as a fine pattern of both. One of the memory's own colours
        (a triangle of one colour, a texel that is not filtered) stays as it
        is."""
        self._set_mode((MODE_DITHER,), (on,))

    def fog(self, on=True, color=None, amounts=None):
        """Whether pixels are drawn in fog: each pixel's colour is moved
        towards the fog's `color` (16 bits), the more the deeper it is.

        `amounts` says how much: 64 numbers, 0 (no fog) to 255 (nothing but
        fog), for the depths 0, 1024, 2048, ... 64512; between two of them
        the FPGA goes evenly from one to the next, and beyond the last it
        stays there. Or a function of the depth (0 to 65535) that gives the
        amount as a fraction, 0 to 1: it is asked at those 64 depths. Colour
        and amounts stay as they are when not given; the FPGA keeps them."""
        if amounts is not None:
            if callable(amounts):
                amounts = [round(255 * min(1.0, max(0.0, amounts(1024 * n)))) for n in range(64)]
            if len(amounts) != 64 or not all(0 <= amount <= 255 for amount in amounts):
                raise ValueError("the fog's amounts are 64 numbers, 0 to 255")
            words = [n << 8 | amount for n, amount in enumerate(amounts)]
            if hasattr(self.link, "write_block"):
                self.link.write_block(RAST_FOG_TABLE, words)
            else:
                for word in words:
                    self.link.write(RAST_FOG_TABLE, word)
        if color is not None:
            self._set(RAST_FOG_COLOR, color)
        self._set_mode((MODE_FOG,), (on,))

    def clear_depth(self):
        """Set the whole depth buffer to "far"."""
        self.link.write(RAST_CTRL, CTRL_CLEAR_DEPTH)

    def triangle(self, a, b, c, color=0xFFFF, colors=None, uvs=None, ws=None):
        """A triangle. Vertices are (x, y, z), see the top of this file.
        `color` is one 16-bit colour for all of it; `colors` instead gives
        (red, green, blue), 0..255 each, for each corner, and the colour
        changes evenly in between. `uvs` gives each corner's place in the
        texture, (u, v) in texels: the triangle then shows the texture, as
        if lit by light of its colour (white, the default, leaves the
        texture as it is). `ws` with `uvs` gives each corner's distance from
        the eye, and the texture is drawn in perspective; without it, as on
        a triangle that faces the viewer. A texture that has its smaller
        copies is drawn with them (see mip())."""
        corners = [(round(x * SUB), round(y * SUB), round(z)) for x, y, z in (a, b, c)]
        if colors is not None:
            colors = [tuple(round(part) for part in colour) for colour in colors]
        if uvs is not None:
            uvs = [tuple(round(part * 256) / 256 for part in uv) for uv in uvs]
        if uvs is None:
            ws = None
        mip = self._mip if uvs is not None and self._tex_levels else None
        if mip is not None and self._mode & MODE_TRILINEAR:
            # The level is worked out for a pixel that takes the nearest copy:
            # half a level is added, and the FPGA rounds down. A mix of the
            # two copies around the right level wants the level as it is.
            mip -= 0.5
        words = triangle_words(*corners, colors, uvs, self.height, ws, self._tex_size, mip,
                               bool(self._mode & MODE_CORNERS), bool(self._mode & MODE_VALUES))
        if words is None:
            return
        if self._by_numbers:
            # Three corners of its own: Q's scale and u and v moved by whole
            # textures are this triangle's, as in the other ways.
            near = [None] * 3
            if ws is not None:
                us, vs, near = near_corners(uvs, ws, self._tex_size)
                uvs = list(zip(us, vs))
            self._keep(self._next, [kept_corner(corners[i], colors[i] if colors is not None else None,
                                                uvs[i] if uvs is not None else None, near[i]) for i in range(3)])
            self.draw(range(self._next, self._next + 3), color=color)
            self._next = (self._next + 3) % KEPT
            return
        if mip is not None and self._level is not None and ws is None:
            # Without perspective the FPGA's level is (this word + 96) / 16:
            # the whole part, and the sixteenths for the mix of two copies.
            words[-1] = (round(16 * self._level) - 96) & M16
        if colors is None:
            self._set(RAST_COLOR, color & M16)
        self._set_mode((MODE_SHADE, MODE_TEXTURE, MODE_PERSP, MODE_MIP),
                       (colors is not None, uvs is not None, ws is not None, mip is not None))
        self.send(words)
        self._drawn = self._drawn or self.morton
        if self._pause:
            self.sync()
            time.sleep(self._pause)

    def slow(self, seconds=0.2):
        """For watching a picture being made, triangle by triangle: after
        each one, wait until the FPGA has drawn it and then for `seconds`.
        0 is full speed again. To see anything of it, draw into the surface
        that is on the screen."""
        self._pause = seconds

    def send(self, words):
        """Send one triangle's parameter words as they are."""
        if hasattr(self.link, "write_block"):
            self.link.write_block(RAST_PARAM, words)
        else:
            for word in words:
                self.link.write(RAST_PARAM, word)
        self.triangles += 1

    def sync(self):
        """Wait until everything sent so far has been drawn."""
        self.link.write(RAST_CTRL, 0)   # a write waits for the drawing before it
        self.link.read(RAST_CTRL)       # and the reply shows that it has been done


# ---- the demo and the on-board check -----------------------------------------
def solid(vertices, faces, uvs=None):
    """A convex solid around the origin: its corners; its triangles, with the
    corners of each in the order that makes the normal point outwards; and
    for each triangle its corners' places in a texture, as fractions of the
    texture's size (by default the texture's lower corners and the middle of
    its top)."""
    def normal(a, b, c):
        u = [b[i] - a[i] for i in range(3)]
        v = [c[i] - a[i] for i in range(3)]
        return (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])

    out, out_uvs = [], []
    for n, (i, j, k) in enumerate(faces):
        a, b, c = vertices[i], vertices[j], vertices[k]
        uv = uvs[n] if uvs else ((0, 1), (1, 1), (0.5, 0))
        outwards = sum(m * (a[at] + b[at] + c[at]) for at, m in enumerate(normal(a, b, c))) > 0
        out.append((i, j, k) if outwards else (i, k, j))
        out_uvs.append(tuple(uv) if outwards else (uv[0], uv[2], uv[1]))
    return vertices, out, out_uvs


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
    square = [(0, 0), (1, 0), (1, 1), (0, 1)]       # each face shows the whole texture
    faces = [t for a, b, c, d in quads for t in ((a, b, c), (a, c, d))]
    return solid(v, faces, [t for _ in quads for t in ((square[0], square[1], square[2]),
                                                       (square[0], square[2], square[3]))])


def octahedron():
    v = [(1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1)]
    return solid(v, neighbours(v))


def icosahedron():
    g = (1 + 5 ** 0.5) / 2
    v = [p for a in (-1, 1) for b in (-g, g) for p in ((0, a, b), (a, b, 0), (b, 0, a))]
    return solid(v, neighbours(v))


def ball(times=1):
    """A ball: an icosahedron with each face cut into four, `times` times
    over, and the new corners pushed out to the ball's surface: 80 faces
    on 42 corners for 1, 320 on 162 for 2. A corner has one place in the
    texture for all its faces (the texture is laid flat across the ball,
    as a slide is shown on it, and is seen mirrored on its back): so a
    corner is the same corner in every face that has it, and a design
    that keeps corners needs each only once."""
    def on_surface(point):
        length = math.hypot(*point)
        return tuple(part / length for part in point)

    vertices, faces, _uvs = icosahedron()
    vertices = [on_surface(v) for v in vertices]
    for _ in range(times):
        between, cut = {}, []

        def middle(i, j):
            if (min(i, j), max(i, j)) not in between:
                between[min(i, j), max(i, j)] = len(vertices)
                vertices.append(on_surface([(a + b) / 2 for a, b in zip(vertices[i], vertices[j])]))
            return between[min(i, j), max(i, j)]

        for i, j, k in faces:
            ij, jk, ki = middle(i, j), middle(j, k), middle(k, i)
            cut += [(i, ij, ki), (ij, j, jk), (ki, jk, k), (ij, jk, ki)]
        faces = cut
    place = lambda m: (0.5 + vertices[m][0] / 2, 0.5 - vertices[m][1] / 2)  # noqa: E731
    return solid(vertices, faces, [tuple(place(m) for m in face) for face in faces])


def texture_crate(size=64):
    """Planks in a frame, with a brace across: rows of 16-bit colours."""
    from gfx import rgb
    rows = []
    for y in range(size):
        row = []
        for x in range(size):
            edge = min(x, y, size - 1 - x, size - 1 - y)
            brace = abs(x - y) < size // 12
            grain = ((x * 7 + (y // (size // 8)) * 13) % 11) - 5          # streaks along each plank
            gap = y % (size // 8) == 0
            if edge < size // 10 or brace:
                level, gap = 150 + 3 * grain, edge in (size // 10 - 1,) or abs(x - y) == size // 12 - 1
            else:
                level = 200 + 4 * grain
            if gap:
                level = 70
            row.append(rgb(min(255, level), min(255, int(level * 0.72)), int(level * 0.42)))
        rows.append(row)
    return rows


def texture_tiles(size=64):
    """Light and dark tiles with thin joints."""
    from gfx import rgb
    rows = []
    for y in range(size):
        row = []
        for x in range(size):
            tile = size // 4
            joint = x % tile == 0 or y % tile == 0
            dark = (x // tile + y // tile) % 2
            speck = ((x * 5 + y * 3) ^ (x * y)) % 7 * 3
            level = 40 if joint else (120 if dark else 235) - speck
            row.append(rgb(level, level, min(255, level + 20)))
        rows.append(row)
    return rows


def texture_stripes(size=64):
    """Slanted bands of two colours, which go on across the texture's sides."""
    from gfx import rgb
    return [[rgb(255, 235, 120) if ((x + y) * 4 // size) % 2 else rgb(230, 60, 40) for x in range(size)]
            for y in range(size)]


def texture_frieze(width=128, height=16):
    """A band of arrowheads that point to the right, eight to the texture's
    width and each of another colour, between two dark lines: a texture
    that is not square (as rows, like the others)."""
    from gfx import rgb
    colours = [(240, 80, 60), (250, 170, 50), (240, 230, 80), (110, 220, 90), (70, 200, 220), (80, 120, 240), (160, 90, 230),
               (230, 90, 180)]
    step = width // len(colours)
    rows = []
    for y in range(height):
        row = []
        for x in range(width):
            lean = abs(y - (height - 1) / 2) * step / height       # how far the arrowhead's edge is back here
            inside = step * 0.15 <= (x % step) + lean < step * 0.7
            edge = y in (0, height - 1)
            row.append(rgb(30, 30, 40) if edge else rgb(*colours[x // step]) if inside else rgb(225, 225, 215))
        rows.append(row)
    return rows


def draw_frieze(r, size, perspective=True, slide=0.0, far=9.5, bottom=2.3, top=3.25):
    """A band across the back of the scene, behind the solids and facing
    the eye, that shows a texture of `size` (width, height) as often as its
    shape asks for, moved along by `slide` texels. Two triangles."""
    half = 1.05 * far * r.width / (2 * FOCAL)
    width, height = size
    texels = 2 * half / (top - bottom) * height                     # across the band, at the texture's own shape
    corners = [(-half, top, far), (half, top, far), (half, bottom, far), (-half, bottom, far)]
    uvs = [(slide, 0), (slide + texels, 0), (slide + texels, height), (slide, height)]
    if r.by_numbers:        # (a kept corner's u is not moved by whole textures for it: that is done here)
        uvs = [(u - slide // width * width, v) for u, v in uvs]
        first = r.free(4)
        r.keep(first, [project(c, r.width, r.height) for c in corners], uvs=uvs, ws=[far] * 4 if perspective else None)
        return r.draw(range(first, first + 4), "fan")
    for i, j, k in ((0, 1, 2), (0, 2, 3)):
        more = {"ws": [far] * 3} if perspective else {}
        r.triangle(*(project(corners[m], r.width, r.height) for m in (i, j, k)), uvs=[uvs[m] for m in (i, j, k)], **more)
    return 2


def rotate(p, ax, ay, az):
    x, y, z = p
    y, z = y * math.cos(ax) - z * math.sin(ax), y * math.sin(ax) + z * math.cos(ax)
    x, z = x * math.cos(ay) + z * math.sin(ay), -x * math.sin(ay) + z * math.cos(ay)
    x, y = x * math.cos(az) - y * math.sin(az), x * math.sin(az) + y * math.cos(az)
    return x, y, z


NEAR, FAR_PLANE, FOCAL = 1.0, 30.0, 260.0   # the camera: at the origin, looking along +z


def distance_at(depth):
    """How far from the eye a pixel of this depth is: what project() does, backwards."""
    return 1 / (1 / NEAR - depth / 65535 * (1 / NEAR - 1 / FAR_PLANE))


def project(p, width=320, height=240):
    """A point in space to (x, y, depth) on the screen. The depth is taken
    from 1/z: that, not z, is what changes evenly across a flat triangle on
    the screen, so stepping it by a constant per pixel is exact."""
    x, y, z = p
    depth = 65535 * (1 / NEAR - 1 / z) / (1 / NEAR - 1 / FAR_PLANE)
    return width / 2 + FOCAL * x / z, height / 2 - FOCAL * y / z, depth


LAMP = (-3.0, 4.0, 1.5)   # a lamp up and to the left, a little in front of the solids


def draw_floor(r, texture, perspective=True, level=-2.6, near=5.2, far=20.0, repeat=4.0, slide=0.0):
    """A floor under the solids: flat, from just below the screen's lower
    edge into the distance, showing the texture (of `texture` texels a side)
    once every `repeat` units. Two triangles; it is what perspective is for.
    It is as wide as the screen shows at each end and no wider (the FPGA
    steps through what is beyond the screen's sides pixel by pixel), so in
    space it is a trapezoid. `slide`: how far the floor has moved towards
    the eye, in units. Returns the number of triangles drawn."""
    half = lambda z: 1.05 * z * r.width / (2 * FOCAL)  # noqa: E731
    corners = [(-half(near), level, near), (half(near), level, near), (half(far), level, far), (-half(far), level, far)]
    uvs = [(x * texture / repeat, -(z + slide % repeat) * texture / repeat) for x, _y, z in corners]
    if r.by_numbers:        # four kept corners, and a fan of their numbers
        first = r.free(4)
        r.keep(first, [project(c, r.width, r.height) for c in corners], uvs=uvs,
               ws=[z for _x, _y, z in corners] if perspective else None)
        return r.draw(range(first, first + 4), "fan")
    for i, j, k in ((0, 1, 2), (0, 2, 3)):
        more = {"ws": [corners[m][2] for m in (i, j, k)]} if perspective else {}
        r.triangle(*(project(corners[m], r.width, r.height) for m in (i, j, k)), uvs=[uvs[m] for m in (i, j, k)], **more)
    return 2


def draw_solid(r, shape, colour, size, centre, angles, smooth=True, round_=False, texture=None, perspective=True):
    """Draw a solid lit by a lamp. Returns the number of triangles drawn.

    The light is worked out at each corner: how much the surface there is
    turned towards the lamp. With `smooth` every triangle gets these three
    colours and the FPGA fills in between; without, one colour for the whole
    triangle, from its middle. For `round_` the surface at a corner is taken
    to point away from the solid's centre, as on a ball, and not as the flat
    face does: the faces' edges then all but disappear.

    `texture`: the size of the texture that is in use, if the solid is
    to show it; the light's colour then multiplies the texture's. With
    `perspective` each corner's distance from the eye goes along, and the
    texture lies on the faces as on a real solid.

    Where triangles go by numbers (Raster.by_numbers), each corner is
    kept once for all the faces that have it with the same colour and
    the same place in the texture. A solid that is `smooth` and `round_`
    and has fewer such corners than faces goes as a classic program gives
    a mesh to its graphics card: all its corners, then all its faces as a
    list of numbers, and the FPGA leaves out the faces on the far side by
    the way they go round. (The PC has then no use for the faces' own
    directions. The number returned is its count of the near side all the
    same, which can differ from the FPGA's by a face seen edge on.) For
    the other solids the PC leaves out the far side itself, and keeps the
    near side's corners only: fewer bytes."""
    from gfx import rgb

    vertices, faces, face_uvs = shape
    turned = [rotate(v, *angles) for v in vertices]
    points = [tuple(size * c + centre[i] for i, c in enumerate(v)) for v in turned]

    def lit(point, normal):
        to_lamp = [LAMP[m] - point[m] for m in range(3)]
        cos = sum(normal[m] * to_lamp[m] for m in range(3)) / (math.hypot(*normal) * math.hypot(*to_lamp) or 1.0)
        level = 0.18 + 0.82 * max(0.0, cos)
        return tuple(min(255, int(part * level)) for part in colour)

    drawn = 0
    shared = r.by_numbers
    mesh = shared and smooth and round_   # all faces may go, for the FPGA to leave out the far side
    listed = []                           # by numbers: each face's three corners as kept, which of the solid's, its colour, away
    clockwise, widest = None, 0.0         # which way round the near side's faces go on the screen
    for (i, j, k), uv in zip(faces, face_uvs):
        a, b, c = points[i], points[j], points[k]
        u = [b[m] - a[m] for m in range(3)]
        v = [c[m] - a[m] for m in range(3)]
        n = (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])
        away = sum(n[m] * a[m] for m in range(3)) >= 0     # faces away from the camera: never seen on a closed solid
        if away and not mesh:
            continue
        corners = [project(q, r.width, r.height) for q in (a, b, c)]
        more = {"uvs": [(s * texture, t * texture) for s, t in uv]} if texture else {}
        if texture and perspective:
            more["ws"] = [a[2], b[2], c[2]]       # the eye looks along z: that is the distance that counts
        if smooth:
            more["colors"] = [lit(q, turned[m] if round_ else n) for q, m in ((a, i), (b, j), (c, k))]
        else:
            middle = [(a[m] + b[m] + c[m]) / 3 for m in range(3)]
            more["color"] = rgb(*lit(middle, n))
        drawn += not away
        if not shared:
            r.triangle(*corners, **more)
            continue
        listed.append(([(corners[at], more["colors"][at] if smooth else None, more["uvs"][at] if texture else None,
                         more["ws"][at] if "ws" in more else None) for at in range(3)], (i, j, k), more.get("color", 0xFFFF), away))
        (x0, y0, _), (x1, y1, _), (x2, y2, _) = corners
        area = (x1 - x0) * (y2 - y0) - (x2 - x0) * (y1 - y0)      # above 0: clockwise on the screen, where y goes down
        if not away and abs(area) > widest:
            clockwise, widest = area > 0, abs(area)

    def numbered(faces):
        """The corners to keep, each once, and each face's three places among them."""
        where, kept, threes = {}, [], []
        for three, which, colour, _away in faces:
            for corner, m in zip(three, which):
                if (m, corner) not in where:
                    where[m, corner] = len(kept)
                    kept.append(corner)
            threes.append(([where[m, corner] for corner, m in zip(three, which)], colour))
        return kept, threes

    if shared and clockwise is not None:
        kept, threes = numbered(listed)
        # A mesh goes whole if that is fewer corners than faces: its corners are shared then.
        whole = mesh and len(kept) < len(listed)
        if mesh and not whole:
            kept, threes = numbered([face for face in listed if not face[3]])
        first = r.free(len(kept))
        r.keep(first, [point for point, _colour, _uv, _w in kept],
               colors=[colour for _point, colour, _uv, _w in kept] if smooth else None,
               uvs=[uv for _point, _colour, uv, _w in kept] if texture else None,
               ws=[w for _point, _colour, _uv, w in kept] if texture and perspective else None)
        if smooth:      # one list; of a whole mesh's faces, those of the far side go round the other way
            r.draw([first + place for three, _colour in threes for place in three],
                   leave_out=("anticlockwise" if clockwise else "clockwise") if whole else None)
        else:           # a colour for each face: each a list of its own
            for three, colour in threes:
                r.draw([first + place for place in three], color=colour)
    return drawn


def draw_live(r, texture, tick):
    """A small picture that moves, drawn into a texture: a turning triangle
    in three colours on a ground that goes from dark blue to violet; then
    the texture's smaller copies. The depth buffer is left alone."""
    size, was = sides(texture.size)[0], r._mode
    r.target(texture)
    r.depth(test=False, write=False)
    r.fog(False)
    r.triangle((0, 0, 0), (size, 0, 0), (0, size, 0), colors=[(10, 20, 70), (60, 20, 90), (20, 40, 110)])
    r.triangle((size, 0, 0), (size, size, 0), (0, size, 0), colors=[(60, 20, 90), (110, 40, 120), (20, 40, 110)])
    turn = tick * 0.05
    corners = [(size / 2 + 0.45 * size * math.cos(turn + k * 2.0944), size / 2 + 0.45 * size * math.sin(turn + k * 2.0944), 0)
               for k in range(3)]
    r.triangle(*corners, colors=[(255, 70, 40), (70, 255, 90), (70, 130, 255)])
    r.make_levels(texture)
    r.depth(test=bool(was & MODE_DEPTH_TEST), write=bool(was & MODE_DEPTH_WRITE))
    r.fog(bool(was & MODE_FOG))


def demo(link, frames, solids=2, smooth=True, textured=True, filtered=True, perspective=True, floor=True, mip=True,
         floor_bias=-1.0, slow=None, live=False, fog=True, trilinear=True, frieze=True, way=None, ball_cuts=0):
    """Solids turning through each other over a tiled floor that slides
    past below. The PC turns
    the corners, works out the light at each and sends triangles; the FPGA
    fills them, and which pixel of which triangle is in front it decides
    pixel by pixel, by the depth buffer. Two pages are drawn in turn and
    shown when complete. The textures are put into the memory behind the two
    pages once, and the FPGA takes the one each solid needs from there.
    Without `perspective` the textures are filled in evenly across the
    screen: the floor's tiles then bend along the line where its two
    triangles meet, and swim as nothing on a real floor does. Without `mip`
    every pixel is drawn from the texture at its full size: the far part of
    the floor, where a pixel covers several texels, then sparkles.

    `floor_bias` moves the floor's choice of level (see Raster.mip). The
    floor is seen at a flat angle: far away a pixel covers many texels from
    front to back but few from side to side, the level goes by the many,
    and the tiles' joints that run away from the eye are blurred more than
    they need be. A level sharper (-1) keeps them, and the far end still
    does not sparkle; 0 is the rule as it stands.

    The serial line carries about 4900 bytes in a sixtieth of a second, and
    a shaded, textured triangle in perspective with levels is 129. Three
    solids and the floor are 2900 at most, and every frame is on the screen
    a sixtieth after the one before.

    `slow`, in seconds, is for looking at how a frame is made: the page on
    the screen is the one drawn into, with no second page and no swapping,
    and after each triangle there is a pause of that long (and five times
    that over the finished frame). The first thing seen of each frame is the
    cleared page. Each frame is one sixtieth of a second on from the one
    before, however long it took.

    With `live` the first solid shows no picture from the PC but one that
    the FPGA draws anew before every frame, into a texture (draw_live): a
    surface in a texture's order, its smaller copies drawn from it, and the
    FPGA told each time that a texture has changed.

    With `fog` everything fades into the sky's colour from 7.5 units away
    to 20, where the floor ends: its far edge is then no edge.

    With `trilinear` every pixel is a mix of the two copies of its texture
    that are nearest to its size. Without, the floor has lines across it
    where one copy gives way to the next and it gets blurrier at once; they
    move with the floor's bias, and are easiest to see with --floor-bias 0.

    With `ball_cuts` the third solid is a ball of 80 faces (1) or 320 (2) and
    not one of 20: a mesh whose corners are each in five or six faces.
    Sent as corners kept in the FPGA and their numbers, a corner goes
    once (docs/corners-kept.md); the other ways send it with every face,
    and are then too many bytes for a frame every sixtieth."""
    from gfx import FRAMES, Gfx, rgb

    W, H = 320, 240
    pages = [0, W * H]
    g, r = Gfx(link, pages[0], W, H), Raster(link, pages[0], W, H)
    way = way or way_of(link)                    # None: the last that the design has
    r.send_as(way)
    r.dither(smooth or textured)
    r.filter(filtered)
    sky = rgb(16, 24, 56)
    r.fog(fog, sky, lambda depth: (distance_at(depth) - 7.5) / (20 - 7.5))
    r.trilinear(trilinear and mip)
    TEX = 64
    shapes = [
        # shape, colour of its light, size, where, turns per frame about x, y, z, round, texture
        (cube(), (255, 250, 240) if textured else (240, 130, 45), 1.25, (0.0, 0.0, 6.5), (0.011, 0.017, 0.005),
         False, texture_crate(TEX)),
        (octahedron(), (255, 255, 255) if textured else (70, 180, 240), 2.2, (0.0, 0.0, 6.5), (-0.013, 0.008, 0.019),
         False, texture_tiles(TEX)),
        (ball(ball_cuts) if ball_cuts else icosahedron(), (255, 255, 255) if textured else (130, 230, 100), 0.55, None,
         (0.03, 0.02, 0.01), True, texture_stripes(TEX)),
    ][:solids]
    # The textures, each with its smaller copies, one after the other behind
    # the two pages: so placed they do not get in each other's way in the FPGA.
    textures = Textures(r, 2 * W * H)
    if textured:
        placed = [textures.add(shape[-1]) for shape in shapes]
        floor_texture = textures.add(texture_tiles(TEX))
        frieze_texture = textures.add(texture_frieze()) if frieze else None     # 128 x 16: not square
        live_texture = textures.room(TEX) if live else None

    if slow:
        g.show(pages[0])
        r.slow(slow)
    first_frame = link.read(FRAMES)
    # The FPGA's counters, read every 17 seconds and added up here: they are
    # 32 bits, and the clocks would go round after 51 seconds of drawing
    # without a break. (Not more often: the reading is seven questions to
    # the board, about 7 ms, and the frame it falls into is late for that.)
    counted, last = dict.fromkeys(COUNTERS, 0), dict.fromkeys(COUNTERS, 0)

    def count():
        now = r.stats()
        for name in COUNTERS:
            counted[name] += (now[name] - last[name]) & M32
        last.update(now)

    r.clear_stats()
    on_the_line = link.sent if isinstance(getattr(link, "sent", None), int) else None     # bytes, if the link counts them
    started = time.perf_counter()
    back, drawn, triangles = 0, 0, 0
    try:
        while frames is None or drawn < frames:
            # Where everything is goes by the clock, in sixtieths of a second,
            # and not by the number of frames drawn: a frame that takes two
            # sixtieths then shows things two steps on, and nothing slows down.
            tick = drawn if slow else (time.perf_counter() - started) * 60
            if textured and live:
                draw_live(r, live_texture, tick)
            g.target(pages[back])
            r.target(pages[back], W, H)
            g.clear(sky)
            r.clear_depth()
            if slow:
                g.sync()
                time.sleep(slow)
            for n, (shape, colour, size, centre, turn, round_, _texels) in enumerate(shapes):
                if centre is None:    # the small one goes round and through the others
                    centre = (2.6 * math.cos(tick * 0.02), 0.8 * math.sin(tick * 0.031),
                              6.5 + 2.6 * math.sin(tick * 0.02))
                if textured:
                    r.texture((live_texture if live and n == 0 else placed[n])._replace(levels=mip))
                triangles += draw_solid(r, shape, colour, size, centre, tuple(tick * t for t in turn),
                                        smooth, round_, TEX if textured else None, perspective)
            if textured and floor:
                r.texture(floor_texture._replace(levels=mip))
                r.mip(bias=floor_bias)
                triangles += draw_floor(r, TEX, perspective, slide=tick * 0.02)
                r.mip()
            if textured and frieze:
                r.texture(frieze_texture._replace(levels=mip))
                triangles += draw_frieze(r, frieze_texture.size, perspective, slide=tick * 0.4)
            drawn += 1
            if drawn % 1024 == 0:
                count()
            if slow:
                time.sleep(5 * slow)
                continue
            g.show(pages[back])
            g.next_frame()
            back ^= 1
    except KeyboardInterrupt:
        pass
    seconds = time.perf_counter() - started
    shown = (link.read(FRAMES) - first_frame) & 0xFFFFFFFF
    print(f"{drawn} frames drawn in {seconds:.1f} s ({drawn / seconds:.1f} a second), {triangles / max(drawn, 1):.1f} "
          f"triangles a frame, sent as {SENT_AS[way]}"
          + (f", {(link.sent - on_the_line) / max(drawn, 1):.0f} bytes a frame" if on_the_line is not None else "")
          + f"; the display showed {shown} frames meanwhile")
    count()
    print(stats_text(counted, max(drawn, 1), seconds))
    return 0


def stats_text(counted, frames, seconds):
    """What the FPGA's counters say about `frames` frames drawn in `seconds`."""
    per = {name: value / frames for name, value in counted.items()}
    lines = [
        f"the FPGA, a frame: {per['triangles']:.1f} triangles, {per['pixels']:.0f} pixels of which "
        f"{per['written']:.0f} written ({100 * counted['written'] / max(counted['pixels'], 1):.0f}%; the rest were behind)",
        f"  busy {per['clocks'] / CLOCK_HZ * 1000:.2f} ms a frame, {100 * counted['clocks'] / (seconds * CLOCK_HZ):.1f}% "
        f"of the time; {counted['clocks'] / max(counted['pixels'], 1):.2f} clocks a pixel, all told",
        f"  textures: {per['fetched']:.1f} blocks fetched a frame, {per['cache_clocks'] / CLOCK_HZ * 1000:.2f} ms a frame "
        f"waiting for them ({100 * counted['cache_clocks'] / max(counted['clocks'], 1):.0f}% of the busy time)",
    ]
    return "\n".join(lines)


def check(link, rounds, seed=1, screen=False, slow=None, way=None):
    """Random triangles, and rectangles between them, on the board and on the
    reference models, in a part of the memory that is not on screen; then the
    board's memory is read back and compared with the models'.

    With `screen` the drawing is where it can be watched: every round's
    surface is the page on the screen, cleared to a dark grey first (off
    screen it has a random size and place, and random words to start with).
    `slow` is a pause in seconds after each triangle, as in the demo, and
    five times that over the finished round; the comparison is the same.
    `way`: how triangles are sent, one of WAYS; None is the last that the
    design has."""
    import random

    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "sim" / "models"))
    import blit_model
    import gfx
    import raster_model

    way = way or way_of(link)

    class Both:
        """Register writes go to the board and to the models, and memory
        writes to the board's memory and the models'."""
        def __init__(self, mem, *units):
            self.mem, self.units = mem, units

        def mem_write(self, addr, words):
            link.mem_write(addr, words)
            self.mem.update(enumerate(words, addr))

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
        morton = not screen and rng.random() < 0.3    # a surface in a texture's order: sides that are powers of two
        if screen:
            (width, height), base = link.fb_size(), 0
            texture_at = 2 * width * height       # behind the two pages that the demos use
            mem = {}
        else:
            width, height = rng.randint(8, 250), rng.randint(8, 150)
            if morton:
                width = rng.choice([8, 16, 32, 64, 128])
                height = width if rng.random() < 0.4 else rng.choice([1, 2, 8, 16, 32, 64, 128])
            base = rng.randrange(0x100000, 0xF00000)
            texture_at = (base - 0x18000) & -TEX_BLOCK
            mem = dict(enumerate([rng.getrandbits(16) for _ in range(width * height)], base))
            link.mem_write(base, [mem[base + i] for i in range(width * height)])
        # A texture of 256 x 256 random words (the largest there is: more
        # blocks than the FPGA keeps, so its own blocks push each other
        # out), below the surface when that is off screen, and as many
        # random words after it as its smaller copies take; a smaller
        # texture, or one of another shape, is the first words of that, and
        # so are its copies.
        texture_len = 256 * 256 * 4 // 3 + 1
        mem.update(enumerate([rng.getrandbits(16) for _ in range(texture_len)], texture_at))
        link.mem_write(texture_at, [mem[texture_at + i] for i in range(texture_len)])

        both = Both(mem, (gfx.BLT, blit_model.BlitModel(mem)), (RAST, raster_model.RasterModel(mem)))
        g, r = gfx.Gfx(both, base, width, height), Raster(both, base, width, height)
        r.send_as(way)
        r.target(base, width, height, morton=morton)
        if screen:
            g.clear(gfx.rgb(24, 24, 32))          # on the board and in the model: every word is known
            g.show(base)
        r.slow(slow or 0)
        r.textures_changed()                      # new words where the texture is
        r.fog(False, 0, [min(255, 5 * n) for n in range(64)])   # the board keeps its fog table: the model's the same
        r.clear_depth()
        r.texture(texture_at, 64)
        for _ in range(120):
            kind = rng.random()
            if kind < 0.06:
                across = rng.choice([1, 2, 4, 8, 16, 32, 64, 128, 256])
                down = across if rng.random() < 0.4 else rng.choice([1, 2, 4, 8, 16, 32, 64, 128, 256])
                r.texture(texture_at, (across, down), filter=rng.random() < 0.5, levels=rng.random() < 0.7)
                r.mip(rng.random() < 0.9, bias=rng.choice([0, 0, 0, -1, 1.5]))
                r.trilinear(rng.random() < 0.5)
            elif kind < 0.08:
                r.depth(test=rng.random() < 0.7, write=rng.random() < 0.7)
            elif kind < 0.16:   # a rectangle between the triangles: the two units take turns
                g.fill(rng.randint(-9, width), rng.randint(-9, height), rng.randint(1, width), rng.randint(1, height),
                       rng.getrandbits(16))
            elif kind < 0.19:
                r.clear_depth()
            elif kind < 0.24:
                r.dither(rng.random() < 0.5)
            elif kind < 0.28:
                r.fog(rng.random() < 0.7, rng.getrandbits(16),
                      [rng.getrandbits(8) for _ in range(64)] if rng.random() < 0.3 else None)
            elif way == "kept" and rng.random() < 0.25:
                # Corners that triangles share: kept once, with any of
                # colours, places in the texture and distances, and drawn
                # as a list, a strip or a fan of their numbers, any numbers;
                # some with one way round left out.
                count = rng.randint(3, 12)
                first = r.free(count)
                has = rng.randrange(8)
                r.keep(first, [(rng.uniform(-width / 4, 1.25 * width), rng.uniform(-height / 4, 1.25 * height),
                                rng.randrange(65536)) for _ in range(count)],
                       colors=[[rng.randrange(256) for _ in range(3)] for _ in range(count)] if has & 1 else None,
                       uvs=[(rng.uniform(-100, 100), rng.uniform(-100, 100)) for _ in range(count)] if has & 2 else None,
                       ws=[rng.uniform(1.0, 8.0) for _ in range(count)] if has & 4 else None)
                r.draw([first + rng.randrange(count) for _ in range(rng.randint(3, 14))], rng.choice(["list", "strip", "fan"]),
                       rng.choice([None, None, "clockwise", "anticlockwise"]), color=rng.getrandbits(16))
            else:
                spread = rng.choice([1.0, 1.0, 3.0])   # some reach far outside the surface
                tri = [(rng.uniform(-spread * width / 2, (1 + spread / 2) * width),
                        rng.uniform(-spread * height / 2, (1 + spread / 2) * height),
                        rng.choice([0, 65535, rng.randrange(65536)])) for _ in range(3)]
                more = {}
                if rng.random() < 0.5:
                    reach = rng.choice([100, 100, 1500])     # the last: drawn small, from the smaller copies
                    more["uvs"] = [(rng.uniform(-reach, reach), rng.uniform(-reach, reach)) for _ in range(3)]
                    if rng.random() < 0.6:     # in perspective: corners near and far
                        far = rng.choice([1.0, 1.3, 8.0, 300.0])
                        more["ws"] = [rng.uniform(1.0, far) for _ in range(3)]
                if rng.random() < 0.5:
                    more["color"] = rng.getrandbits(16)
                else:
                    more["colors"] = [[rng.choice([0, 255, rng.randrange(256)]) for _ in range(3)] for _ in range(3)]
                r.triangle(*tri, **more)
        if slow:
            r.sync()
            time.sleep(5 * slow)
        got = link.mem_read(base, width * height)   # waits for the drawing by itself
        wrong = [i for i in range(width * height) if got[i] != mem[base + i]]
        failures += bool(wrong)
        detail = ""
        if wrong:
            i = wrong[0]
            detail = (f": {len(wrong)} pixels differ, first at {i % width}, {i // width}: "
                      f"board 0x{got[i]:04x}, model 0x{mem[base + i]:04x}")
        order = ", in a texture's order" if morton else ""
        print(f"round {n + 1}: {width}x{height} at 0x{base:06x}{order}, {r.triangles} triangles  "
              f"{'FAIL' + detail if wrong else 'ok'}")

    # Textures that are drawn: triangles into one; that one and a given one
    # into a second; the smaller copies of both; and both on a surface.
    at, width, height = 0x180000, 100, 80
    mem = {}
    both = Both(mem, (RAST, raster_model.RasterModel(mem)))
    r = Raster(both, at, width, height)
    r.send_as(way)
    textures = Textures(r, at + width * height)
    given, drawn = textures.room(32), [textures.room(64), textures.room(32), textures.room((64, 16)), textures.room((4, 32))]
    both.mem_write(at, [rng.getrandbits(16) for _ in range(textures.next - at)])   # every word is known
    both.mem_write(given.base, texture_words([[rng.getrandbits(16) for _ in range(32)] for _ in range(32)]))
    r.textures_changed()
    r.clear_depth()
    r.target(drawn[0])
    r.dither()
    for _ in range(8):
        r.triangle(*[(rng.uniform(-8, 72), rng.uniform(-8, 72), rng.randrange(65536)) for _ in range(3)],
                   colors=[[rng.randrange(256) for _ in range(3)] for _ in range(3)])
    r.make_levels(drawn[0])
    r.clear_depth()
    r.target(drawn[1])
    for texture in (drawn[0], given):
        r.texture(texture, filter=True)
        r.triangle(*[(rng.uniform(-8, 40), rng.uniform(-8, 40), rng.randrange(65536)) for _ in range(3)],
                   uvs=[(rng.uniform(-90, 90), rng.uniform(-90, 90)) for _ in range(3)], ws=[1, 2.5, 4])
    r.make_levels(drawn[1])
    for texture in drawn[2:]:                      # two that are not square
        across, down = texture.size
        r.clear_depth()
        r.target(texture)
        r.texture(given, filter=True)
        for _ in range(3):
            r.triangle(*[(rng.uniform(-4, across + 4), rng.uniform(-4, down + 4), rng.randrange(65536)) for _ in range(3)],
                       uvs=[(rng.uniform(-90, 90), rng.uniform(-90, 90)) for _ in range(3)],
                       colors=[[rng.randrange(256) for _ in range(3)] for _ in range(3)])
        r.make_levels(texture)
    r.target(at, width, height)
    r.clear_depth()
    for _ in range(40):
        r.texture(rng.choice(drawn + [given]), filter=rng.random() < 0.7)
        r.mip(rng.random() < 0.8)
        more = {"ws": [rng.uniform(1, 9) for _ in range(3)]} if rng.random() < 0.5 else {}
        r.triangle(*[(rng.uniform(-20, 120), rng.uniform(-20, 100), rng.randrange(65536)) for _ in range(3)],
                   uvs=[(rng.uniform(-200, 200), rng.uniform(-200, 200)) for _ in range(3)], **more)
    got = link.mem_read(at, textures.next - at)
    wrong = [i for i in range(textures.next - at) if got[i] != mem[at + i]]
    failures += bool(wrong)
    detail = f": {len(wrong)} words differ, first at 0x{at + wrong[0]:06x}" if wrong else ""
    print(f"drawn textures: 64x64, 32x32, 64x16 and 4x32 with their copies, on {width}x{height}, {r.triangles} triangles, "
          f"{r.fetches()} blocks fetched since the last change  {'FAIL' + detail if wrong else 'ok'}")
    print(("FAILED" if failures else "all ok") + f" (triangles sent as {SENT_AS[way]})")
    return 1 if failures else 0


def main():
    import argparse

    from hostlink import BAUD, HostLink

    parser = argparse.ArgumentParser(description="Draw triangles with the FPGA's rasteriser.")
    parser.add_argument("--port", default="/dev/ttyUSB0")
    parser.add_argument("--baud", type=int, default=BAUD, help="as the bitstream was built: UART_BAUD in the Makefile")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("demo", help="solids turning through each other; Ctrl-C stops it")
    p.add_argument("--frames", type=int, default=None, help="stop after this many (default: run on)")
    p.add_argument("--solids", type=int, default=2, choices=[1, 2, 3])
    p.add_argument("--slow", type=float, nargs="?", const=0.2, default=None, metavar="SECONDS",
                   help="for looking at how a frame is made: draw into the page on the screen, "
                        "with a pause after each triangle (0.2 s if not given)")
    p.add_argument("--flat", action="store_true", help="one colour per triangle")
    p.add_argument("--plain", action="store_true", help="no textures")
    p.add_argument("--blocky", action="store_true", help="textures without filtering")
    p.add_argument("--affine", action="store_true", help="textures without perspective")
    p.add_argument("--no-mip", action="store_true", help="textures at full size only: far away they sparkle")
    p.add_argument("--floor-bias", type=float, default=-1.0, metavar="LEVELS",
                   help="added to the floor's MIP level: 0 is the rule, smoother; default -1, sharper")
    p.add_argument("--no-floor", action="store_true", help="the solids only")
    p.add_argument("--no-fog", action="store_true", help="no fog: the floor ends at a hard edge")
    p.add_argument("--no-trilinear", action="store_true",
                   help="each pixel from one copy of its texture: lines across the floor where the copy changes")
    p.add_argument("--live", action="store_true",
                   help="the first solid shows a picture that the FPGA draws anew for every frame, into a texture")
    p.add_argument("--no-frieze", action="store_true", help="without the band at the back (a texture of 128 x 16)")
    p.add_argument("--ball", type=int, nargs="?", const=1, default=0, choices=[0, 1, 2],
                   help="the third solid is a ball of 80 faces (2: of 320), whose corners are shared: for --way kept")
    p.add_argument("--way", choices=WAYS, default=None,
                   help="how a triangle is sent: its rows and edges and steps, worked out here; its corners; its "
                        "corners with each value as it is there; or corners kept in the FPGA, and their numbers "
                        "(default: the last of these that the design has)")
    p.add_argument("--edges", action="store_const", dest="way", const="edges", help="the same as --way edges")
    p = sub.add_parser("check", help="random triangles off screen, compared with the reference model")
    p.add_argument("--way", choices=WAYS, default=None,
                   help="how a triangle is sent: its rows and edges and steps, worked out here; its corners; its "
                        "corners with each value as it is there; or corners kept in the FPGA, and their numbers "
                        "(default: the last of these that the design has)")
    p.add_argument("--edges", action="store_const", dest="way", const="edges", help="the same as --way edges")
    p.add_argument("--rounds", type=int, default=5)
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--screen", action="store_true", help="draw on the screen, to be watched, and compare all the same")
    p.add_argument("--slow", type=float, nargs="?", const=0.2, default=None, metavar="SECONDS",
                   help="a pause after each triangle (0.2 s if not given): for --screen")
    args = parser.parse_args()

    with HostLink(args.port, args.baud) as link:
        if args.command == "demo":
            return demo(link, args.frames, args.solids, not args.flat, not args.plain, not args.blocky,
                        not args.affine, not args.no_floor, not args.no_mip, args.floor_bias, args.slow, args.live,
                        not args.no_fog, not args.no_trilinear, not args.no_frieze, args.way, args.ball)
        return check(link, args.rounds, args.seed, args.screen, args.slow, args.way)


if __name__ == "__main__":
    sys.exit(main())
