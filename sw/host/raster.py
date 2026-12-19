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

Values across a triangle
------------------------
Depth, colour and the place in the texture are given at the corners; in
between they lie on a plane through the three (class Plane). The FPGA needs
the plane's slope per pixel and per row, and its value at the first pixel.
These are rounded to 16.16 fixed point; over a whole triangle the rounding
adds up to far less than one step of an 8-bit colour or a 16-bit depth, and
to less than a tenth of a texel.

Textures
--------
A texture is a square picture, 1 to 256 pixels a side (a power of two), of
16-bit colours like the framebuffer's, anywhere in the FPGA's memory: put
there with link.mem_write, at an address that is a multiple of 64, as
texture_words gives it: not row after row but square within square ("Morton
order"), so that 64 words in a row are an 8 x 8 square of it.
Raster.texture(address, size) makes it the one triangles are drawn with. That
costs nothing: the FPGA fetches the squares a triangle needs when it needs
them, and keeps them (of all textures together, 32,768 texels). So after
writing texture words that it may have, tell it: textures_changed(). uvs
gives each corner its place in the texture, in texels; places beyond the
texture repeat it.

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

From the shell (after `source scripts/env.sh`), on the board:

    python sw/host/raster.py demo          # solids turning over a tiled floor
    python sw/host/raster.py demo --affine # the same without perspective: see the textures bend
    python sw/host/raster.py demo --no-mip # the same without smaller copies: see the far floor sparkle
    python sw/host/raster.py demo --slow   # a frame being made, triangle by triangle, on the screen
    python sw/host/raster.py check         # random triangles, compared with the model
    python sw/host/raster.py check --screen --slow   # the same where it can be watched
"""

import math
import sys
import time
from fractions import Fraction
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

CTRL_CLEAR_DEPTH = 1
CTRL_FLUSH_TEX = 2
TEX_BLOCK = 64       # the FPGA fetches a texture 64 words at a time; a texture's address is a multiple
MODE_DEPTH_TEST = 1
MODE_DEPTH_WRITE = 2
MODE_SHADE = 4
MODE_DITHER = 8
MODE_TEXTURE = 16
MODE_FILTER = 32
MODE_PERSP = 64
MODE_MIP = 128
TEX_LEVELS = 16      # RAST_TEX_SIZE: the texture's smaller copies follow it in the memory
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


def to_fixed(value):
    """A value or a step as 16.16 fixed point, rounded to nearest."""
    return math.floor(value * 65536 + Fraction(1, 2))


class Plane:
    """A value given at a triangle's three corners, and in between on the
    plane through them. Corners are (x, y, ...) in sub-pixels."""

    def __init__(self, a, b, c, values):
        area2 = (b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1])
        va, vb, vc = values
        self.per_x = Fraction((vb - va) * (c[1] - a[1]) - (vc - va) * (b[1] - a[1]), area2)   # per sub-pixel
        self.per_y = Fraction((vc - va) * (b[0] - a[0]) - (vb - va) * (c[0] - a[0]), area2)
        self.corner, self.value = a, va

    def at(self, x, row):
        """The exact value at the centre of a pixel."""
        return (self.value + self.per_x * (SUB * x + HALF - self.corner[0])
                + self.per_y * (SUB * row + HALF - self.corner[1]))

    def words(self, x, row, step, bias=Fraction(1, 2)):
        """The six parameter words: the value at pixel x of `row`, what is
        added per row when the long edge moves `step` pixels, and what is
        added per pixel.

        `bias` is added to the value. Half a unit, for a value of which the
        FPGA uses the whole part: cutting the fraction off then rounds to
        nearest, and the small errors of the rounded steps can never take a
        value of 0 below 0, where it would wrap around to the largest value
        there is."""
        per_px = to_fixed(self.per_x * SUB)
        per_row = to_fixed(self.per_y * SUB) + step * per_px
        start = to_fixed(self.at(x, row) + bias)
        return [word for value in (start, per_row, per_px) for word in (value & M16, (value >> 16) & M16)]


def around_zero(values, period):
    """The three values moved by one whole multiple of `period`, so that the
    middle of their range is within half a period of 0."""
    middle = (min(values) + max(values)) / 2
    shift = period * math.floor(middle / period + Fraction(1, 2))
    return [value - shift for value in values]


def perspective_values(uvs, ws, wrap=None):
    """What the FPGA steps across a triangle drawn in perspective: S, T and
    Q at the three corners, as the values whose 16.16 fixed point form is
    sent. `uvs` are the corners' (u, v) in texels and `ws` their distances
    from the eye; `wrap` is the texture's size, if u and v may be moved by
    multiples of it."""
    ws = [Fraction(w) for w in ws]
    if min(ws) <= 0:
        raise ValueError(f"distances {ws} must be above 0: cut the triangle off in front of the eye")
    if max(ws) > MAX_W_RATIO * min(ws):
        raise ValueError(f"distances {ws} are too far apart")
    us, vs = [uv[0] for uv in uvs], [uv[1] for uv in uvs]
    if wrap:
        us, vs = around_zero(us, wrap), around_zero(vs, wrap)
    if max(abs(part) for part in us + vs) > MAX_UV_PERSP:
        raise ValueError(f"texture coordinates {uvs} are out of range")
    # Q as whole numbers, 2**31 at the nearest corner; then as 16.16 values.
    qs = [Fraction(round(Q_NEAR * min(ws) / w), 65536) for w in ws]
    return ([u * q / 4096 for u, q in zip(us, qs)], [v * q / 4096 for v, q in zip(vs, qs)], qs)


def mip_base(a, b, c, stepped, bias=0):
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
    to the nearest level, so half a level is added: the FPGA rounds down."""
    if len(stepped[0]) == 2:                 # no perspective: the FPGA's Q is the same everywhere
        stepped = [(u, v, Fraction(Q_ONE, 65536)) for u, v in stepped]
    planes = [Plane(a, b, c, values) for values in zip(*stepped)]
    s, t, q = (Fraction(sum(values), 3) for values in zip(*stepped))     # at the middle
    most = 0.0
    for way in ("per_x", "per_y"):
        s_step, t_step, q_step = (Fraction(getattr(plane, way)) * SUB for plane in planes)
        # u is 4096 * S / Q; how it changes with S and Q changing together.
        # (In fractions, so that a texture that does not move comes out as 0
        # exactly and not as what is left of two floats that should be equal.)
        u_step, v_step = s_step - s / q * q_step, t_step - t / q * q_step
        most = max(most, math.hypot(u_step, v_step) * 4096 / q)
    if most == 0:
        return 0x8000                        # one texel all over: the lowest number there is, level 0
    # (Half the error of the FPGA's log2 is taken off, so that it is out
    # evenly both ways.)
    level = math.log2(most) + bias + 0.5 - LOG_ERROR
    word = round(16 * level - 32 * (31 - math.log2(q * 65536)))
    return min(max(word, -32768), 32767) & M16


def morton(u, v):
    """The place of texel u, v in a picture as the FPGA wants it in the
    memory: the bits of u and v in turn, u's lowest bit lowest. Every 4, 16,
    64 ... words in a row are then a square of the picture."""
    at = 0
    for bit in range(12):
        at |= ((u >> bit) & 1) << (2 * bit) | ((v >> bit) & 1) << (2 * bit + 1)
    return at


def texture_words(rows, size=None, levels=True):
    """A texture's words as the FPGA wants them in the memory, to be written
    at an address that is a multiple of 64: the picture in Morton order (see
    morton), followed, with `levels`, by its smaller copies, each in that
    order too: half the size, a quarter, ... down to one texel, as
    Raster.texture takes them with levels=True. `rows` are rows of 16-bit
    colours, or all the words in one list, row after row, with `size`. A
    texel of a smaller copy is the mean of the four it covers, worked out
    with fractions and rounded for each level alone, so the rounding does
    not add up from level to level."""
    words = [word for row in rows for word in row] if size is None else list(rows)
    size = len(rows) if size is None else size
    if size & (size - 1) or len(words) != size * size:
        raise ValueError("a texture is square, and 1, 2, 4, ... texels a side")
    def in_order(picture, side):
        out = [0] * (side * side)
        for v in range(side):
            for u in range(side):
                out[morton(u, v)] = picture[v * side + u]
        return out

    level = [((word >> 11) / 31, ((word >> 5) & 63) / 63, (word & 31) / 31) for word in words]
    out = in_order(words, size)
    while levels and size > 1:
        half = size // 2
        level = [tuple(sum(level[(2 * y + dy) * size + 2 * x + dx][part] for dy in (0, 1) for dx in (0, 1)) / 4
                       for part in range(3))
                 for y in range(half) for x in range(half)]
        out += in_order([round(r * 31) << 11 | round(g * 63) << 5 | round(b * 31) for r, g, b in level], half)
        size = half
    return out


def triangle_words(a, b, c, colors=None, uvs=None, height=1024, ws=None, wrap=None, mip=None):
    """The parameter words for a triangle, or None if it has no pixels.
    Vertices are (x, y, z) with x and y in sub-pixels; `colors` are three
    (red, green, blue), 0..255 each, for a colour per corner; `uvs` are three
    (u, v) in texels, for a textured triangle; `ws` with them are the three
    distances from the eye, for perspective (`wrap`: see perspective_values);
    `mip` with them is a number for a triangle drawn with the texture's
    smaller copies, 0 normally (the `bias` of mip_base).
    Rows outside 0..height-1 are left out here; the FPGA leaves out what is
    beyond the left and right."""
    for v in (a, b, c):
        if not (abs(v[0]) <= MAX_COORD and abs(v[1]) <= MAX_COORD and 0 <= v[2] <= 65535):
            raise ValueError(f"vertex {v} is out of range")
    if colors and not all(0 <= part <= 255 for colour in colors for part in colour):
        raise ValueError(f"colours {colors} are out of range")
    if uvs and not all(abs(part) <= MAX_UV for uv in uvs for part in uv):
        raise ValueError(f"texture coordinates {uvs} are out of range")

    # With perspective, S, T and Q take the place of u and v.
    if uvs and ws:
        uvs = list(zip(*perspective_values(uvs, ws, wrap)))

    # Each corner with everything that is given at it, sorted from top to bottom.
    corners = [(tuple(v), tuple(colors[i]) if colors else (), tuple(uvs[i]) if uvs else ())
               for i, v in enumerate((a, b, c))]
    (a, colour_a, uv_a), (b, colour_b, uv_b), (c, colour_c, uv_c) = sorted(corners, key=lambda v: (v[0][1], v[0][0]))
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
        words.append(mip_base(a, b, c, (uv_a, uv_b, uv_c), mip))
    return words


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
        self._pause = 0      # seconds to wait after each triangle, see slow()
        self.triangles = 0   # sent so far (those with no pixels are not sent)
        self.width, self.height = width, height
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
        self._set_mode((MODE_DEPTH_TEST, MODE_DEPTH_WRITE), (test, write))

    def texture(self, base, size, filter=None, levels=False):
        """Draw textured triangles with the square picture of `size` x `size`
        words at memory address `base`, a multiple of 64, where it is as
        texture_words makes it. `filter`: see filter(). `levels`: its
        smaller copies follow it there, and triangles are drawn with them:
        see mip(). Going from one texture to another costs nothing."""
        if size & (size - 1) or not 1 <= size <= 256:
            raise ValueError("a texture is 1, 2, 4, ... 256 texels a side")
        if base % TEX_BLOCK:
            raise ValueError(f"a texture's address is a multiple of {TEX_BLOCK}")
        self._set(RAST_TEX_BASE, base)
        self._tex_size, self._tex_levels = size, bool(levels)
        self._set(RAST_TEX_SIZE, size.bit_length() - 1 | (TEX_LEVELS if levels else 0))
        if filter is not None:
            self.filter(filter)

    def textures_changed(self):
        """Say that texture words in the memory have been written since the
        FPGA may have fetched them: it forgets all that it keeps, and
        fetches again what the next triangles need."""
        self.link.write(RAST_CTRL, CTRL_FLUSH_TEX)

    def fetches(self):
        """How many blocks of 64 texture words the FPGA has fetched from the
        memory since textures_changed() was last called (or since reset)."""
        return self.link.read(RAST_TEX_FETCHES)

    def mip(self, on=True, bias=0):
        """Whether a texture that has its smaller copies is drawn with them:
        each pixel from the copy whose texels are about a pixel large there.
        `bias` moves the choice: 1 is a level smaller (smoother), -0.5 half
        a level larger (sharper, sparkles sooner)."""
        self._mip = bias if on else None

    def filter(self, on=True):
        """Whether a pixel takes a mix of the four texels around it (smooth)
        or the one it lies in (blocky when the texture is enlarged)."""
        self._set_mode((MODE_FILTER,), (on,))

    def dither(self, on=True):
        """Whether colours between two of the memory's 16-bit colours are
        drawn as a fine pattern of both. For triangles with a colour per
        corner: one flat colour that is dithered looks speckled."""
        self._set_mode((MODE_DITHER,), (on,))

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
            uvs = [tuple(Fraction(round(part * 256), 256) for part in uv) for uv in uvs]
        if uvs is None:
            ws = None
        mip = self._mip if uvs is not None and self._tex_levels else None
        words = triangle_words(*corners, colors, uvs, self.height, ws, self._tex_size, mip)
        if words is None:
            return
        if colors is None:
            self._set(RAST_COLOR, color & M16)
        self._set_mode((MODE_SHADE, MODE_TEXTURE, MODE_PERSP, MODE_MIP),
                       (colors is not None, uvs is not None, ws is not None, mip is not None))
        self.send(words)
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
    texture lies on the faces as on a real solid."""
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
    for (i, j, k), uv in zip(faces, face_uvs):
        a, b, c = points[i], points[j], points[k]
        u = [b[m] - a[m] for m in range(3)]
        v = [c[m] - a[m] for m in range(3)]
        n = (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])
        if sum(n[m] * a[m] for m in range(3)) >= 0:
            continue                      # faces away from the camera: never seen on a closed solid
        corners = [project(q, r.width, r.height) for q in (a, b, c)]
        more = {"uvs": [(s * texture, t * texture) for s, t in uv]} if texture else {}
        if texture and perspective:
            more["ws"] = [a[2], b[2], c[2]]       # the eye looks along z: that is the distance that counts
        if smooth:
            more["colors"] = [lit(q, turned[m] if round_ else n) for q, m in ((a, i), (b, j), (c, k))]
        else:
            middle = [(a[m] + b[m] + c[m]) / 3 for m in range(3)]
            more["color"] = rgb(*lit(middle, n))
        r.triangle(*corners, **more)
        drawn += 1
    return drawn


def demo(link, frames, solids=2, smooth=True, textured=True, filtered=True, perspective=True, floor=True, mip=True,
         floor_bias=-1.0, slow=None):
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
    before, however long it took."""
    from gfx import FRAMES, Gfx, rgb

    W, H = 320, 240
    pages = [0, W * H]
    g, r = Gfx(link, pages[0], W, H), Raster(link, pages[0], W, H)
    r.dither(smooth or textured)
    r.filter(filtered)
    sky = rgb(16, 24, 56)
    TEX = 64
    shapes = [
        # shape, colour of its light, size, where, turns per frame about x, y, z, round, texture
        (cube(), (255, 250, 240) if textured else (240, 130, 45), 1.25, (0.0, 0.0, 6.5), (0.011, 0.017, 0.005),
         False, texture_crate(TEX)),
        (octahedron(), (255, 255, 255) if textured else (70, 180, 240), 2.2, (0.0, 0.0, 6.5), (-0.013, 0.008, 0.019),
         False, texture_tiles(TEX)),
        (icosahedron(), (255, 255, 255) if textured else (130, 230, 100), 0.55, None, (0.03, 0.02, 0.01),
         True, texture_stripes(TEX)),
    ][:solids]
    # Each texture with its smaller copies after it: a third more words.
    room = 2 * TEX * TEX
    floor_at = 2 * W * H + 3 * room
    if textured:
        for n, shape in enumerate(shapes):
            link.mem_write(2 * W * H + n * room, texture_words(shape[-1]))
        link.mem_write(floor_at, texture_words(texture_tiles(TEX)))
        r.textures_changed()

    if slow:
        g.show(pages[0])
        r.slow(slow)
    first_frame = link.read(FRAMES)
    started = time.perf_counter()
    back, drawn, triangles = 0, 0, 0
    try:
        while frames is None or drawn < frames:
            # Where everything is goes by the clock, in sixtieths of a second,
            # and not by the number of frames drawn: a frame that takes two
            # sixtieths then shows things two steps on, and nothing slows down.
            tick = drawn if slow else (time.perf_counter() - started) * 60
            g.target(pages[back])
            r.target(pages[back])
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
                    r.texture(2 * W * H + n * room, TEX, levels=mip)
                triangles += draw_solid(r, shape, colour, size, centre, tuple(tick * t for t in turn),
                                        smooth, round_, TEX if textured else None, perspective)
            if textured and floor:
                r.texture(floor_at, TEX, levels=mip)
                r.mip(bias=floor_bias)
                triangles += draw_floor(r, TEX, perspective, slide=tick * 0.02)
                r.mip()
            drawn += 1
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
          f"triangles a frame; the display showed {shown} frames meanwhile")
    return 0


def check(link, rounds, seed=1, screen=False, slow=None):
    """Random triangles, and rectangles between them, on the board and on the
    reference models, in a part of the memory that is not on screen; then the
    board's memory is read back and compared with the models'.

    With `screen` the drawing is where it can be watched: every round's
    surface is the page on the screen, cleared to a dark grey first (off
    screen it has a random size and place, and random words to start with).
    `slow` is a pause in seconds after each triangle, as in the demo, and
    five times that over the finished round; the comparison is the same."""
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
        if screen:
            (width, height), base = link.fb_size(), 0
            texture_at = 2 * width * height       # behind the two pages that the demos use
            mem = {}
        else:
            width, height = rng.randint(8, 250), rng.randint(8, 150)
            base = rng.randrange(0x100000, 0xF00000)
            texture_at = (base - 0x2000) & -TEX_BLOCK
            mem = dict(enumerate([rng.getrandbits(16) for _ in range(width * height)], base))
            link.mem_write(base, [mem[base + i] for i in range(width * height)])
        # A texture of 64 x 64 random words, below the surface when that is
        # off screen, and as many random words after it as its smaller copies
        # take; a smaller texture is the first words of that, and so are its
        # copies.
        texture_len = 64 * 64 * 4 // 3 + 1
        mem.update(enumerate([rng.getrandbits(16) for _ in range(texture_len)], texture_at))
        link.mem_write(texture_at, [mem[texture_at + i] for i in range(texture_len)])

        both = Both((gfx.BLT, blit_model.BlitModel(mem)), (RAST, raster_model.RasterModel(mem)))
        g, r = gfx.Gfx(both, base, width, height), Raster(both, base, width, height)
        if screen:
            g.clear(gfx.rgb(24, 24, 32))          # on the board and in the model: every word is known
            g.show(base)
        r.slow(slow or 0)
        r.textures_changed()                      # new words where the texture is
        r.clear_depth()
        r.texture(texture_at, 64)
        for _ in range(120):
            kind = rng.random()
            if kind < 0.04:
                r.texture(texture_at, rng.choice([1, 2, 4, 8, 16, 32, 64]), filter=rng.random() < 0.5,
                          levels=rng.random() < 0.7)
                r.mip(rng.random() < 0.9, bias=rng.choice([0, 0, 0, -1, 1.5]))
            elif kind < 0.08:
                r.depth(test=rng.random() < 0.7, write=rng.random() < 0.7)
            elif kind < 0.16:   # a rectangle between the triangles: the two units take turns
                g.fill(rng.randint(-9, width), rng.randint(-9, height), rng.randint(1, width), rng.randint(1, height),
                       rng.getrandbits(16))
            elif kind < 0.19:
                r.clear_depth()
            elif kind < 0.24:
                r.dither(rng.random() < 0.5)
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
        print(f"round {n + 1}: {width}x{height} at 0x{base:06x}, {r.triangles} triangles  "
              f"{'FAIL' + detail if wrong else 'ok'}")
    print("FAILED" if failures else "all ok")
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
    p = sub.add_parser("check", help="random triangles off screen, compared with the reference model")
    p.add_argument("--rounds", type=int, default=5)
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--screen", action="store_true", help="draw on the screen, to be watched, and compare all the same")
    p.add_argument("--slow", type=float, nargs="?", const=0.2, default=None, metavar="SECONDS",
                   help="a pause after each triangle (0.2 s if not given): for --screen")
    args = parser.parse_args()

    with HostLink(args.port, args.baud) as link:
        if args.command == "demo":
            return demo(link, args.frames, args.solids, not args.flat, not args.plain, not args.blocky,
                        not args.affine, not args.no_floor, not args.no_mip, args.floor_bias, args.slow)
        return check(link, args.rounds, args.seed, args.screen, args.slow)


if __name__ == "__main__":
    sys.exit(main())
