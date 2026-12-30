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
                   colors=[(255, 0, 0), (0, 255, 0), (0, 0, 255)])     # a colour per vertex
        link.mem_write(0x40000, texture_words(picture))                # 64 x 64 words, somewhere off screen
        r.textures_changed()
        r.texture(0x40000, 64, levels=True)
        r.triangle((200, 10, 50), (300, 10, 50), (200, 110, 50),
                   uvs=[(0, 0), (64, 0), (0, 64)])                     # texture coordinates per vertex
        r.triangle((10, 120, 50), (150, 120, 50), (60, 230, 30),
                   uvs=[(0, 0), (64, 0), (32, 64)], ws=[9, 9, 3])      # and each vertex's distance from the eye
        g.show()

A vertex is (x, y, z): x and y in pixels, fractions welcome, with pixel (0, 0)
covering 0..1 in both directions, so its centre is at (0.5, 0.5); z is the
depth, 0 (near) to 65535 (far).

The FPGA walks along the triangle's edges row by row and fills the pixels
between them, adding a constant, the gradient, to the depth (and to red,
green and blue) from each pixel to the next. The numbers it needs for that,
everything that takes a division, are the triangle setup. The FPGA does that
itself: it is sent the three vertices. What it does with them is defined by
sim/models/raster_model.py.

How a triangle is sent is its submission format (FORMATS, Raster.send_as):

    "pc_setup"    the triangle setup done here, all of it: edge parameters
                  and each attribute's gradients. OBSOLETE: it is kept for
                  comparing with; a new program should not use it
    "unindexed"   three vertices with their attributes
    "indexed"     vertices written into the FPGA's vertex buffer, and their
                  indices: see "The vertex buffer and indexed drawing"

The next sections say how the setup is done, in the numbers of "pc_setup".
The FPGA's setup (docs/edge-setup.md, docs/attribute-setup.md) keeps to the
same rules.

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

(The FPGA's edge setup gives the same edge parameters as this.)

Attributes across a triangle
----------------------------
Depth, colour and the texture coordinates are given at the vertices (the
vertex attributes); in between they lie on a plane through the three (class
Plane). The FPGA needs the plane's slope per pixel and per row (the
attribute's gradients), and its value at the first pixel. These are rounded
to 16.16 fixed point; over a whole triangle the rounding adds up to far less
than one step of an 8-bit colour or a 16-bit depth, and to less than a tenth
of a texel.

How precise
-----------
The rule, for this library and for anything else that makes the words (the
FPGA itself, the C++ player):

  - The edge parameters are exact, always: which pixels a triangle has does
    not depend on how anything was rounded.
  - Each of an interpolant's three quotients by the triangle's area (the
    gradient per pixel; the gradient straight down; the way from the top
    vertex's value to the first pixel's) is within 1 in the last bit,
    2**-16, of the exact quotient. So the start word and the gradient per
    pixel are within 1 of the exact ones; the gradient per row, which is
    the gradient straight down plus the long edge's whole step times the
    gradient per pixel, is as far off as those two make it.
  - For a triangle thinner than a pixel (its height over its longest side is
    under one pixel) nothing is promised about the interpolants. Its
    gradients are a difference divided by next to nothing; they may not even
    fit their 32 bits, and then they wrap around. Such a triangle has a few
    pixels or none, and a gradient is applied over part of a pixel only.

"Exact" is the arithmetic in whole numbers of any size, class Whole of
sim/models/setup_study.py; a test holds the library to the rule.

(The FPGA's attribute setup keeps to the rule for the per-vertex values as
they are sent: depth and colour are whole numbers there anyway, and the
texture coordinates are rounded to 2**-16 at each vertex, as the start word
is at the first pixel here. The FPGA divides by multiplying with a
reciprocal of the area (docs/attribute-reciprocal.md), so its words are not
always this library's: a word in a few hundred is 1 away, and about one
pixel in a million gets a depth one step away from what the same triangle
gets in the "pc_setup" format.)

The vertex buffer and indexed drawing
-------------------------------------
(docs/vertex-buffer.md.) The FPGA has a vertex buffer, a memory of 256 vertices.
Raster.load_vertices() writes vertices there, each with its position on the
screen and its attributes: depth, colour, the texture coordinates, and 1/w.
Raster.draw_indexed() then draws indexed triangles, two bytes an index: a
triangle list (every three indices a triangle), or a strip, or a fan. A
vertex that six triangles meet in is sent once. The FPGA sorts a triangle's
vertices, scales Q for it and makes S and T, and does the triangle setup.

Textures
--------
A texture is a picture 1 to 256 pixels wide and 1 to 256 high (each a power
of two; it need not be square), of 16-bit colours like the framebuffer's, in
the FPGA's memory at an address that is a multiple of 64, as texture_words
gives it: not row after row but square within square ("Morton order"), so
that 64 words in a row are an 8 x 8 square of it (16 x 4 of a picture that
is 4 high, and so on: no word is left empty for a thin picture). Where a
size is asked for, it is one number for a square or (width, height).
Raster.texture makes one the texture that triangles are drawn with. That
costs nothing: the FPGA fetches the squares a triangle needs when it needs
them, and keeps them in its texture cache (of all textures together, 1024
squares, 65,536 texels). uvs gives each vertex its texture coordinates, in
texels; coordinates beyond the texture repeat it.

    textures = Textures(r, 2 * 320 * 240)      # where they go: behind the two pages
    crate = textures.add(picture)              # rows of 16-bit colours
    r.texture(crate, filter=True)

Textures puts them one right after the other, and that is not only to save
room: where a square is kept in the texture cache is decided by the lowest
ten bits of its number in the memory (its address / 64), so two textures at
round addresses, 0x40000 and 0x50000, would want the same places and push
each other's squares out with every triangle. One after the other, up to
1024 squares' worth of textures have a place each. (By hand: link.mem_write
of texture_words, then textures_changed(), which flushes the texture cache:
what the FPGA keeps may be out of date.)

A texture can also be drawn: Textures.room gives a place without writing
anything, Raster.target(that) makes triangles go there, in Morton order,
and Raster.make_levels draws its mip levels.

Perspective
-----------
Between the vertices the texture coordinates are interpolated evenly across
the *screen*. That is right for a triangle that faces the viewer. On one
seen at an angle the far end takes fewer pixels than the near end, so equal
steps on the screen are unequal steps on the surface, and the texture comes
out bent. ws gives each vertex's w, its distance from the eye (in any unit:
only the ratios count), and the triangle is then drawn right: u/w, v/w and
1/w, which do change evenly across the screen, are what the FPGA
interpolates, and it divides the first two by the third for every pixel.
What is sent:

    Q = 1/w, scaled so that the nearest vertex's is 2**31
    S = u * Q / 4096,  T = v * Q / 4096

The FPGA's u is 4096 * S / Q. Q is made as large as it can be because the
precision of the division is that of Q; S and T then fit 32 bits for u and v
up to 4096 texels either way. To stay well within that for a texture that
repeats many times, u and v of all three vertices are first moved by a whole
number of textures, which changes nothing, so that they lie around 0.

The triangle's own colours, and their alpha, are interpolated evenly across
the screen all the same, unless they are asked for in perspective too:

    r.perspective_color()

It is a quality setting, off at first, for large triangles seen at an angle
(has_perspective_color(link); docs/perspective-colour.md): it takes no clock
a pixel, and some clocks more for a triangle's setup. It is for indexed
triangles that have colours and ws, and those need no texture for it.

Mip levels
----------
A texture drawn small, far away or on a small triangle, has more texels
than there are pixels for them. Each pixel then shows whichever texel its
centre happens to hit, a different one in the next frame: the surface
sparkles. The cure is to keep the texture at half its size as well, at a
quarter, and so on down to one texel (its mip levels), each texel the mean
of four of the level before, and to take each pixel's colour from the level
whose texels are about a pixel large on the screen.

    words = texture_words(picture, 64)     # the texture, then its mip levels
    link.mem_write(0x40000, words)
    r.texture(0x40000, 64, levels=True)

Triangles are drawn as before; mip(False) switches it off for a comparison.
The FPGA picks the level for every pixel (its LOD), from the distance that
perspective gives it anyway, and from one number for the triangle, the
triangle LOD: the level that is right at the triangle's middle. It is the
log2 of how many texels a step of one pixel crosses there, in the direction
(across or down the screen) where that is more. The FPGA's triangle setup
makes it (docs/triangle-lod.md; in the "pc_setup" format mip_base, here).

Trilinear filtering
-------------------
Where a floor goes from one mip level of its texture to the next smaller
one, there is a line at which it gets blurrier. With

    r.trilinear()

each pixel is a mix of the two mip levels nearest to its size, and the line
is gone. The FPGA then takes two clocks for a pixel and not one, and looks
up twice as many texels. It is for textures that have their mip levels and
are drawn with them; for the rest it changes nothing.

A second texture
----------------
Every pixel can have two textures: a wall and a light map (how much light
falls there), a picture and a glow. Each vertex gets a second pair of texture
coordinates for it:

    r.texture2(lights)                     # a Texture, or an address and a size; None: no more
    r.triangle(a, b, c, uvs=..., uvs2=..., ws=...)

`combine` says how the two are put together: "modulate" (their product),
"modulate2x", "add", "add_signed"; or one turns into the other by an alpha,
"mix_vertex_alpha" and "mix_texture_alpha" (has_texture_mix(link);
docs/vertex-alpha.md): grass that becomes sand, a poster on a wall. It takes a clock a pixel more, 8 bytes a
vertex more, and leaves each of the two textures half of the texture cache.
A second texture that has its mip levels is drawn with them, chosen for its
own size (a detail texture needs that: it is drawn small nearly everywhere),
and has trilinear filtering of its own: docs/second-texture-mip-levels.md.
For a design that has it: has_two_textures(link). docs/two-textures.md;
sw/host/corridor.py draws a scene with light maps.

How a texture and the vertices' colours are combined
----------------------------------------------------
A texture is multiplied by the triangle's colour, which can only darken it.
There are other ways:

    r.color_combine("modulate2x")          # light that brightens too: grey is "as it is"
    r.color_combine("add")                 # highlights; the whole thing white for a moment
    r.color_combine("decal")               # a logo with alpha on coloured paint
    r.color_combine()                      # multiplied again

For a design that has it: has_color_combine(link). docs/vertex-alpha.md.

Fog
---
With fog, what is far away fades into one colour: each pixel's colour is
moved towards the fog's, by an amount that goes by the pixel's depth.

    r.fog(color=rgb(16, 24, 56), amounts=lambda depth: (depth - 50000) / 15000)

The amounts are a table of 64 in the FPGA, one for every 1024 depths, and
between them it goes evenly; the function is asked at those depths. It
costs no bytes per triangle. Depths here are what the vertices are given
(0 to 65535), which the demo takes from 1/distance: so most of the table
covers what is near, and a fog that begins far away has few entries to
itself (the demo's, five).

From the shell (after `source scripts/env.sh`), on the board:

    python sw/host/raster.py demo          # solids turning over a tiled floor
    python sw/host/raster.py demo --no-fog # the same without fog: see the floor end at a hard edge
    python sw/host/raster.py demo --affine # the same without perspective: see the textures bend
    python sw/host/raster.py demo --no-mip # the same without mip levels: see the far floor sparkle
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
RAST_VTX_ADDR = RAST + 0x44   # the index of the vertex written next
RAST_VTX_DATA = RAST + 0x48   # the next word of that vertex, into the vertex buffer
RAST_PRIM = RAST + 0x4C       # the primitive topology: how indices make triangles; and back-face culling
RAST_INDEX = RAST + 0x50      # an index: the one that completes a triangle draws it
VTX_COUNT = 256               # vertices in the FPGA's vertex buffer
PRIMS = {"list": 0, "strip": 1, "fan": 2}
PRIM_CULL = 4                 # back-face culling: triangles are culled by their winding
PRIM_CULL_CCW = 8             # those that are not clockwise on the screen (without: those that are)
INDEX_RESTART = 0x8000        # primitive restart, with an index: forget the indices before it
RAST_DEPTH = RAST + 0x54      # depth state: the depth clear value, the depth compare function, depth only
# The depth compare functions, by their number in RAST_DEPTH [18:16]: a pixel
# passes if its depth is (bit 0) less than, (bit 1) equal to, (bit 2) greater
# than the depth buffer's value.
DEPTH_FUNCS = ("never", "less", "equal", "lequal", "greater", "notequal", "gequal", "always")
DEPTH_FUNC_SHIFT = 16
DEPTH_ONLY = 1 << 19          # a pixel that passes writes its depth, and not its colour
DEPTH_FAR = 0xFFFF            # the farthest depth: what a depth clear writes unless told otherwise
RAST_BLEND = RAST + 0x58      # blend state: [7:0] alpha, [8] alpha blending on, [9] additive
BLEND_ON = 1 << 8
BLEND_ADD = 1 << 9
BLEND_MODE_SHIFT = 9          # RAST_BLEND bits 10:9: the blend mode, the place of its name in BLEND_MODES
BLEND_MODES = ("over", "add", "multiply", "premultiplied")
RAST_ALPHA_TEST = RAST + 0x5C  # alpha test: [7:0] the alpha reference value, [10:8] the alpha compare function
RAST_CAPS = RAST + 0x68       # read only: [31:24] the version of what the registers mean, [23:0] a bit a capability
RAST_LIMITS = RAST + 0x6C     # read only: sizes as powers of two: [3:0] the largest texture's side, [7:4] the cache's
                              #   blocks, [11:8] the vertex buffer's vertices, [15:12] the multiple a texture's address is
RAST_DEPTH_WORDS = RAST + 0x70  # read only: the words of the depth buffer
VERSION = 2                   # the version of the registers' meaning that this library is written for: no other will do
RAST_SCISSOR_MIN = RAST + 0x60  # the scissor rectangle: [10:0] its left column, [26:16] its top row
RAST_SCISSOR_MAX = RAST + 0x64  #   [10:0] the first column right of it, [26:16] the first row below it
RAST_TEX2_BASE = RAST + 0x78  # the second texture: its address
RAST_TEX_LOD = RAST + 0x80   # [11:0] signed, in sixteenths of a mip level: the LOD bias, or with LOD_FIXED the LOD itself;
LOD_FIXED = 1 << 12          #   and LOD_SECOND places up the same for the second texture
LOD_SECOND = 16
RAST_COMBINE = RAST + 0x84    # [2:0] how the texture is combined with the triangle's colour: the place in COLOR_COMBINES; and:
COMBINE_NO_TEX_ALPHA = 1 << 4   #   the texture's alpha is left out of the pixel's alpha
COMBINE_NO_VTX_ALPHA = 1 << 5   #   the vertices' alpha is
RAST_TEX2_SIZE = RAST + 0x7C  #   its size, format and clamping as in RAST_TEX_SIZE; and the bits below
SCISSOR_ALL = 1024 << 16 | 1024   # RAST_SCISSOR_MAX for no scissor rectangle (with RAST_SCISSOR_MIN 0)
ALPHA_FUNC_SHIFT = 8          #   (the DEPTH_FUNCS, numbered the same)

CTRL_CLEAR_DEPTH = 1
CTRL_FLUSH_TEX = 2
CTRL_ZERO = 4
MODE_MORTON = 256    # the surface is in Morton order, as textures are: see Raster.target
MODE_FOG = 512
MODE_TRILINEAR = 1024
MODE_SETUP = 2048    # triangle setup in the FPGA: the parameter list has the three vertices
MODE_VERTEX_ALPHA = 4096  # with MODE_SHADE and triangle setup: the vertices' colours have an alpha
CACHE_BLOCKS = 1024  # blocks of TEX_BLOCK words that the FPGA's texture cache keeps
TEX_BLOCK = 64       # the FPGA fetches a texture 64 words at a time; a texture's address is a multiple
MODE_TWO_TEXTURES = 8192  # with MODE_TEXTURE: a second texture on every pixel
MODE_PERSP_COLOR = 16384  # with MODE_SHADE and MODE_PERSP, for indexed triangles: colour and alpha in perspective
MODE_DEPTH_TEST = 1
MODE_DEPTH_WRITE = 2
MODE_SHADE = 4
MODE_DITHER = 8
MODE_TEXTURE = 16
MODE_FILTER = 32
MODE_PERSP = 64
MODE_MIP = 128
TEX_LEVELS = 256     # RAST_TEX_SIZE: the texture's mip levels follow it in the memory
TEX_FORMATS = ("rgb565", "argb1555", "argb4444")   # RAST_TEX_SIZE [10:9]: what a texel's 16 bits are
TEX_FORMAT_SHIFT = 9
TEX_CLAMP_U = 1 << 11  # RAST_TEX_SIZE: u is clamped at the texture's edges, not wrapped around
TEX_CLAMP_V = 1 << 12  #   and v
TEX2_FILTER = 1 << 13  # RAST_TEX2_SIZE: bilinear filtering of the second texture
TEX2_TRILINEAR = 1 << 17  #   trilinear filtering of it
TEX2_COMBINE_SHIFT = 14  #   and how the two are combined, [16:14]: the place in TEXTURE_COMBINES
COMBINES = ("modulate", "modulate2x", "add", "add_signed")
COLOR_COMBINES = COMBINES + ("decal",)     # RAST_COMBINE [2:0]
TEXTURE_COMBINES = COMBINES + ("mix_vertex_alpha", "mix_texture_alpha")    # the first list, on a design that has_texture_mix
FLAG_DIR = 1         # first parameter word: the long edge is the right one

SUB = 16             # vertex positions are in 1/SUB of a pixel
HALF = SUB // 2      # a pixel's centre, in the same units
MAX_COORD = 32767    # in sub-pixels: 2047 pixels either way
M16 = 0xFFFF
M32 = 0xFFFFFFFF

MAX_UV = 16384       # texels: the 16.16 values keep some room above
MAX_UV_PERSP = 2048  # with perspective, after moving u and v towards 0: S and T keep a bit of room
MAX_UV_CLAMP = 2048  # a clamped coordinate: it is not moved towards 0, and far beyond that the FPGA no longer
                     #   knows which side of the texture it is on
MAX_W_RATIO = 4096   # farthest vertex's w by the nearest's: Q keeps 19 bits at least
Q_NEAR = 1 << 31     # Q at the vertex nearest the eye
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


# The arithmetic from here on is 64-bit floating point. The interpolants
# have 32 bits and a float's mantissa 53, so 21 are to spare for what the
# rounding of each operation leaves.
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
    """A vertex attribute: a value given at a triangle's three vertices, and
    in between on the plane through them. Vertices are (x, y, ...) in
    sub-pixels."""

    def __init__(self, a, b, c, values):
        va, vb, vc = (float(value) for value in values)
        # The change per sub-pixel to the right and down, times the area.
        self.across = (vb - va) * (c[1] - a[1]) - (vc - va) * (b[1] - a[1])
        self.down = (vc - va) * (b[0] - a[0]) - (vb - va) * (c[0] - a[0])
        self.area = float((b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1]))     # twice the triangle's, signed
        self.per_x, self.per_y = self.across / self.area, self.down / self.area
        self.vertex, self.value = a, va

    def words(self, x, row, step, bias=0.5):
        """The interpolant's six parameter words: the value at pixel x of
        `row`, the gradient per row when the long edge moves `step` pixels,
        and the gradient per pixel. Each as 16.16 fixed point, rounded to
        nearest.

        `bias` is added to the value. Half a unit, for a value of which the
        FPGA uses the whole part: cutting the fraction off then rounds to
        nearest, and the small errors of the rounded gradients can never
        take a value of 0 below 0, where it would wrap around to the largest
        value there is."""
        per_px = math.floor(self.per_x * (SUB * 65536) + 0.5)
        per_row = math.floor(self.per_y * (SUB * 65536) + 0.5) + step * per_px
        # The way from the vertex to the pixel's centre is weighed before the
        # division, not after: a thin triangle's gradients are huge, and what
        # the division rounds off in them would be multiplied by the way.
        # (Taken from the C++ player's encode(), which had it so.)
        here = self.value + (self.across * (SUB * x + HALF - self.vertex[0])
                             + self.down * (SUB * row + HALF - self.vertex[1])) / self.area
        start = math.floor((here + bias) * 65536 + 0.5)
        return [word for value in (start, per_row, per_px) for word in (value & M16, (value >> 16) & M16)]


def around_zero(values, period):
    """The three values moved by one whole multiple of `period`, so that the
    middle of their range is within half a period of 0."""
    middle = (min(values) + max(values)) / 2
    shift = period * math.floor(middle / period + 0.5)
    return [value - shift for value in values]


def persp_vertices(uvs, ws, wrap=None):
    """A triangle's vertices for perspective: their u, their v, and the 1/w
    of each, as a whole number that is 2**31 at the nearest of the three.
    `uvs` are the vertices' (u, v) in texels and `ws` their distances from
    the eye; `wrap` is the texture's (width, height), or one number for
    both, if u and v may be moved by multiples of them."""
    ws = [float(w) for w in ws]
    near_plane = min(ws)
    if near_plane <= 0:
        raise ValueError(f"distances {ws} must be above 0: cut the triangle off in front of the eye")
    if max(ws) > MAX_W_RATIO * near_plane:
        raise ValueError(f"distances {ws} are too far apart")
    us, vs = [float(uv[0]) for uv in uvs], [float(uv[1]) for uv in uvs]
    if wrap:
        # (None for one of the two: that one is clamped, and stays where it is.)
        across, down = (wrap, wrap) if isinstance(wrap, int) else wrap
        us = around_zero(us, across) if across else us
        vs = around_zero(vs, down) if down else vs
    if max(abs(part) for part in us + vs) > MAX_UV_PERSP:
        raise ValueError(f"texture coordinates {uvs} are out of range")
    return us, vs, [round(Q_NEAR * near_plane / w) for w in ws]


def perspective_values(uvs, ws, wrap=None):
    """What the FPGA interpolates across a triangle drawn in perspective: S,
    T and Q at the three vertices, as the values whose 16.16 fixed point
    form is sent. `uvs`, `ws` and `wrap`: see persp_vertices."""
    us, vs, near = persp_vertices(uvs, ws, wrap)
    # Q as whole numbers, 2**31 at the nearest vertex; then as 16.16 values.
    qs = [q / 65536 for q in near]
    return ([u * q / 4096 for u, q in zip(us, qs)], [v * q / 4096 for v, q in zip(vs, qs)], qs)


Vertex = collections.namedtuple("Vertex", "x y z colour u v w u2 v2", defaults=(None, None))
Vertex.__doc__ = """A vertex as the FPGA's vertex buffer holds it: x and y in sub-pixels,
depth; (red, green, blue), (red, green, blue, alpha) or None; u and v as whole numbers of 1/65536 of a
texel, or None; w, its 1/w, a whole number that is 2**31 at the near plane,
or None; u2 and v2, for a second texture, as u and v, or None."""


def check_colours(colours):
    """Vertex colours: (red, green, blue), or (red, green, blue, alpha), all
    of them the same, 0..255 each."""
    if not all(0 <= part <= 255 for colour in colours for part in colour):
        raise ValueError(f"colours {colours} are out of range")
    if {len(colour) for colour in colours} not in ({3}, {4}, set()):
        raise ValueError("vertex colours are (red, green, blue), or all of them (red, green, blue, alpha)")


def colour_words(colour):
    """A vertex colour's two words: red and green; alpha, if it has one, and blue."""
    red, green, blue, alpha = (*(round(part) for part in colour), 0)[:4]
    return [red << 8 | green, alpha << 8 | blue]


def make_vertex(point, colour=None, uv=None, near=None, uv2=None):
    """A Vertex from a `point` (x, y, z) in sub-pixels, with its attributes:
    `colour`, (red, green, blue) or (red, green, blue, alpha), 0..255 each;
    `uv`, (u, v) in texels; and
    `near`, its 1/w, a whole number, 2**31 at most (without `uv` it is for
    the colour in perspective: only then is it given); `uv2`, with `uv`: (u, v)
    in the second texture."""
    x, y, z = point
    if not (abs(x) <= MAX_COORD and abs(y) <= MAX_COORD and 0 <= z <= 65535):
        raise ValueError(f"vertex {point} is out of range")
    if colour is not None:
        check_colours([colour])
    for pair in (uv, uv2):
        if pair is not None and max(abs(part) for part in pair) > (MAX_UV if near is None else MAX_UV_PERSP):
            raise ValueError(f"texture coordinates {pair} are out of range")
    if near is not None and not 1 <= near <= Q_NEAR:
        raise ValueError("a vertex is nearer than the near plane, or too far away for it")
    u, v = (math.floor(part * 65536 + 0.5) for part in uv) if uv is not None else (None, None)
    u2, v2 = (math.floor(part * 65536 + 0.5) for part in uv2) if uv is not None and uv2 is not None else (None, None)
    return Vertex(x, y, z, tuple(colour) if colour is not None else None, u, v, near if uv is not None or colour is not None else None, u2, v2)


def vertex_words(vert):
    """The words of a Vertex, as they are written to RAST_VTX_DATA in the mode
    that has what it has."""
    words = [vert.x & M16, vert.y & M16, vert.z]
    if vert.colour is not None:
        words += colour_words(vert.colour)
    if vert.u is not None:
        words += [vert.u & M16, (vert.u >> 16) & M16, vert.v & M16, (vert.v >> 16) & M16]
    if vert.w is not None:
        words += [vert.w & M16, vert.w >> 16]
    if vert.u2 is not None:
        words += [vert.u2 & M16, (vert.u2 >> 16) & M16, vert.v2 & M16, (vert.v2 >> 16) & M16]
    return words


W_BITS = 20          # of 1/w that are sent: beyond what a texel's place needs (docs/draw-calls.md, "1/w")


def one_over_w(ws, starts):
    """The 32-bit words for 1/w of many vertices, whose distances are `ws`: 1/w to W_BITS significant bits, and moved
    left or right by as many bits for all the vertices of a batch, so that the largest is from 2**30 to just below 2**31.
    `starts` is where each batch's vertices start.

    The FPGA moves a triangle's three to the left as far as they go, whatever was done to them before. So a vertex is
    drawn in the same way in every batch, as long as nothing was cut off here: up to 2,048 times as far away as the batch's nearest."""
    import numpy as np
    part, power = np.frexp(1 / ws)
    rounded = np.rint(np.ldexp(part, W_BITS))
    power += rounded == 1 << W_BITS                          # (rounded up to the next power of two)
    most = np.repeat(np.maximum.reduceat(power, starts), np.diff(np.append(starts, len(ws))))
    return np.maximum(np.rint(np.ldexp(np.where(rounded == 1 << W_BITS, rounded / 2, rounded), power - most + 31 - W_BITS)), 1).astype(np.int64)


# Where each attribute is in a row of vertex_table.
TABLE_COLOUR, TABLE_UV, TABLE_W, TABLE_UV2 = (3, 4), (5, 6, 7, 8), (9, 10), (11, 12, 13, 14)


def vertex_table(points, ws, uvs, uvs2, colors, starts):
    """The words of many vertices at once, for Raster.send_batch: an
    array of 16-bit words, a row for each vertex, with all attributes there
    are, in the order of vertex_words. The arguments are numpy arrays with a
    row for each vertex: (x, y, z), its distance, (u, v), (u, v) in the second
    texture, (red, green, blue, alpha). `starts` is where each batch's
    vertices start.

    They come out as make_vertex and vertex_words make them, but for 1/w: see one_over_w. u and v have to be near
    0 already."""
    import numpy as np
    xy, z = np.rint(points[:, :2] * SUB).astype(np.int64), np.rint(points[:, 2]).astype(np.int64)
    if len(points) and (np.abs(xy).max() > MAX_COORD or z.min() < 0 or z.max() > 65535):
        raise ValueError("a vertex is out of range")
    if len(points) and (ws.min() <= 0 or max(np.abs(uvs).max(), np.abs(uvs2).max()) > MAX_UV_PERSP):
        raise ValueError("a distance is not above 0, or texture coordinates are out of range")
    q = one_over_w(ws, starts) if len(points) else np.zeros(0, np.int64)
    texels = np.rint(np.hstack([uvs, uvs2]) * 256).astype(np.int64) << 8
    red, green, blue, alpha = np.rint(np.clip(colors, 0, 255)).astype(np.int64).T
    columns = [xy[:, 0], xy[:, 1], z, red << 8 | green, alpha << 8 | blue,
               texels[:, 0], texels[:, 0] >> 16, texels[:, 1], texels[:, 1] >> 16, q, q >> 16,
               texels[:, 2], texels[:, 2] >> 16, texels[:, 3], texels[:, 3] >> 16]
    return (np.stack(columns, axis=1) & M16).astype(np.uint16)


def primitives(indices, topology):
    """The triangles that a run of `indices` makes, by its `topology`: a
    "list" (every three), a "strip" (each with the two before it) or a "fan"
    (each with the first and the one before it): for each, the place in the
    run of the index that completes it, and its three indices in the order
    the FPGA takes them in. (A strip's every second triangle has the other
    winding; the FPGA knows.)"""
    if topology == "list":
        return [(at + 2, tuple(indices[at:at + 3])) for at in range(0, len(indices) - 2, 3)]
    if topology == "strip":
        return [(at + 2, tuple(indices[at:at + 3])) for at in range(len(indices) - 2)]
    return [(at + 2, (indices[0], indices[at + 1], indices[at + 2])) for at in range(len(indices) - 2)]


def mip_base(a, b, c, attrs, bias=0, still=False):
    """The triangle LOD, for the "pc_setup" format: the parameter word that says which of the texture's mip
    levels a triangle is drawn with. `stepped` is what the FPGA interpolates
    across it, at each vertex: (u, v) in texels, or (S, T, Q) with
    perspective; the vertices `a`, `b` and `c` are in sub-pixels. `bias` is
    added to the level: 1 for a level smaller (smoother), -1 for one larger
    (sharper).

    The FPGA's LOD for a pixel is (word + 32 * (31 - log2 Q)) // 16, with
    Q the pixel's 32-bit number: the level changes with the distance, by two
    for each doubling, and the word says from where. Here the level that is
    right at the triangle's middle is worked out and the word made to fit.
    Right is the log2 of the number of texels that a step of one pixel
    crosses, to the right or down, whichever is more: where a pixel covers
    two texels each way the level is 1, the mip level at half the size.
    Rounded to the nearest level, so half a level is added: the FPGA rounds
    down.

    `still`: the texture does not move across the triangle (its vertices
    all have the same texture coordinates). The caller says so, because the
    arithmetic cannot: in perspective S and Q each have a gradient, and "S's
    gradient less S / Q times Q's gradient" leaves a crumb where 0 should
    be."""
    if len(attrs[0]) == 2:                 # no perspective: the FPGA's Q is the same everywhere
        attrs = [(u, v, Q_ONE / 65536) for u, v in attrs]
    planes = [Plane(a, b, c, values) for values in zip(*attrs)]
    s, t, q = (sum(values) / 3 for values in zip(*attrs))              # at the middle
    most = 0.0
    for axis in ("per_x", "per_y"):
        s_step, t_step, q_step = (getattr(plane, axis) * SUB for plane in planes)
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
    mip levels: half as wide and half as high each time, but not less than
    1, down to 1 x 1."""
    width, height = sides(size)
    out = [(width, height)]
    while levels and (width, height) != (1, 1):
        width, height = max(width // 2, 1), max(height // 2, 1)
        out.append((width, height))
    return out


def argb1555(r, g, b, a=255):
    """A texel of an "argb1555" texture: red, green and blue 0..255 (their
    upper five bits are kept), and one bit of alpha: opaque if `a` is 128
    or more, transparent otherwise. For cut-outs. (A transparent texel's
    colour still counts: with bilinear filtering it is mixed into the
    texels next to it, so give it the colour of its opaque neighbours, not
    black.)"""
    return (1 << 15 if a >= 128 else 0) | (r >> 3) << 10 | (g >> 3) << 5 | b >> 3


def argb4444(r, g, b, a=255):
    """A texel of an "argb4444" texture: red, green, blue and alpha 0..255,
    of which the upper four bits each are kept. For what has soft edges or
    is translucent in places: smoke, a glow, a decal."""
    return (a >> 4) << 12 | (r >> 4) << 8 | (g >> 4) << 4 | b >> 4


# For each texel format: how many bits alpha, red, green and blue have, from the top of the word down.
TEXEL_BITS = {"rgb565": (0, 5, 6, 5), "argb1555": (1, 5, 5, 5), "argb4444": (4, 4, 4, 4)}


def texture_words(rows, size=None, levels=True, format="rgb565", premultiplied=False):
    """A texture's words as the FPGA wants them in the memory, to be written
    at an address that is a multiple of 64: the picture in the FPGA's order
    (see place_in), followed, with `levels`, by its mip levels, each in
    that order too: half the size, a quarter, ... down to one texel, as
    Raster.texture takes them with levels=True. `rows` are rows of 16-bit
    colours, or all the words in one list, row after row, with `size`. A
    texel of a mip level is the mean of those it covers (four, or two
    where the picture is down to one row or column), worked out with
    fractions and rounded for each level alone, so the rounding does not
    add up from level to level.

    `format`, one of TEX_FORMATS, says what the words are: RGB565, or with
    alpha ARGB1555 or ARGB4444 (see argb1555, argb4444). In a texture with
    alpha a mip level's texel has the mean alpha of those it covers
    (with one bit: opaque if at least half of them are), and its colour is
    their mean weighted by their alpha (plain if all are transparent), so
    that the colour behind a cut-out's holes does not show at its edges.

    `premultiplied`, for a texture with alpha: every texel's colour, of
    the picture and of each mip level, is multiplied by its alpha (as the
    word keeps it), for Raster.blend(mode="premultiplied"). `rows` are
    given as ever, not multiplied. Or "given": the rows' colours are
    multiplied already, by whoever made them (a texel may then have a
    colour and no alpha: light that is added), and a mip level's texel is
    the plain mean of those it covers."""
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

    def mean(texels):
        cover = sum(texel[3] for texel in texels)
        weights = [texel[3] if cover and premultiplied != "given" else 1 for texel in texels]
        return (*(sum(texel[part] * weight for texel, weight in zip(texels, weights)) / sum(weights) for part in range(3)),
                cover / len(texels))

    bits = TEXEL_BITS[format]
    shifts = [sum(bits[part + 1:]) for part in range(4)]

    def unpack(word):
        a, r, g, b = (((word >> shift) & ((1 << n) - 1)) / ((1 << n) - 1) if n else 1 for shift, n in zip(shifts, bits))
        return r, g, b, a

    def pack(r, g, b, a):
        a = a >= 0.5 if bits[0] == 1 else a                     # (one bit: at least half)
        return sum(round(part * ((1 << n) - 1)) << shift for part, shift, n in zip((a, r, g, b), shifts, bits))

    def pack_out(r, g, b, a):
        if premultiplied in (False, "given"):
            return pack(r, g, b, a)
        kept = (a >= 0.5) if bits[0] == 1 else round(a * ((1 << bits[0]) - 1)) / ((1 << bits[0]) - 1) if bits[0] else 1
        return pack(r * kept, g * kept, b * kept, a)

    # Red, green, blue and alpha as fractions.
    level = [unpack(word) for word in words]
    out = in_order([pack_out(*texel) for texel in level] if premultiplied is True else words, width, height)
    for half_w, half_h in level_sizes((width, height), levels)[1:]:
        across, down = width // half_w, height // half_h      # texels of the level before under each: 2 or 1
        level = [mean([level[(down * y + dy) * width + across * x + dx] for dy in range(down) for dx in range(across)])
                 for y in range(half_h) for x in range(half_w)]
        out += in_order([pack_out(*texel) for texel in level], half_w, half_h)
        width, height = half_w, half_h
    return out


def triangle_words(a, b, c, colors=None, uvs=None, height=1024, ws=None, wrap=None, mip=None, fpga_setup=False,
                   uvs2=None, wrap2=None):
    """The parameter words for a triangle, or None if it has no pixels.
    Vertices are (x, y, z) with x and y in sub-pixels; `colors` are three
    (red, green, blue), 0..255 each, for a colour per vertex, or with
    `fpga_setup` (red, green, blue, alpha); `uvs` are three
    (u, v) in texels, for a textured triangle; `ws` with them are the three
    distances from the eye, for perspective (`wrap`: see perspective_values);
    `mip` with them is a number for a triangle drawn with the texture's
    mip levels, 0 normally (the `bias` of mip_base).
    Rows outside 0..height-1 are left out here; the FPGA leaves out what is
    beyond the left and right.

    The edge parameters are whole-number arithmetic: which pixels a triangle
    has is exact. The interpolants are worked out in 64-bit floating point
    (see above class Plane).

    `fpga_setup`: the list for the mode with MODE_SETUP, in which the FPGA
    does the triangle setup: the three vertices' x and y, top to bottom,
    then each attribute as it is at the top, the middle and the bottom
    vertex. Depth, one word a vertex; colour, two words a vertex (red and
    green, then alpha and blue; all to the nearest whole number); u and
    v, or S, T and Q, each rounded to 2**-16, two words a vertex, low half
    first. There is no word for the triangle LOD: the FPGA makes it.

    `uvs2`, with `uvs`: the three (u, v) in a second texture, in texels of
    that (`wrap2`: its size, as `wrap`). Their words are the list's last, in
    both forms of it, and are made as those of u and v."""
    for v in (a, b, c):
        if not (abs(v[0]) <= MAX_COORD and abs(v[1]) <= MAX_COORD and 0 <= v[2] <= 65535):
            raise ValueError(f"vertex {v} is out of range")
    if colors:
        check_colours(colors)
        if len(colors[0]) == 4 and not fpga_setup:
            raise ValueError('a list of gradients ("pc_setup") has no words for an alpha at each vertex')
    uvs2 = uvs2 if uvs else None
    for given in (uvs, uvs2):
        if given and not all(abs(part) <= MAX_UV for uv in given for part in uv):
            raise ValueError(f"texture coordinates {given} are out of range")

    still = bool(uvs) and tuple(uvs[0]) == tuple(uvs[1]) == tuple(uvs[2])     # the texture does not move: for mip_base

    # With perspective, S, T and Q take the place of u and v.
    if uvs and ws:
        uvs = list(zip(*perspective_values(uvs, ws, wrap)))
        if uvs2:
            uvs2 = list(zip(*perspective_values(uvs2, ws, wrap2)[:2]))        # (Q is the same)

    # Each vertex with its attributes, sorted from top to bottom.
    given = [(tuple(v), tuple(colors[i]) if colors else (), tuple(uvs[i]) if uvs else (), tuple(uvs2[i]) if uvs2 else ())
             for i, v in enumerate((a, b, c))]
    given.sort(key=lambda v: (v[0][1], v[0][0]))
    (a, colour_a, uv_a, uv2_a), (b, colour_b, uv_b, uv2_b), (c, colour_c, uv_c, uv2_c) = given
    area2 = (b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1])
    if area2 == 0:
        return None                                            # degenerate: no area, no pixels

    top, bottom = max(first_row(a[1]), 0), min(first_row(c[1]), height)
    if top >= bottom:
        return None
    middle = min(max(first_row(b[1]), top), bottom)            # the first row of the second short edge

    # The long edge runs from the top vertex to the bottom one. area2 > 0: the
    # middle vertex is to its right, so the long edge is the left one and the
    # FPGA walks to the right from it; otherwise it walks to the left.
    to_the_left = area2 < 0
    if fpga_setup:
        words = [part & M16 for vert in (a, b, c) for part in vert[:2]]
        words += [round(vert[2]) for vert in (a, b, c)]
        if colour_a:
            for colour in (colour_a, colour_b, colour_c):
                words += colour_words(colour)

        def at_vertices(one, two, three):                                                      # u, v; or S, T, Q
            for values in zip(one, two, three):
                for value in values:
                    whole = math.floor(value * 65536 + 0.5)
                    words.extend((whole & M16, (whole >> 16) & M16))

        at_vertices(uv_a, uv_b, uv_c)
        at_vertices(uv2_a, uv2_b, uv2_c)
        return words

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
        words.append(mip_base(a, b, c, (uv_a, uv_b, uv_c), mip, still))
    for part in range(len(uv2_a)):                                                             # the second texture's
        words += Plane(a, b, c, (uv2_a[part], uv2_b[part], uv2_c[part])).words(x_first, top, step, bias=0)
    return words


Texture = collections.namedtuple("Texture", "base size levels format", defaults=("rgb565",))
Texture.__doc__ = """A texture in the memory: its address, its size (texels
a side, or (width, height) if it is not square), whether its mip levels
follow it, and its texel format (one of TEX_FORMATS)."""


def texture_room(size, levels=True):
    """The words that a texture takes in the memory, in whole blocks."""
    words = sum(width * height for width, height in level_sizes(size, levels))
    return -(-words // TEX_BLOCK) * TEX_BLOCK


class Textures:
    """Where textures go in the memory: one right after the other from
    `start` (rounded up to a block), each from a new block. So their blocks
    have numbers that follow each other, and as long as there are no more of
    them than the FPGA's texture cache keeps (CACHE_BLOCKS; see `crowded`),
    no two want the same place there.

    Where pixels have two textures (Raster.texture2), each of the two has
    half of the cache. `second=True` says of a texture that it is for that:
    only `crowded` asks. Textures of the same kind are best put in one after
    the other, not the two kinds in turn."""

    def __init__(self, raster, start):
        self.raster = raster
        self.start = self.next = -(-start // TEX_BLOCK) * TEX_BLOCK
        self.all = []
        self.seconds = []       # those of them that are for Raster.texture2

    def room(self, size, levels=True, format="rgb565", second=False):
        """Room for a texture of `size` texels a side, or of (width,
        height), and with `levels` its mip levels. Nothing is written:
        for a texture that is drawn (Raster.target, Raster.make_levels)."""
        width, height = sides(size)
        texture = Texture(self.next, width if width == height else (width, height), bool(levels), format)
        self.next += texture_room(size, levels)
        self.all.append(texture)
        if second:
            self.seconds.append(texture)
        return texture

    def add(self, rows, size=None, levels=True, format="rgb565", premultiplied=False, second=False):
        """Put a picture into the memory as a texture (rows of 16-bit
        words, or all the words in one list with `size`), with `levels`
        its mip levels after it, and tell the FPGA that texture words
        have changed. `format`: what the words are, RGB565 or, for a
        texture with alpha, "argb1555" or "argb4444" (see argb1555,
        argb4444, and Raster.alpha_test, Raster.blend). `premultiplied`:
        its colours are multiplied by their alpha on the way, for
        Raster.blend(mode="premultiplied") ("given": they are already).
        Returns the Texture, for
        Raster.texture."""
        if format not in TEX_FORMATS:
            raise ValueError(f"a texel format is one of {', '.join(TEX_FORMATS)}")
        words = texture_words(rows, size, levels, format, premultiplied)
        texture = self.room((len(rows[0]), len(rows)) if size is None else size, levels, format, second)
        self.raster.link.mem_write(texture.base, words)
        self.raster.textures_changed()
        return texture

    @property
    def blocks(self):
        """How many of the FPGA's blocks all the textures take together."""
        return (self.next - self.start) // TEX_BLOCK

    @property
    def crowded(self):
        """True if the textures are more than the FPGA's texture cache keeps
        at a time: some then share a place, and drawing with both in turn
        fetches them again and again. It is slower, never wrong. With some
        for texture2() among them: if either kind is that for its half of the cache,
        as it is where both are drawn on the same pixels."""
        def share(textures, places):
            blocks = [n for texture in textures for n in range(
                texture.base // TEX_BLOCK, (texture.base + texture_room(texture.size, texture.levels)) // TEX_BLOCK)]
            return len({n % places for n in blocks}) < len(blocks)

        if not self.seconds:
            return self.blocks > CACHE_BLOCKS
        firsts = [texture for texture in self.all if texture not in self.seconds]
        return share(firsts, CACHE_BLOCKS // 2) or share(self.seconds, CACHE_BLOCKS // 2)


# The submission formats, how a triangle is sent: as edge parameters and each
# attribute's gradients, the triangle setup all done here (obsolete: for
# comparing with); as three vertices
# with their attributes; or as three vertices written into the FPGA's vertex
# buffer, and their indices. Each later format needs a design that has it.
FORMATS = ("pc_setup", "unindexed", "indexed")
SENT_AS = {"pc_setup": "edge parameters and gradients", "unindexed": "vertices with their attributes",
           "indexed": "indices into the vertex buffer"}


# The capabilities that a design might not have: the name of RAST_CAPS bit n is CAPABILITIES[n].
CAPABILITIES = ("edge_setup", "attr_setup", "indexed", "depth_state", "blend", "alpha_test", "scissor", "clamp",
                "blend_modes", "two_textures", "second_levels", "vertex_alpha", "color_combine", "texture_mix",
                "perspective_color")

Capabilities = collections.namedtuple("Capabilities", "version has max_texture cache_blocks vertices tex_block depth_words")
Capabilities.__doc__ = """What the design on the board is and has, as capabilities(link) reads it.
`version`: of what its registers mean (RAST_CAPS; 0: a design from before
that register, or no answer). `has`: the names of
its capabilities, of CAPABILITIES. Its sizes: `max_texture`, the largest
texture's side in texels; `cache_blocks`, the blocks of 64 words that its
texture cache keeps; `vertices`, of its vertex buffer (0: none);
`tex_block`, the words that a texture's address is a multiple of;
`depth_words`, of its depth buffer."""


def capabilities(link):
    """What the design on the board is and has: a Capabilities. Three
    registers are read and nothing is written."""
    caps, limits = link.read(RAST_CAPS), link.read(RAST_LIMITS)
    has = frozenset(name for bit, name in enumerate(CAPABILITIES) if caps >> bit & 1)
    return Capabilities(caps >> 24, has, 1 << (limits & 15), 1 << (limits >> 4 & 15),
                        1 << (limits >> 8 & 15) if "indexed" in has else 0, 1 << (limits >> 12 & 15),
                        link.read(RAST_DEPTH_WORDS))


def wrong_version(caps):
    """What to say if the design on the board has registers that mean
    something else than this library takes them for, or None."""
    if caps.version == VERSION:
        return None
    return (f"the design on the board has version {caps.version} of the rasteriser's registers, and this library is for "
            f"version {VERSION}: load a bitstream of the same age")


def format_of(link):
    """The last of FORMATS that the design on the board has: "indexed" if
    it has a vertex buffer (docs/vertex-buffer.md), else "unindexed".
    RuntimeError for a design of another version, which would take what is
    sent for something else."""
    caps = capabilities(link)
    if wrong_version(caps):
        raise RuntimeError(wrong_version(caps))
    return "indexed" if "indexed" in caps.has else "unindexed"


def has_depth_state(link):
    """Whether the design on the board has the register RAST_DEPTH: a depth
    compare function, a depth clear value and depth-only drawing."""
    return "depth_state" in capabilities(link).has


def has_blend(link):
    """Whether the design on the board has the register RAST_BLEND: alpha
    blending."""
    return "blend" in capabilities(link).has


def has_alpha_test(link):
    """Whether the design on the board has the register RAST_ALPHA_TEST: the
    alpha test, and with it textures with alpha and an alpha for each pixel
    in blending."""
    return "alpha_test" in capabilities(link).has


def has_scissor(link):
    """Whether the design on the board has the scissor rectangle
    (RAST_SCISSOR_MIN and RAST_SCISSOR_MAX)."""
    return "scissor" in capabilities(link).has


def has_clamp(link):
    """Whether the design on the board can clamp texture coordinates
    (RAST_TEX_SIZE bits 11 and 12)."""
    return "clamp" in capabilities(link).has


def has_blend_modes(link):
    """Whether the design on the board has the multiplying and the
    premultiplied blend modes (RAST_BLEND bit 10)."""
    return "blend_modes" in capabilities(link).has


def has_two_textures(link):
    """Whether the design on the board can draw a second texture on every
    pixel (Raster.texture2)."""
    return "two_textures" in capabilities(link).has


def has_second_levels(link):
    """Whether the design on the board can draw the second texture with mip
    levels, and with trilinear filtering."""
    return "second_levels" in capabilities(link).has


def has_vertex_alpha(link):
    """Whether the design on the board takes an alpha at each vertex."""
    return "vertex_alpha" in capabilities(link).has


def has_color_combine(link):
    """Whether the design on the board can combine a texture and the
    triangle's colour in other ways than their product (Raster.color_combine)."""
    return "color_combine" in capabilities(link).has


def has_texture_mix(link):
    """Whether the design on the board can mix two textures by an alpha
    (Raster.texture2, the last two of TEXTURE_COMBINES)."""
    return "texture_mix" in capabilities(link).has


def has_perspective_color(link):
    """Whether the design on the board can draw the vertices' colours and
    alpha in perspective (Raster.perspective_color)."""
    return "perspective_color" in capabilities(link).has


def has_alpha(colours):
    """Whether these vertex colours (None: there are none) have an alpha, all of them."""
    return bool(colours) and all(colour is not None and len(colour) == 4 for colour in colours)


def capabilities_text(caps):
    """A Capabilities, for reading."""
    lines = [f"rasteriser: version {caps.version}" + (f": NOT this library's, which is {VERSION}" if wrong_version(caps) else "")]
    lines += [f"  {'yes' if name in caps.has else 'no ':3}  {name}" for name in CAPABILITIES]
    lines.append(f"  textures up to {caps.max_texture} x {caps.max_texture}, at multiples of {caps.tex_block} words; "
                 f"the cache keeps {caps.cache_blocks} blocks")
    lines.append(f"  vertex buffer: {caps.vertices} vertices; depth buffer: {caps.depth_words} words")
    return "\n".join(lines)


class Raster:
    def __init__(self, link, base=0, width=320, height=240, fmt=None):
        """Draws triangles into the surface of `width` x `height` pixels at
        memory word address `base`. `link` is anything with write(addr,
        value) and read(addr); write_block(addr, values) is used if there.
        `fmt`: the submission format, how triangles are sent, one of
        FORMATS; None: the design is asked, and it is the last of them
        that the design has (format_of). send_as() changes it."""
        self.link = link
        self._sent = {}
        self._mode = MODE_DEPTH_TEST | MODE_DEPTH_WRITE
        self._depth_func, self._depth_only, self._depth_clear = "less", False, DEPTH_FAR
        self._blend = 255    # RAST_BLEND as it is: blending off, alpha 255
        self._alpha = DEPTH_FUNCS.index("always") << ALPHA_FUNC_SHIFT     # RAST_ALPHA_TEST as it is: every pixel passes
        self._combine = 0    # RAST_COMBINE as it is: the texture times the triangle's colour, both with their alphas
        self._tex_size = None
        self._tex_levels = False
        self._tex_format = "rgb565"
        self._tex_clamp = (False, False)   # u, v: clamped at the texture's edges
        self._tex2_size = None            # the second texture's (width, height); None: there is none
        self._tex2_clamp = (False, False)
        self._tex2_levels = False
        self._second_levels = None    # has_second_levels(link), once it has been asked
        self._mip2, self._level2 = 0, None    # as the next two, for the second texture
        self._mip = 0        # what is added to the LOD, or None for no mip levels
        self._level = None   # the mip level to draw from whatever the size, see mip()
        self._drawn = False  # triangles have gone to a surface in Morton order: a texture has changed
        self._pause = 0      # seconds to wait after each triangle, see slow()
        self._indexed = False   # triangle() writes its vertices into the vertex buffer and draws them by indices
        self._loaded = {}       # what load_vertices() has written: index -> Vertex
        self._vtx_addr = None   # the index of the vertex that the FPGA writes next, if known
        self._next = 0       # the index of the next three vertices that triangle() writes
        self._near_plane = 1.0  # see near_plane()
        self._persp_color = False    # see perspective_color()
        self._has_persp_color = None  # has_perspective_color(link), once it has been asked
        self.triangles = 0   # sent so far (those with no pixels are not sent)
        self.width, self.height, self.morton = width, height, False
        # Whatever a program before this one left in the FPGA's parameter
        # list (it may have been stopped halfway through a triangle) would
        # be taken for the start of this one's first triangle: any write
        # to the control register starts the list afresh.
        link.write(RAST_CTRL, 0)
        self.target(base, width, height)
        self.send_as(fmt or format_of(link))     # (writes the mode)
        self._set_depth()    # (a design without the register takes no notice)
        self._set(RAST_BLEND, self._blend)
        self._set(RAST_ALPHA_TEST, self._alpha)
        self._set(RAST_COMBINE, self._combine)     # (nor one without that)
        self._set_lod()
        self.scissor()

    def scissor(self, x0=None, y0=0, x1=1024, y1=1024):
        """The scissor rectangle: from now on pixels are drawn only in
        columns `x0` to `x1` - 1 and rows `y0` to `y1` - 1 of the surface
        (0 to 1024 each). Without arguments: no rectangle, the whole surface
        again. It stays when the surface changes (target()), and the depth
        buffer's clear takes no notice of it. (A design without the
        registers draws everywhere: has_scissor(link) says whether.)"""
        if x0 is None:
            x0, y0, x1, y1 = 0, 0, 1024, 1024
        if not all(0 <= value <= 1024 for value in (x0, y0, x1, y1)):
            raise ValueError("a scissor rectangle is within 0 to 1024 each way")
        self._set(RAST_SCISSOR_MIN, y0 << 16 | x0)
        self._set(RAST_SCISSOR_MAX, y1 << 16 | x1)

    def _set_depth(self):
        self._set(RAST_DEPTH, (DEPTH_ONLY if self._depth_only else 0)
                  | DEPTH_FUNCS.index(self._depth_func) << DEPTH_FUNC_SHIFT | self._depth_clear)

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

        Or a texture: target(a Texture) draws into it (not into its mip
        levels: make_levels() does those afterwards). `morton` is what that
        sets: the surface's sides are powers of two, and its pixels are in
        Morton order, as a texture's texels are, and not row after row. When
        the drawing then goes somewhere else again, the FPGA is told that a
        texture has changed. The depth buffer is one for all surfaces, as
        ever: clear it when going from one to another."""
        if isinstance(base, Texture):
            (width, height), base, morton = sides(base.size), base.base, True
        width = self.width if width is None else width
        height = self.height if height is None else height
        if morton and (width & (width - 1) or height & (height - 1) or not width or not height):
            raise ValueError("a surface in Morton order has sides that are powers of two")
        if self._drawn:
            self.textures_changed()
        self.base, self.width, self.height, self.morton = base, width, height, bool(morton)
        self._set(RAST_DST_BASE, base)
        self._set(RAST_DST_SIZE, self.height << 16 | self.width)
        self._set_mode((MODE_MORTON,), (morton,))

    def depth(self, test=True, write=True, func=None, only=None):
        """Whether pixels are compared with the depth buffer, and whether
        drawn pixels put their depth into it.
        `func`: the depth compare function, one of DEPTH_FUNCS: with the
        test on, a pixel is drawn if its depth is "less" than the depth
        buffer's value there (nearer: what the FPGA starts with), "lequal"
        (less or equal: for a second pass over the same triangles),
        "equal", "greater", "gequal", "notequal", "always" or "never".
        `only`: pixels that pass put their depth into the buffer and leave
        the surface's colour as it is (a depth-only pass).
        `func` and `only` stay as they were unless given. For a design that
        has the register (has_depth_state(link) says whether): one
        without it draws as if "less" and not `only`."""
        if func is not None:
            if func not in DEPTH_FUNCS:
                raise ValueError(f"a depth compare function is one of {', '.join(DEPTH_FUNCS)}")
            self._depth_func = func
        if only is not None:
            self._depth_only = bool(only)
        self._set_depth()
        self._set_mode((MODE_DEPTH_TEST, MODE_DEPTH_WRITE), (test, write))

    def send_as(self, fmt):
        """Send triangles in the submission format `fmt`, one of FORMATS,
        from now on, for a design that has it (format_of(link) says).
        "unindexed" is 34 words a triangle with one texture and everything
        on; "pc_setup", which is obsolete, 62. (With "indexed", triangle()
        writes its three vertices into the FPGA's vertex buffer and draws
        them by their indices: nothing is shared, but it is drawn that way.
        load_vertices() and draw_indexed() are there for sharing.)"""
        if fmt not in FORMATS:
            raise ValueError(f"a submission format is one of {', '.join(FORMATS)}")
        self._set_mode((MODE_SETUP,), (fmt != "pc_setup",))
        self._indexed = fmt == "indexed"

    @property
    def indexed(self):
        """Whether triangles go as vertices in the vertex buffer and their
        indices (send_as("indexed")). A program that has vertices to share
        then does better with load_vertices() and draw_indexed() than with
        triangle()."""
        return self._indexed

    def alloc_vertices(self, count):
        """The first of `count` indices in a row that triangle() will not
        take for its own vertices (it takes three for each triangle, round
        and round all 256), for load_vertices()."""
        if not 0 < count <= VTX_COUNT:
            raise ValueError(f"1 to {VTX_COUNT} vertices")
        first = self._next
        self._next = (self._next + count) % VTX_COUNT
        return first

    def near_plane(self, distance):
        """The distance from the eye that no vertex given to load_vertices()
        is nearer than (1 at first): a vertex there is stored with
        1/w = 2**31, one twice as far with half that. Vertices up to some
        thousand times as far keep enough of 1/w (4,096 times: 19 bits).
        Vertices loaded before are not changed: set it before the first."""
        if distance <= 0:
            raise ValueError("the near plane's distance is above 0")
        self._near_plane = float(distance)

    def perspective_color(self, on=True):
        """The vertices' colours, and their alpha, in perspective, as the
        texture is: for large triangles seen at an angle, on which a colour
        otherwise moves against the texture, and a seam shows between two
        triangles. Off at first. It is for indexed triangles, from triangle()
        in the "indexed" format or from draw_indexed(), that have colours and
        distances (`ws`), with or without texture; the others are drawn as
        ever. No clock a pixel; a triangle's setup takes some more.

        Returns whether it is on now: a design without it
        (has_perspective_color(link)) goes on with linear colour.

        Set it before load_vertices(): vertices without texture coordinates
        that were loaded while it was off have no distance, and their
        triangles stay linear."""
        if on and self._has_persp_color is None:
            self._has_persp_color = has_perspective_color(self.link)      # (once: a question waits for all the drawing before it)
        self._persp_color = bool(on) and self._has_persp_color
        return self._persp_color

    def _block(self, addr, words):
        if hasattr(self.link, "write_block"):
            self.link.write_block(addr, words)
        else:
            for word in words:
                self.link.write(addr, word)

    def _block_of(self, addr, array):
        """_block() for a flat numpy array, as such if the link takes it."""
        self._block(addr, array if getattr(self.link, "takes_arrays", False) else array.tolist())

    def _load_vertices(self, first, verts):
        """Write Vertices, which all have the same attributes, from index
        `first` on."""
        if not verts:
            return
        has = verts[0]
        # (1/w without texture is there only for colour in perspective: the FPGA expects it only with that bit.)
        self._set_mode((MODE_SHADE, MODE_TEXTURE, MODE_PERSP, MODE_TWO_TEXTURES, MODE_VERTEX_ALPHA, MODE_PERSP_COLOR),
                       (has.colour is not None, has.u is not None, has.w is not None, has.u2 is not None, has_alpha([has.colour]),
                        self._persp_color and has.colour is not None and has.w is not None))
        first %= VTX_COUNT
        if self._vtx_addr != first:
            self.link.write(RAST_VTX_ADDR, first)
        self._block(RAST_VTX_DATA, [word for vert in verts for word in vertex_words(vert)])
        self._loaded.update(((first + i) % VTX_COUNT, vert) for i, vert in enumerate(verts))
        self._vtx_addr = (first + len(verts)) % VTX_COUNT

    def load_vertices(self, first, points, colors=None, uvs=None, ws=None, uvs2=None):
        """Write vertices into the FPGA's vertex buffer, at indices `first`,
        `first` + 1 and so on (after 255 comes 0). `points` are (x, y, z)
        as for triangle(); `colors`, `uvs` and `ws`, if given, have one
        entry for each: (red, green, blue), 0..255, or for all of them
        (red, green, blue, alpha), see blend(); the texture
        coordinates, (u, v) in texels; the distance from the eye, not nearer
        than near_plane() says. A vertex stays as it is until it is written
        again, and draw_indexed() draws triangles of them. `uvs2`, with
        `uvs`: the texture coordinates in the second texture (see texture2()),
        for a design that has two textures a pixel.

        With `ws` (perspective), u and v are within 2,048 texels of 0: they
        are not moved by whole textures here, as triangle() does it, since
        a vertex has the same texture coordinates in all its triangles."""
        points = list(points)
        if any(given is not None and len(given) != len(points) for given in (colors, uvs, ws, uvs2)):
            raise ValueError("one entry for each vertex")
        if uvs is None:
            uvs2 = None
            if colors is None or not self._persp_color:
                ws = None
        if colors is not None:
            check_colours(colors)
        verts = []
        for i, (x, y, z) in enumerate(points):
            near = None
            if ws is not None:
                if ws[i] < self._near_plane:
                    raise ValueError(f"a vertex at distance {ws[i]} is nearer than the near plane, {self._near_plane}")
                near = round(Q_NEAR * self._near_plane / ws[i])
            verts.append(make_vertex((round(x * SUB), round(y * SUB), round(z)),
                                       [round(part) for part in colors[i]] if colors is not None else None,
                                       [round(part * 256) / 256 for part in uvs[i]] if uvs is not None else None, near,
                                       [round(part * 256) / 256 for part in uvs2[i]] if uvs2 is not None else None))
        self._load_vertices(first, verts)

    def draw_indexed(self, indices, topology="list", cull=None, color=0xFFFF):
        """Draw indexed triangles: `indices` are the indices of vertices in
        the vertex buffer, and `topology` says how they make triangles:
        "list", every three are one; "strip", each with the two before it;
        "fan", each with the first and the one before it. Returns how many.

        What is drawn goes by the attributes that the vertices were loaded
        with: colours, the texture, perspective, the second texture (if there
        is one: see texture2()), each if all of them have it, and the
        colours' alpha too. Without colours every triangle has `color`, 16 bits.

        `cull`: "cw" or "ccw", for back-face culling: triangles with that
        winding on the screen (clockwise or counter-clockwise, in the order
        of their indices) are not drawn (for a strip, the winding of its
        first triangle: every second one is turned over in a strip). For a
        closed solid whose faces are all given with the same winding, that
        is the faces on its far side."""
        indices = [index % VTX_COUNT for index in indices]
        triangles = primitives(indices, topology)
        if not triangles:
            return 0
        missing = [index for index in indices if index not in self._loaded]
        if missing:
            raise ValueError(f"vertex {missing[0]} has not been loaded")
        used = [self._loaded[index] for index in indices]
        shade = all(vert.colour is not None for vert in used)
        texture = all(vert.u is not None for vert in used)
        near = all(vert.w is not None for vert in used)
        persp_color = self._persp_color and shade and near
        persp = (texture or persp_color) and near
        two = texture and self._tex2_size is not None and all(vert.u2 is not None for vert in used)
        mip = self._mip if texture and (self._tex_levels or two and self._tex2_levels) else None
        if texture:
            self._check_clamped([(vert.u / 65536, vert.v / 65536) for vert in used])
        if two:
            self._check_clamped([(vert.u2 / 65536, vert.v2 / 65536) for vert in used], self._tex2_clamp)
        if not shade:
            self._set(RAST_COLOR, color & M16)
        self._set_mode((MODE_SHADE, MODE_TEXTURE, MODE_PERSP, MODE_MIP, MODE_TWO_TEXTURES, MODE_VERTEX_ALPHA, MODE_PERSP_COLOR),
                       (shade, texture, persp, mip is not None, two, has_alpha([vert.colour for vert in used]), persp_color))
        self._set(RAST_PRIM, PRIMS[topology] | {None: 0, "cw": PRIM_CULL, "ccw": PRIM_CULL | PRIM_CULL_CCW}[cull])
        words = [index | (INDEX_RESTART if at == 0 else 0) for at, index in enumerate(indices)]
        self._block(RAST_INDEX, words)
        self.triangles += len(triangles)
        self._drawn = self._drawn or self.morton
        if self._pause:
            self.sync()
            time.sleep(self._pause)
        return len(triangles)

    def send_batch(self, rows, indices, topology="list", shade=False, texture=False, two=False, alpha=False, color=0xFFFF):
        """Load up to 256 vertices and draw triangles of them, in perspective: the fast way, for a program that has its
        vertices in numpy arrays. `rows` are rows of a vertex_table(), and `indices` count them from 0. `topology`: "list"; "strip" or
        "fan", where an index with INDEX_RESTART begins a new one (as the first does by itself). The vertices all have the attributes
        named: `shade`, colours (with `alpha`, that too), else `color` for all; `texture`; `two`, the second texture as well.
        Nothing is culled. Returns how many triangles.

        The vertex buffer is used round and round: what load_vertices() put there is lost."""
        import numpy as np
        indices = np.array(indices, dtype=np.uint16)
        if not len(indices):
            return 0
        places = indices & ~np.uint16(INDEX_RESTART)
        if len(rows) > VTX_COUNT or places.max() >= len(rows):
            raise ValueError(f"a batch has {VTX_COUNT} vertices at most, and its indices are of them")
        two = two and texture and self._tex2_size is not None
        mip = texture and self._mip is not None and (self._tex_levels or two and self._tex2_levels)
        persp_color = self._persp_color and shade
        if not shade:
            self._set(RAST_COLOR, color & M16)
        self._set_mode((MODE_SHADE, MODE_TEXTURE, MODE_PERSP, MODE_MIP, MODE_TWO_TEXTURES, MODE_VERTEX_ALPHA, MODE_PERSP_COLOR),
                       (shade, texture, texture or persp_color, mip, two, shade and alpha, persp_color))
        self._set(RAST_PRIM, PRIMS[topology])
        columns = [0, 1, 2]
        for on, more in ((shade, TABLE_COLOUR), (texture, TABLE_UV), (texture or persp_color, TABLE_W), (two, TABLE_UV2)):
            columns += more if on else ()
        self._loaded.clear()
        if self._vtx_addr != self._next:
            self.link.write(RAST_VTX_ADDR, self._next)
        self._block_of(RAST_VTX_DATA, rows[:, columns].ravel())
        words = (places + self._next) % VTX_COUNT | indices & INDEX_RESTART
        words[0] |= INDEX_RESTART
        self._block_of(RAST_INDEX, words)
        self._next = self._vtx_addr = (self._next + len(rows)) % VTX_COUNT
        triangles = len(words) // 3 if topology == "list" else len(words) - 2 * int(np.count_nonzero(words & INDEX_RESTART))
        self.triangles += triangles
        self._drawn = self._drawn or self.morton
        return triangles

    def draw_polygons(self, table, counts, shade=False, texture=False, two=False, alpha=False, color=0xFFFF):
        """Draw many convex polygons in perspective, each as a fan of
        triangles: the fast way, for a program that has its vertices in
        numpy arrays. `table` is from vertex_table(), and `counts` says how many
        of its rows each polygon has (3 to 256). They all have the attributes named: `shade`, colours
        (with `alpha`, that too), else `color` for all; `texture`; `two`, the
        second texture as well. Returns how many triangles.

        The vertex buffer is used round and round: a vertex that
        load_vertices() put there is lost, unless it is loaded again."""
        import numpy as np
        counts = np.asarray(counts)
        if not len(counts):
            return 0
        if counts.min() < 3 or counts.max() > VTX_COUNT:
            raise ValueError(f"a polygon has 3 to {VTX_COUNT} vertices")
        two = two and texture and self._tex2_size is not None
        mip = texture and self._mip is not None and (self._tex_levels or two and self._tex2_levels)
        persp_color = self._persp_color and shade
        if not shade:
            self._set(RAST_COLOR, color & M16)
        self._set_mode((MODE_SHADE, MODE_TEXTURE, MODE_PERSP, MODE_MIP, MODE_TWO_TEXTURES, MODE_VERTEX_ALPHA, MODE_PERSP_COLOR),
                       (shade, texture, texture or persp_color, mip, two, shade and alpha, persp_color))
        self._set(RAST_PRIM, PRIMS["fan"])
        columns = [0, 1, 2]
        for on, more in ((shade, TABLE_COLOUR), (texture, TABLE_UV), (texture or persp_color, TABLE_W), (two, TABLE_UV2)):
            columns += more if on else ()
        words = table[:, columns]
        ends = np.cumsum(counts)
        first = begin = 0                                      # the polygon and the vertex that the next batch begins with
        while first < len(counts):
            last = int(np.searchsorted(ends, begin + VTX_COUNT, side="right"))
            end = int(ends[last - 1])
            if self._vtx_addr != self._next:
                self.link.write(RAST_VTX_ADDR, self._next)
            self._block_of(RAST_VTX_DATA, words[begin:end].ravel())
            indices = (self._next + np.arange(end - begin)) % VTX_COUNT
            for index in indices.tolist():
                self._loaded.pop(index, None)
            indices[np.append(0, ends[first:last - 1] - begin)] |= INDEX_RESTART
            self._block_of(RAST_INDEX, indices)
            self._next = self._vtx_addr = (self._next + end - begin) % VTX_COUNT
            first, begin = last, end
        triangles = int(counts.sum()) - 2 * len(counts)
        self.triangles += triangles
        self._drawn = self._drawn or self.morton
        return triangles

    def texture(self, base, size=None, filter=None, levels=False, format="rgb565", clamp=False):
        """Draw textured triangles with a Texture (from Textures), or with
        the picture of `size` x `size` words (or of `size`'s width x height)
        at memory address `base`, a multiple of 64, where it is as
        texture_words makes it.
        `filter`: see filter(). `levels`: its mip levels follow it
        there, and triangles are drawn with them: see mip(). `format`: what
        its words are, one of TEX_FORMATS; "argb1555" and "argb4444" are
        textures with alpha, see alpha_test() and blend(). `clamp`: its
        coordinates are clamped at its edges and do not wrap around: the
        picture is there once, and beyond an edge it goes on in that edge's
        texels (for sprites, signs, a sky: with bilinear filtering a
        repeating texture shows a line of the opposite edge along each
        edge). True for both, or (for u, for v). Clamped coordinates are
        within 2,048 texels of 0. Going from one texture to another costs
        nothing."""
        if isinstance(base, Texture):
            base, size, levels, format = base
        self._tex_clamp = self._both_ways(clamp)
        width, height = sides(size)
        if base % TEX_BLOCK:
            raise ValueError(f"a texture's address is a multiple of {TEX_BLOCK}")
        self._set(RAST_TEX_BASE, base)
        self._tex_size, self._tex_levels, self._tex_format = (width, height), bool(levels), format
        self._set_tex_size()
        if filter is not None:
            self.filter(filter)

    @staticmethod
    def _both_ways(clamp):
        return (bool(clamp), bool(clamp)) if isinstance(clamp, (bool, int)) else tuple(bool(c) for c in clamp)

    def texture2(self, base, size=None, filter=True, combine="modulate", format="rgb565", clamp=False,
                 levels=False, trilinear=False):
        """A second texture on every pixel. Triangles that are given a second
        set of texture coordinates (`uvs2`) show the two combined, each of
        red, green and blue by itself. `combine`:

          "modulate"    their product: where this one is white the texture is
                        as it is, where it is black it is black. Light maps
          "modulate2x"  twice that, stopped at white: a grey in the middle is
                        about "as it is", white twice as bright. Light maps
                        that brighten too, detail textures
          "add"         their sum, stopped at white: black changes nothing.
                        Glows, reflections
          "add_signed"  their sum less a half: a grey in the middle is about
                        "as it is", darker takes away, brighter adds. Detail
          "mix_vertex_alpha"   the first where the vertices' alpha is 0, this
                        one where it is 255, and between them evenly from
                        the one to the other: one ground turning into another.
                        `colors` are then (red, green, blue, alpha); a triangle
                        without alpha shows this texture alone
          "mix_texture_alpha"  the same by this texture's alpha ("argb1555",
                        "argb4444"): a poster, moss or a bullet hole on a wall

        The last two are for a design that has_texture_mix(link); another
        takes them for "modulate" and "modulate2x". The vertices' alpha stays
        a factor of the pixel's alpha too, which matters to blend() and
        alpha_test() only: color_combine(vertex_alpha=False) leaves it out there.

        Then as ever: times the triangle's colour (or as color_combine() says), fog, blending.

        `base` is a Texture, or an address with `size`, as for texture(),
        and `levels`, `format` and `clamp` as there. `filter`: bilinear filtering
        of this one, whatever filter() says of the other; `trilinear` the
        same, a clock a pixel more. Its alpha is used by "mix_texture_alpha"
        alone: the pixel's alpha is the first one's. It is drawn with its mip levels if
        it has them: by its own size on the screen, whatever the
        first one's (mip() has a bias for it). In the format "pc_setup", or on a design without
        them (has_second_levels(link)), it is drawn from level 0. Light maps need none.

        None in the place of `base`: no second texture (as it is at first); `uvs2`
        are then not looked at. Triangles without `uvs2` are drawn as ever,
        and cost what they did.

        For a design that has it: has_two_textures(link) says whether. When
        several light maps are parts of one texture, give each its first
        texel again before the first, in both directions (docs/two-textures.md):
        a coordinate can come out a sixteenth of a texel too small."""
        if combine not in TEXTURE_COMBINES:
            raise ValueError(f"textures are combined by one of {', '.join(TEXTURE_COMBINES)}")
        if base is None:
            self._tex2_size = None
            return
        if isinstance(base, Texture):
            base, size, levels, format = base
        width, height = sides(size)
        if base % TEX_BLOCK:
            raise ValueError(f"a texture's address is a multiple of {TEX_BLOCK}")
        if levels and self._second_levels is None:
            self._second_levels = has_second_levels(self.link)
        self._tex2_levels = bool(levels and self._second_levels)
        self._tex2_size, self._tex2_clamp = (width, height), self._both_ways(clamp)
        self._set(RAST_TEX2_BASE, base)
        self._set(RAST_TEX2_SIZE, width.bit_length() - 1 | (height.bit_length() - 1) << 4
                  | TEX_FORMATS.index(format) << TEX_FORMAT_SHIFT
                  | (TEX_CLAMP_U if self._tex2_clamp[0] else 0) | (TEX_CLAMP_V if self._tex2_clamp[1] else 0)
                  | (TEX_LEVELS if self._tex2_levels else 0) | (TEX2_TRILINEAR if self._tex2_levels and trilinear else 0)
                  | (TEX2_FILTER if filter else 0) | TEXTURE_COMBINES.index(combine) << TEX2_COMBINE_SHIFT)

    def color_combine(self, mode="modulate", texture_alpha=None, vertex_alpha=True):
        """How a texture (or the two together, as texture2() combined them)
        is put together with the triangle's colour, `color` or the vertices'
        `colors`; each of red, green and blue by itself. `mode`:

          "modulate"    their product, as it is at first: white leaves the
                        texture as it is, and nothing gets brighter
          "modulate2x"  twice that, stopped at white: a grey in the middle is
                        about "as it is", white twice as bright
          "add"         their sum, stopped at white: black changes nothing.
                        Highlights, and a thing that flashes white
          "add_signed"  their sum less a half: a grey in the middle is about
                        "as it is"
          "decal"       the texture where it is opaque and the triangle's
                        colour where it is transparent, and between them by
                        the texture's alpha: for a texture with alpha
                        ("argb1555", "argb4444"). A logo on paint

        `texture_alpha`: whether the texture's alpha is a factor of the
        pixel's alpha, for blend() and alpha_test(). None: it is, but for
        "decal", where it has said already how much of the texture there is.
        `vertex_alpha`: the same for the alpha at the vertices.

        It stays until the next call. Triangles without texture take no notice
        of the mode. For a design that has it: has_color_combine(link) says
        whether; another multiplies."""
        if mode not in COLOR_COMBINES:
            raise ValueError(f"a texture and a colour are combined by one of {', '.join(COLOR_COMBINES)}")
        if texture_alpha is None:
            texture_alpha = mode != "decal"
        self._combine = (COLOR_COMBINES.index(mode) | (0 if texture_alpha else COMBINE_NO_TEX_ALPHA)
                         | (0 if vertex_alpha else COMBINE_NO_VTX_ALPHA))
        self._set(RAST_COMBINE, self._combine)

    def _set_tex_size(self):
        width, height = self._tex_size
        self._set(RAST_TEX_SIZE, width.bit_length() - 1 | (height.bit_length() - 1) << 4
                  | (TEX_LEVELS if self._tex_levels else 0) | TEX_FORMATS.index(self._tex_format) << TEX_FORMAT_SHIFT
                  | (TEX_CLAMP_U if self._tex_clamp[0] else 0) | (TEX_CLAMP_V if self._tex_clamp[1] else 0))

    def _wrap(self):
        """The texture's width and height, for moving a triangle's u and v
        by whole textures; None for one that is clamped, which must stay
        where it is."""
        if self._tex_size is None:
            return None
        return tuple(None if clamped else side for side, clamped in zip(self._tex_size, self._tex_clamp))

    def _tex2_wrap(self):
        """The same for the second texture."""
        return tuple(None if clamped else side for side, clamped in zip(self._tex2_size, self._tex2_clamp))

    def _check_clamped(self, uvs, clamp=None):
        for at, clamped in enumerate(self._tex_clamp if clamp is None else clamp):
            if clamped and any(abs(uv[at]) > MAX_UV_CLAMP for uv in uvs):
                raise ValueError(f"clamped texture coordinates are within {MAX_UV_CLAMP} texels of 0")

    def alpha_test(self, func="gequal", ref=128):
        """The alpha test: a pixel is drawn only if its alpha passes the
        compare function `func` (one of DEPTH_FUNCS) against the reference
        value `ref`, 0 to 255: with the defaults, if its alpha is at least
        128. alpha_test(False) turns the test off (the function "always").

        A pixel's alpha is the constant alpha of blend() (255 unless set)
        times its texture's alpha there, for a texture with alpha
        (Textures.add(..., format="argb1555") or "argb4444"). In an
        "argb1555" texture that is 255 where it is opaque and 0 where it is
        transparent, and with bilinear filtering the values between along
        the border of the two, so that the border is drawn smoothly and not
        in texel-sized steps.

        For cut-outs: a fence, leaves, a grating, a sprite's outline. A pixel
        that fails writes nothing, no depth either, so cut-outs are drawn
        like opaque things: in any order, with the depth buffer, and at an
        opaque pixel's cost. With blending on as well, the test keeps the
        (nearly) transparent pixels from being read and written at all. For
        a design that has the register (has_alpha_test(link) says whether):
        one without it takes such a texture's words for RGB565 and draws every
        pixel."""
        if func is None or func is False:
            func = "always"
        if not 0 <= ref <= 255:
            raise ValueError("the alpha reference value is 0 to 255")
        self._alpha = DEPTH_FUNCS.index(func) << ALPHA_FUNC_SHIFT | int(ref)
        self._set(RAST_ALPHA_TEST, self._alpha)

    def textures_changed(self):
        """Say that texture words in the memory have been written since the
        FPGA may have fetched them: it flushes its texture cache, and
        fetches again what the next triangles need."""
        self.link.write(RAST_CTRL, CTRL_FLUSH_TEX)
        self._drawn = False

    def make_levels(self, texture):
        """Draw the mip levels of a Texture that was drawn (one that
        has room for them: Textures.room). Each level is drawn from the one
        before it, as a rectangle in which every pixel's centre is where
        four texels of that one meet: with bilinear filtering that is their
        mean. (Where the levels are down to one row or column, two texels:
        the other two are the same ones again.) Target, texture and modes
        are afterwards as they were; the depth buffer is not used.
        (Not for a texture with alpha: what is drawn is RGB565 words.)"""
        base, size, levels, format = texture
        if not levels:
            raise ValueError("this texture has no room for mip levels")
        if format != "rgb565":
            raise ValueError("a texture with alpha cannot be drawn, nor its mip levels: pixels are written as RGB565")
        was = (self.base, self.width, self.height, self.morton, self._mode, self._mip, self._level,
               self._sent.get(RAST_TEX_BASE), self._tex_size, self._tex_levels, self._depth_only, self._blend,
               self._alpha, self._tex_format, self._mip2, self._level2, self._combine)
        self.depth(test=False, write=False, only=False)
        self.blend(False)
        self.alpha_test(False)
        self.color_combine()
        self.dither(False)
        self.fog(False)
        self.trilinear(False)
        self.texture(base, size, filter=True, levels=True)
        at = base
        (width, height), *copies = level_sizes(size)
        before = width * height
        for level, (w, h) in enumerate(copies, 1):
            at += before                              # this level comes after the one before
            before = w * h
            self.target(at, w, h, morton=True)        # (and the level before is known to have changed)
            self.mip(level=level - 1)
            self.triangle((0, 0, 0), (w, 0, 0), (0, h, 0), uvs=[(0, 0), (width, 0), (0, height)])
            self.triangle((w, 0, 0), (w, h, 0), (0, h, 0), uvs=[(width, 0), (width, height), (0, height)])
        self.target(*was[:4])
        self._mip, self._level = was[5:7]
        self._mip2, self._level2 = was[14:16]
        self._set_lod()
        if was[7] is not None:
            self._set(RAST_TEX_BASE, was[7])
            self._tex_size, self._tex_levels, self._tex_format = *was[8:10], was[13]
            self._set_tex_size()
        self._mode = was[4]
        self._set(RAST_MODE, self._mode)
        self._depth_only = was[10]
        self._set_depth()
        self._blend = was[11]
        self._set(RAST_BLEND, self._blend)
        self._alpha = was[12]
        self._set(RAST_ALPHA_TEST, self._alpha)
        self._combine = was[16]
        self._set(RAST_COMBINE, self._combine)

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
                          words to be fetched (or flushed)
        Each is 32 bits and goes round to 0 after 4,294,967,295: the clocks
        do that in 51 seconds of drawing without a break."""
        self.sync()
        return {name: self.link.read(RAST_COUNTERS + 4 * n) for n, name in enumerate(COUNTERS)}

    def clear_stats(self):
        """Set the counters to 0."""
        self.link.write(RAST_CTRL, CTRL_ZERO)

    def mip(self, on=True, bias=0, level=None, bias2=0, level2=None):
        """Whether a texture that has its mip levels is drawn with them:
        each pixel from the level whose texels are about a pixel large there.
        `bias` moves the choice: 1 is a level smaller (smoother), -0.5 half
        a level larger (sharper, sparkles sooner). `level` instead names the
        mip level, 0 for the texture itself, whatever the size on the screen.
        (With trilinear() it may have a fraction: 2.5 is half level 2 and
        half level 3.) Both are to a sixteenth, and from -128 to 127.
        `bias2` and `level2` are the same for the second texture (texture2());
        `on` is for both textures."""
        for value in (bias, level or 0, bias2, level2 or 0):
            if not -128 <= value <= 127:
                raise ValueError("a LOD bias or a mip level is from -128 to 127")
        self._mip = bias if on else None
        self._level = level if on else None
        self._mip2, self._level2 = (bias2, level2) if on else (0, None)
        self._set_lod()

    def _set_lod(self):
        """The register for the LOD biases or the fixed levels."""
        def word(bias, level):
            return (LOD_FIXED if level is not None else 0) | round(16 * (bias or 0 if level is None else level)) & 0xFFF
        self._set(RAST_TEX_LOD, word(self._mip, self._level) | word(self._mip2, self._level2) << LOD_SECOND)

    def trilinear(self, on=True):
        """Trilinear filtering: whether a pixel is a mix of two mip levels
        of the texture, the two nearest to its size on the screen, and not
        taken from one: no line where one level gives way to the next. For
        a texture that has its mip levels and is drawn with them (see
        mip()); a pixel then takes the FPGA two clocks, and twice the
        texels. (The second texture's is an argument of texture2().)"""
        self._set_mode((MODE_TRILINEAR,), (on,))

    def filter(self, on=True):
        """Bilinear filtering: whether a pixel takes the weighted mean of
        the four texels around it (smooth) or the one it lies in (blocky
        when the texture is enlarged)."""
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

    def blend(self, on=True, alpha=None, add=False, mode=None):
        """Alpha blending: whether pixels are mixed with what is already in
        the picture: the pixel's alpha, 0 to 255, of its own colour and the
        rest of what is there (255: the pixel alone; 128: half and half).
        With `add` the blending is additive: that share of the pixel is
        added to what is there, which only ever makes it brighter: for
        light.

        `mode` is the blend mode by name, one of BLEND_MODES: "over" (the
        first above, and what it is if nothing is said), "add" (the same
        as add=True), and for a design that has them (has_blend_modes(link)
        says whether):
        "multiply": what is there times the pixel's colour, part by part:
        white leaves it, grey darkens it, black makes it black. The alpha
        is not used. For light maps (draw the wall, then draw it again
        with its light map in this mode and depth(func="equal")) and for
        shadows. In fog, give the second pass a white fog.
        "premultiplied": alpha blending for a colour that has already been
        multiplied by its alpha (Textures.add(..., premultiplied=True)
        does that to a texture): the pixel as it is, plus the rest of its
        alpha of what is there. Filtering such a texture does not darken
        the edges of what it shows, and a texel with alpha 0 and a colour
        adds light, so one texture can cover in one place and glow in
        another. The constant `alpha` then only says how much shows
        through: to fade the whole thing, give the triangle a colour that
        is darker by as much. A pixel drawn in this mode is not put in
        fog.

        A pixel's alpha is the constant `alpha` given here (it stays as it
        is when not given, and is 255 to begin with) times the alpha of its
        texture there, if that is a texture with alpha ("argb1555",
        "argb4444": see Textures.add): so a texture can say where a thing
        is solid, where it fades and where it is not there at all, and
        `alpha` fades the whole of it. The constant alpha counts for
        alpha_test() too, also with blending off. And times the alpha at the
        vertices, if their colours have one, (red, green, blue, alpha): it
        changes evenly across the triangle, for smoke, trails, soft edges,
        things that fade with the distance. That is for a design that has it
        (has_vertex_alpha(link); another takes them for opaque) and not
        in the format "pc_setup". In the mode "premultiplied" the vertices'
        colours have to be darker by as much.

        The FPGA reads each such pixel's place before it writes it: a
        blended pixel takes 2.3 times as long as an opaque one (2.59 clocks
        against 1.11, measured). What is seen through
        something must be drawn before it: draw what is opaque first, then
        the translucent things from far to near, with depth(write=False)
        so that they do not hide each other. For a design that has the
        register (has_blend(link) says whether): one without it draws such
        pixels opaque."""
        if alpha is not None:
            if not 0 <= alpha <= 255:
                raise ValueError("alpha is 0 to 255")
            self._blend = self._blend & ~0xFF | int(alpha)
        if mode is None:
            mode = "add" if add else "over"
        elif mode not in BLEND_MODES or (add and mode != "add"):
            raise ValueError(f"a blend mode is one of {', '.join(BLEND_MODES)}")
        self._blend = self._blend & 0xFF | (BLEND_ON | BLEND_MODES.index(mode) << BLEND_MODE_SHIFT if on else 0)
        self._set(RAST_BLEND, self._blend)

    def clear_depth(self, value=DEPTH_FAR):
        """Set the whole depth buffer to `value`: "far" unless given (0 is
        the nearest, and what to clear to for the compare function
        "greater"). Another value than "far" needs a design that has the
        register (has_depth_state(link))."""
        if not 0 <= value <= DEPTH_FAR:
            raise ValueError("a depth is 0 to 65535")
        self._depth_clear = value
        self._set_depth()
        self.link.write(RAST_CTRL, CTRL_CLEAR_DEPTH)

    def triangle(self, a, b, c, color=0xFFFF, colors=None, uvs=None, ws=None, cull=None, uvs2=None):
        """A triangle. Vertices are (x, y, z), see the top of this file.
        `color` is one 16-bit colour for all of it; `colors` instead gives
        (red, green, blue), 0..255 each, for each vertex, and the colour
        changes evenly in between; or (red, green, blue, alpha), see blend(). `uvs` gives each vertex's texture
        coordinates, (u, v) in texels: the triangle then shows the texture,
        as if lit by light of its colour (white, the default, leaves the
        texture as it is). `ws` with `uvs` gives each vertex's distance from
        the eye, and the texture is drawn in perspective; without it, as on
        a triangle that faces the viewer. A texture that has its mip levels
        is drawn with them (see mip()). `uvs2` with `uvs` gives each vertex's
        coordinates in the second texture, (u, v) in texels of that: see
        texture2().

        `cull`: "cw" or "ccw", for back-face culling, as in draw_indexed():
        a triangle whose vertices a, b, c go that way round on the screen
        (clockwise or counter-clockwise) is not drawn. It is decided here,
        in every submission format, and a culled triangle is not sent: the
        FPGA culls only what draw_indexed() gives it, since any other
        triangle reaches it with its vertices sorted from top to bottom.
        Returns whether the triangle was sent."""
        verts = [(round(x * SUB), round(y * SUB), round(z)) for x, y, z in (a, b, c)]
        if cull is not None:
            if cull not in ("cw", "ccw"):
                raise ValueError('cull is "cw", "ccw" or None')
            # The FPGA's rule (rtl/rast/rast_regs.sv, `culled`): the sign of
            # the area, of the positions as they are sent. Above 0 is
            # clockwise on a screen whose y goes down; 0 has no winding and
            # is not culled (it has no pixels either).
            (x0, y0, _), (x1, y1, _), (x2, y2, _) = verts
            area = (x1 - x0) * (y2 - y0) - (x2 - x0) * (y1 - y0)
            if area != 0 and (area > 0) == (cull == "cw"):
                return False
        if colors is not None:
            colors = [tuple(round(part) for part in colour) for colour in colors]
        if uvs is not None:
            uvs = [tuple(round(part * 256) / 256 for part in uv) for uv in uvs]
        if uvs is None or self._tex2_size is None:
            uvs2 = None
        if uvs2 is not None:
            uvs2 = [tuple(round(part * 256) / 256 for part in uv) for uv in uvs2]
        if uvs is None and not (self._indexed and self._persp_color and colors is not None):
            ws = None
        mip = self._mip if uvs is not None and (self._tex_levels or uvs2 is not None and self._tex2_levels) else None
        if mip is not None and self._mode & MODE_TRILINEAR:
            # (For "pc_setup"; the FPGA's triangle setup does the same.) The
            # LOD is worked out for a pixel that takes the nearest mip
            # level: half a level is added, and the FPGA rounds down.
            # Trilinear filtering, a mix of the two levels around the right
            # LOD, wants the LOD as it is.
            mip -= 0.5
        if uvs is not None:
            self._check_clamped(uvs)
        if uvs2 is not None:
            self._check_clamped(uvs2, self._tex2_clamp)
        words = triangle_words(*verts, colors, uvs, self.height, ws, self._wrap(), mip,
                               bool(self._mode & MODE_SETUP), uvs2, self._tex2_wrap() if uvs2 is not None else None)
        if words is None:
            return False
        if self._indexed:
            # Three vertices of its own: Q's scale and u and v moved by whole
            # textures are this triangle's, as in the other formats.
            near = [None] * 3
            if ws is not None:
                us, vs, near = persp_vertices(uvs or [(0, 0)] * 3, ws, self._wrap() if uvs else None)
                uvs = list(zip(us, vs)) if uvs else None
                if uvs2 is not None:
                    uvs2 = list(zip(*persp_vertices(uvs2, ws, self._tex2_wrap())[:2]))
            self._load_vertices(self._next, [make_vertex(verts[i], colors[i] if colors is not None else None,
                                                uvs[i] if uvs is not None else None, near[i],
                                                uvs2[i] if uvs2 is not None else None) for i in range(3)])
            self.draw_indexed(range(self._next, self._next + 3), color=color)
            self._next = (self._next + 3) % VTX_COUNT
            return True
        if colors is None:
            self._set(RAST_COLOR, color & M16)
        self._set_mode((MODE_SHADE, MODE_TEXTURE, MODE_PERSP, MODE_MIP, MODE_TWO_TEXTURES, MODE_VERTEX_ALPHA, MODE_PERSP_COLOR),
                       (colors is not None, uvs is not None, ws is not None, mip is not None, uvs2 is not None, has_alpha(colors), False))
        self.send(words)
        self._drawn = self._drawn or self.morton
        if self._pause:
            self.sync()
            time.sleep(self._pause)
        return True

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
    """A convex solid around the origin: its vertices; its triangles, with
    the vertices of each in the order that makes the normal point outwards;
    and for each triangle its vertices' texture coordinates, as fractions of
    the texture's size (by default the texture's lower corners and the
    middle of its top)."""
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
    length: every three vertices that are that far from each other."""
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
    over, and the new vertices pushed out to the ball's surface: 80 faces
    on 42 vertices for 1, 320 on 162 for 2. A vertex has the same texture
    coordinates in all its faces (the texture is laid flat across the
    ball, as a slide is shown on it, and is seen mirrored on its back): so
    a vertex is the same vertex in every face that has it, and a design
    that has a vertex buffer needs each only once."""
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


def texture_lattice(size=64):
    """A wooden lattice in a frame, with holes between the slats: an
    "argb1555" texture, for the alpha test. The holes have the slats' colour
    (and no alpha): with bilinear filtering a hole's colour is mixed into
    the slats' edges."""
    rows = []
    for y in range(size):
        row = []
        for x in range(size):
            step = size // 4
            frame = min(x, y, size - 1 - x, size - 1 - y) < size // 16
            slat = (x + y) % step < step // 4 or (x - y) % step < step // 4
            grain = ((x * 5 + y * 3) % 7) * 4
            level = 150 + grain if frame else 205 + grain
            row.append(argb1555(min(255, level), int(level * 0.74), int(level * 0.45), 255 if frame or slat else 0))
        rows.append(row)
    return rows


def texture_glow(size=32):
    """A round glow, bright in the middle and fading to nothing at the rim:
    an "argb4444" texture, for blending by the texture's alpha."""
    rows = []
    for y in range(size):
        row = []
        for x in range(size):
            far = math.hypot(x + 0.5 - size / 2, y + 0.5 - size / 2) / (size / 2)
            alpha = max(0.0, 1.0 - far) ** 1.5
            row.append(argb4444(255, min(255, int(150 + 105 * alpha)), int(70 + 150 * alpha), int(255 * alpha + 0.5)))
        rows.append(row)
    return rows


def texture_lamp(size=32):
    """A lamp: a bright ball that covers what is behind it, with light
    round it that is added and fades to nothing at the rim. An "argb4444"
    texture with its colours premultiplied as they are here (Textures.add
    with premultiplied="given"), for the premultiplied blend mode: in the
    ball the alpha is all there is, round it the alpha is 0 and the colour
    is light."""
    ball, light = (255, 244, 214), (255, 150, 40)
    rows = []
    for y in range(size):
        row = []
        for x in range(size):
            far = math.hypot(x + 0.5 - size / 2, y + 0.5 - size / 2) / (size / 2)
            alpha = min(1.0, max(0.0, (0.42 - far) / 0.12))          # the ball, with a soft edge
            glow = 0.85 * max(0.0, 1.0 - far) ** 1.6 * (1.0 - alpha)    # the light round it
            row.append(argb4444(*(min(255, int(b * alpha + g * glow + 0.5)) for b, g in zip(ball, light)),
                                int(255 * alpha + 0.5)))
        rows.append(row)
    return rows


def texture_shadow(size=32, depth=0.6):
    """A soft round shadow for the multiplying blend mode: white at the rim
    (which leaves what is there) and darker towards the middle, where it
    leaves 1 - `depth` of it. Rows of 16-bit colours."""
    from gfx import rgb
    rows = []
    for y in range(size):
        row = []
        for x in range(size):
            far = min(1.0, math.hypot(x + 0.5 - size / 2, y + 0.5 - size / 2) / (size / 2 - 1))
            level = round(255 * (1.0 - depth * (1.0 - far * far) ** 1.5))
            row.append(rgb(level, level, min(255, level + 10)))     # a little blue stays: the sky's light
        rows.append(row)
    return rows


def draw_shadow(r, texture, x, z, radius, perspective=True, level=-2.57):
    """A shadow on the demo's floor, under something at `x`, `z`: a square
    of `radius` each way, a little above the floor (which is at -2.6), with
    the shadow's texture, to be drawn in the multiplying blend mode. Two
    triangles."""
    size = sides(texture.size)[0]
    return draw_quad(r, [(x - radius, level, z + radius), (x + radius, level, z + radius), (x + radius, level, z - radius),
                         (x - radius, level, z - radius)], [(0, 0), (size, 0), (size, size), (0, size)], perspective)


def draw_quad(r, verts, uvs, perspective=True, colors=None):
    """A flat four-sided thing in space: its four vertices in order round
    it, their texture coordinates and, if it is lit, their colours. Two
    triangles."""
    points = [project(vert, r.width, r.height) for vert in verts]
    ws = [vert[2] for vert in verts]
    if r.indexed:
        first = r.alloc_vertices(4)
        r.load_vertices(first, points, uvs=uvs, ws=ws if perspective else None, colors=colors)
        return r.draw_indexed(range(first, first + 4), "fan")
    for i, j, k in ((0, 1, 2), (0, 2, 3)):
        more = {"ws": [ws[m] for m in (i, j, k)]} if perspective else {}
        if colors:
            more["colors"] = [colors[m] for m in (i, j, k)]
        r.triangle(*(points[m] for m in (i, j, k)), uvs=[uvs[m] for m in (i, j, k)], **more)
    return 2


WINDOW = (104, 80)        # the demo's window: its width and height on the screen
WINDOW_SECONDS = 2.5      # how long it shows each way of clamping


def draw_window(r, g, texture, tick):
    """The demo's window, for the scissor rectangle and for clamped
    textures: a rectangle in the upper left of the screen that slides a
    little to and fro, with a square sign in it that turns. Everything in
    it is drawn larger than it is, and the scissor rectangle cuts it: a
    dark ground that reaches 12 pixels past each side, and the sign, whose
    top and bottom are always outside and whose corners come out at the
    sides as it turns.

    The sign's texture coordinates reach 0.3 of the texture past each of
    its edges, and it is shown four ways in turn, WINDOW_SECONDS each:
    u and v clamped (the picture once, its edge texels drawn out to the
    sign's rim), only u, only v, and neither (it repeats). Two marks in the
    window's lower left corner say which: the left one is lit while u is
    clamped, the right one while v is.

    The ground is drawn with the depth compare function "always" and the
    farthest depth: it is the window's own depth clear, of the window's
    pixels and no others. `g` (the 2D unit) draws the outline and the
    marks, which the scissor rectangle does not hold. Four triangles."""
    from gfx import rgb

    (w, h), size = WINDOW, sides(texture.size)[0]
    x0, y0 = 10 + round(24 * (1 + math.sin(tick * 0.011))), 10
    r.scissor(x0, y0, x0 + w, y0 + h)

    def quad(points, depth, **more):
        uvs = more.pop("uvs", None)
        for i, j, k in ((0, 1, 2), (0, 2, 3)):
            r.triangle(*((*points[m], depth) for m in (i, j, k)), uvs=[uvs[m] for m in (i, j, k)] if uvs else None, **more)

    r.depth(func="always")
    quad([(x0 - 12, y0 - 12), (x0 + w + 12, y0 - 12), (x0 + w + 12, y0 + h + 12), (x0 - 12, y0 + h + 12)], 65535,
         color=rgb(26, 22, 30))
    r.depth(func="less")

    clamp_u, clamp_v = [(True, True), (True, False), (False, True), (False, False)][int(tick / 60 / WINDOW_SECONDS) % 4]
    r.texture(texture, clamp=(clamp_u, clamp_v))
    cx, cy, half, turn = x0 + w / 2, y0 + h / 2, 46, tick * 0.009
    c, s = half * math.cos(turn), half * math.sin(turn)
    low, high = -0.3 * size, 1.3 * size
    quad([(cx - c + s, cy - s - c), (cx + c + s, cy + s - c), (cx + c - s, cy + s + c), (cx - c - s, cy - s + c)], 1000,
         uvs=[(low, low), (high, low), (high, high), (low, high)])
    r.scissor()

    g.box(x0 - 1, y0 - 1, w + 2, h + 2, rgb(230, 230, 230))
    lit, unlit = rgb(255, 210, 60), rgb(70, 66, 76)
    g.fill(x0 + 3, y0 + h - 8, 5, 5, lit if clamp_u else unlit)
    g.fill(x0 + 10, y0 + h - 8, 5, 5, lit if clamp_v else unlit)
    return 4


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
    verts = [(-half, top, far), (half, top, far), (half, bottom, far), (-half, bottom, far)]
    uvs = [(slide, 0), (slide + texels, 0), (slide + texels, height), (slide, height)]
    if r.indexed:        # (in the vertex buffer a vertex's u is not moved by whole textures for it: that is done here)
        uvs = [(u - slide // width * width, v) for u, v in uvs]
        first = r.alloc_vertices(4)
        r.load_vertices(first, [project(c, r.width, r.height) for c in verts], uvs=uvs, ws=[far] * 4 if perspective else None)
        return r.draw_indexed(range(first, first + 4), "fan")
    for i, j, k in ((0, 1, 2), (0, 2, 3)):
        more = {"ws": [far] * 3} if perspective else {}
        r.triangle(*(project(verts[m], r.width, r.height) for m in (i, j, k)), uvs=[uvs[m] for m in (i, j, k)], **more)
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
    the screen, so interpolating it with a constant gradient per pixel is
    exact."""
    x, y, z = p
    depth = 65535 * (1 / NEAR - 1 / z) / (1 / NEAR - 1 / FAR_PLANE)
    return width / 2 + FOCAL * x / z, height / 2 - FOCAL * y / z, depth


LAMP = (-3.0, 4.0, 1.5)   # a lamp up and to the left, a little in front of the solids
FLOOR_LIGHT = [(255, 150, 70), (90, 150, 255), (255, 255, 255), (255, 255, 255)]   # near left, near right, far right, far left


def lamp_light(point, lamp):
    """The light at a point from the demo's lamp that goes round, over a dim light
    from everywhere: full beside the lamp, half as strong 1.5 units away."""
    level = 0.35 + 0.65 / (1 + (math.dist(point, lamp) / 1.5) ** 2)
    return tuple(round(part * level) for part in (255, 235, 200))


def draw_floor(r, texture, perspective=True, level=-2.6, near=5.2, far=20.0, repeat=4.0, slide=0.0, light=None):
    """A floor under the solids: flat, from just below the screen's lower
    edge into the distance, showing the texture (of `texture` texels a side)
    once every `repeat` units. Two triangles; it is what perspective is for.
    It is as wide as the screen shows at each end and no wider (the FPGA
    steps through what is beyond the screen's sides pixel by pixel), so in
    space it is a trapezoid. `slide`: how far the floor has moved towards
    the eye, in units. `light`: the colour of the light at each corner, near
    left, near right, far right and far left; without, the texture as it is.
    Returns the number of triangles drawn."""
    half = lambda z: 1.05 * z * r.width / (2 * FOCAL)  # noqa: E731
    verts = [(-half(near), level, near), (half(near), level, near), (half(far), level, far), (-half(far), level, far)]
    uvs = [(x * texture / repeat, -(z + slide % repeat) * texture / repeat) for x, _y, z in verts]
    if r.indexed:        # four vertices in the vertex buffer, and a fan of their indices
        first = r.alloc_vertices(4)
        r.load_vertices(first, [project(c, r.width, r.height) for c in verts], uvs=uvs,
               ws=[z for _x, _y, z in verts] if perspective else None, colors=light)
        return r.draw_indexed(range(first, first + 4), "fan")
    for i, j, k in ((0, 1, 2), (0, 2, 3)):
        more = {"ws": [verts[m][2] for m in (i, j, k)]} if perspective else {}
        if light:
            more["colors"] = [light[m] for m in (i, j, k)]
        r.triangle(*(project(verts[m], r.width, r.height) for m in (i, j, k)), uvs=[uvs[m] for m in (i, j, k)], **more)
    return 2


def draw_solid(r, shape, colour, size, centre, angles, smooth=True, round_=False, texture=None, perspective=True,
               back=False):
    """Draw a solid lit by a lamp. Returns the number of triangles drawn.

    The light is worked out at each vertex: how much the surface there is
    turned towards the lamp. With `smooth` every triangle gets these three
    colours and the FPGA interpolates between them; without, one colour for
    the whole triangle, from its middle. For `round_` the surface at a
    vertex is taken to point away from the solid's centre, as on a ball, and
    not as the flat face does: the faces' edges then all but disappear.

    `texture`: the size of the texture that is in use, if the solid is
    to show it; the light's colour then multiplies the texture's. With
    `perspective` each vertex's distance from the eye goes along, and the
    texture lies on the faces as on a real solid.

    Where triangles are indexed (Raster.indexed), each vertex is loaded
    once for all the faces that have it with the same colour and the same
    texture coordinates. A solid that is `smooth` and `round_` and has
    fewer such vertices than faces goes as a classic program gives a mesh
    to its graphics card: all its vertices, then all its faces as a
    triangle list of indices, and the FPGA culls the faces on the far side
    by their winding (back-face culling). (The PC has then no use for the
    faces' own directions. The number returned is its count of the near
    side all the same, which can differ from the FPGA's by a face seen
    edge on.) For the other solids the PC culls the far side itself, and
    loads the near side's vertices only: fewer bytes.

    Only the faces turned towards the eye are drawn; with `back`, only the
    others: for a translucent solid, these first."""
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
    shared = r.indexed
    mesh = shared and smooth and round_   # all faces may go, for the FPGA to cull the far side
    listed = []                           # indexed: each face's three vertices as loaded, which of the solid's, its colour, away
    clockwise, widest = None, 0.0         # the winding of the near side's faces on the screen
    for (i, j, k), uv in zip(faces, face_uvs):
        a, b, c = points[i], points[j], points[k]
        u = [b[m] - a[m] for m in range(3)]
        v = [c[m] - a[m] for m in range(3)]
        n = (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])
        # Faces away from the camera: never seen on a closed solid. (With
        # `back` they are the ones wanted, and the others are "away".)
        away = (sum(n[m] * a[m] for m in range(3)) >= 0) != back
        if away and not mesh:
            continue
        verts = [project(q, r.width, r.height) for q in (a, b, c)]
        more = {"uvs": [(s * texture, t * texture) for s, t in uv]} if texture else {}
        if texture and perspective:           # (the ball of glass stays linear: nobody would see it, and it is 348 bytes a frame)
            more["ws"] = [a[2], b[2], c[2]]       # the eye looks along z: that is the distance that counts
        if smooth:
            more["colors"] = [lit(q, turned[m] if round_ else n) for q, m in ((a, i), (b, j), (c, k))]
        else:
            middle = [(a[m] + b[m] + c[m]) / 3 for m in range(3)]
            more["color"] = rgb(*lit(middle, n))
        drawn += not away
        if not shared:
            r.triangle(*verts, **more)
            continue
        listed.append(([(verts[at], more["colors"][at] if smooth else None, more["uvs"][at] if texture else None,
                         more["ws"][at] if "ws" in more else None) for at in range(3)], (i, j, k), more.get("color", 0xFFFF), away))
        (x0, y0, _), (x1, y1, _), (x2, y2, _) = verts
        area = (x1 - x0) * (y2 - y0) - (x2 - x0) * (y1 - y0)      # above 0: clockwise on the screen, where y goes down
        if not away and abs(area) > widest:
            clockwise, widest = area > 0, abs(area)

    def numbered(faces):
        """The vertices to load, each once, and each face's three places among them."""
        where, kept, tris = {}, [], []
        for three, which, colour, _away in faces:
            for vert, m in zip(three, which):
                if (m, vert) not in where:
                    where[m, vert] = len(kept)
                    kept.append(vert)
            tris.append(([where[m, vert] for vert, m in zip(three, which)], colour))
        return kept, tris

    if shared and clockwise is not None:
        kept, tris = numbered(listed)
        # A mesh goes whole if that is fewer vertices than faces: its vertices are shared then.
        whole = mesh and len(kept) < len(listed)
        if mesh and not whole:
            kept, tris = numbered([face for face in listed if not face[3]])
        first = r.alloc_vertices(len(kept))
        r.load_vertices(first, [point for point, _colour, _uv, _w in kept],
               colors=[colour for _point, colour, _uv, _w in kept] if smooth else None,
               uvs=[uv for _point, _colour, uv, _w in kept] if texture else None,
               ws=[w for _point, _colour, _uv, w in kept] if texture and perspective else None)
        if smooth:      # one list; of a whole mesh's faces, those of the far side have the other winding
            r.draw_indexed([first + place for three, _colour in tris for place in three],
                   cull=("ccw" if clockwise else "cw") if whole else None)
        else:           # a colour for each face: each a list of its own
            for three, colour in tris:
                r.draw_indexed([first + place for place in three], color=colour)
    return drawn


def draw_live(r, texture, tick):
    """A small picture that moves, drawn into a texture: a turning triangle
    in three colours on a ground that goes from dark blue to violet; then
    the texture's mip levels. The depth buffer is left alone."""
    size, was = sides(texture.size)[0], r._mode
    r.target(texture)
    r.depth(test=False, write=False)
    r.fog(False)
    r.blend(False)
    r.triangle((0, 0, 0), (size, 0, 0), (0, size, 0), colors=[(10, 20, 70), (60, 20, 90), (20, 40, 110)])
    r.triangle((size, 0, 0), (size, size, 0), (0, size, 0), colors=[(60, 20, 90), (110, 40, 120), (20, 40, 110)])
    turn = tick * 0.05
    verts = [(size / 2 + 0.45 * size * math.cos(turn + k * 2.0944), size / 2 + 0.45 * size * math.sin(turn + k * 2.0944), 0)
               for k in range(3)]
    r.triangle(*verts, colors=[(255, 70, 40), (70, 255, 90), (70, 130, 255)])
    r.make_levels(texture)
    r.depth(test=bool(was & MODE_DEPTH_TEST), write=bool(was & MODE_DEPTH_WRITE))
    r.fog(bool(was & MODE_FOG))


def demo(link, frames, solids=2, smooth=True, textured=True, filtered=True, perspective=True, floor=True, mip=True,
         floor_bias=-1.0, slow=None, live=False, fog=True, trilinear=True, frieze=True, fmt=None, ball_cuts=0,
         glass=True, alpha=True, window=True, shadows=True, persp_color=True):
    """Solids turning through each other over a tiled floor that slides
    past below. The PC turns the vertices, works out the light at each and
    sends triangles; the FPGA fills them, and which pixel of which triangle
    is in front it decides pixel by pixel, by the depth buffer. Two pages
    are drawn in turn and shown when complete. The textures are put into the
    memory behind the two pages once, and the FPGA takes the one each solid
    needs from there.
    Without `perspective` the textures are filled in evenly across the
    screen: the floor's tiles then bend along the line where its two
    triangles meet, and swim as nothing on a real floor does. Without `mip`
    every pixel is drawn from the texture at its full size: the far part of
    the floor, where a pixel covers several texels, then sparkles.

    `floor_bias` moves the floor's choice of mip level (see Raster.mip). The
    floor is seen at a flat angle: far away a pixel covers many texels from
    front to back but few from side to side, the level goes by the many,
    and the tiles' joints that run away from the eye are blurred more than
    they need be. A level sharper (-1) keeps them, and the far end still
    does not sparkle; 0 is the rule as it stands.

    The serial line carries about 4900 bytes in a sixtieth of a second, and
    a shaded, textured triangle in perspective with mip levels is 129. Three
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
    surface in Morton order, its mip levels drawn from it, and the FPGA told
    each time that a texture has changed.

    With `fog` everything fades into the sky's colour from 7.5 units away
    to 20, where the floor ends: its far edge is then no edge.

    With `trilinear` (trilinear filtering) every pixel is a mix of the two
    mip levels of its texture that are nearest to its size. Without, the
    floor has lines across it where one level gives way to the next and it
    gets blurrier at once; they move with the floor's bias, and are easiest
    to see with --floor-bias 0.

    With `ball_cuts` the third solid is a ball of 80 faces (1) or 320 (2) and
    not one of 20: a mesh whose vertices are each in five or six faces.
    Sent indexed, as vertices in the FPGA's vertex buffer and their indices,
    a vertex goes once (docs/vertex-buffer.md); the other formats send it
    with every face, and are then too many bytes for a frame every
    sixtieth.

    With `persp_color`, on a design that has it and for indexed triangles,
    the light at the vertices is interpolated in perspective, as the
    texture is, and not straight across the screen. It is easiest to see on
    the floor: warm light at its near left corner, cold at the near right
    one. The lamp that goes round lights the lattice as it passes. (With
    one colour a triangle, `smooth` off, neither is lit.)

    With `glass`, on a design that has alpha blending, a ball of blue glass
    goes round the others: its pixels are blended with what is behind
    them, a little under half glass. It is drawn last, when everything
    that can be seen through it is there, the faces on its far side first
    and then those on the near side; it is tested against the depth buffer
    (so the others hide it where they are in front) and not written to
    it.

    With `alpha`, on a design that has the alpha test and textures with
    alpha, two more things. A wooden lattice stands at the right and turns:
    one rectangle with a texture that has holes, drawn with the alpha test
    like any opaque thing, in no special order, with the depth buffer; what
    is behind shows through the holes, and what passes through it is cut by
    it. And a glow goes round: one rectangle that faces the eye, with a
    texture whose alpha fades from the middle to the rim, added to what is
    there by that alpha (and not at all where the alpha is 0: the alpha
    test keeps those pixels from being read and written).

    With `shadows`, on a design that has the multiplying blend mode, the
    solids have soft shadows on the floor: a square under each with a
    texture that is white at its rim and darker in the middle, drawn over
    the floor with what is there multiplied by it (in a white fog, so that
    a far shadow fades to nothing and not to the sky's colour). And on a
    design that has the premultiplied blend mode the glow is a lamp: one
    rectangle whose texture has a bright ball that covers what is behind
    it and, round that, light that is added: both from one texture, in
    one blend mode.

    With `window`, on a design that has the scissor rectangle and clamped
    textures, a window in the upper left shows both: see draw_window. It
    is drawn last, over whatever of the scene is there."""
    from gfx import FRAMES, Gfx, rgb

    W, H = 320, 240
    pages = [0, W * H]
    fmt = fmt or format_of(link)                    # None: the last that the design has
    g, r = Gfx(link, pages[0], W, H), Raster(link, pages[0], W, H, fmt)
    glass = glass and has_blend(link)
    alpha = alpha and textured and has_alpha_test(link)
    window = window and textured and solids > 0 and has_scissor(link) and has_clamp(link)
    blend_modes = has_blend_modes(link)             # multiplying, premultiplied alpha
    shadows = shadows and textured and floor and blend_modes
    glass_ball = ball(1)                            # 80 faces: round enough at its size
    r.dither(smooth or textured)
    r.filter(filtered)
    sky = rgb(16, 24, 56)
    r.fog(fog, sky, lambda depth: (distance_at(depth) - 7.5) / (20 - 7.5))
    r.trilinear(trilinear and mip)
    r.perspective_color(persp_color and perspective and smooth)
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
    # The textures, each with its mip levels, one after the other behind the
    # two pages: so placed they do not get in each other's way in the FPGA's
    # texture cache.
    textures = Textures(r, 2 * W * H)
    if textured:
        placed = [textures.add(shape[-1]) for shape in shapes]
        floor_texture = textures.add(texture_tiles(TEX))
        frieze_texture = textures.add(texture_frieze()) if frieze else None     # 128 x 16: not square
        live_texture = textures.room(TEX) if live else None
    if alpha:
        lattice_texture = textures.add(texture_lattice(TEX), format="argb1555")
        glow_texture = (textures.add(texture_lamp(32), format="argb4444", premultiplied="given") if blend_modes
                        else textures.add(texture_glow(32), format="argb4444"))
    if shadows:
        shadow_texture = textures.add(texture_shadow(32))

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
                triangles += draw_floor(r, TEX, perspective, slide=tick * 0.02, light=FLOOR_LIGHT if smooth else None)
                r.mip()
            if textured and frieze:
                r.texture(frieze_texture._replace(levels=mip))
                triangles += draw_frieze(r, frieze_texture.size, perspective, slide=tick * 0.4)
            if shadows:
                # Under the solids, on the floor that is there by now: what is there times the
                # shadow's texture. Tested against the depth buffer, so the solids hide it, and
                # not written to it.
                r.texture(shadow_texture._replace(levels=mip), clamp=True)
                r.depth(write=False)
                r.blend(True, mode="multiply")
                r.fog(fog, 0xFFFF)
                under = [(0.0, 6.5, 2.4)] if solids else []
                if solids > 2:
                    under.append((2.6 * math.cos(tick * 0.02), 6.5 + 2.6 * math.sin(tick * 0.02), 0.9))
                if glass:           # the ball of glass, which goes round the others
                    under.append((2.3 * math.cos(2.0 - tick * 0.017), 6.5 + 2.3 * math.sin(2.0 - tick * 0.017), 1.0))
                for x, z, radius in under:
                    triangles += draw_shadow(r, shadow_texture, x, z, radius, perspective)
                r.fog(fog, sky)
                r.blend(False)
                r.depth()
            if alpha:       # (where the lamp is: it lights the lattice, and is drawn last)
                lamp = (2.0 * math.cos(1.0 + tick * 0.025), 0.9 + 0.5 * math.sin(tick * 0.041),
                        6.5 + 2.0 * math.sin(1.0 + tick * 0.025))
                # The lattice: a rectangle that stands at the right and turns about its upright middle.
                turn = tick * 0.012
                across, up, middle = (1.5 * math.cos(turn), 0.0, 1.5 * math.sin(turn)), (0.0, 1.5, 0.0), (2.7, -0.6, 7.2)
                verts = [tuple(m + a * sa + b * sb for m, a, b in zip(middle, across, up))
                         for sa, sb in ((-1, 1), (1, 1), (1, -1), (-1, -1))]
                r.texture(lattice_texture._replace(levels=mip))
                r.alpha_test()                                         # at least 128
                triangles += draw_quad(r, verts, [(0, 0), (2 * TEX, 0), (2 * TEX, 2 * TEX), (0, 2 * TEX)], perspective,
                                       [lamp_light(vert, lamp) for vert in verts] if smooth else None)
                r.alpha_test(False)
            if glass:
                centre = (2.3 * math.cos(2.0 - tick * 0.017), 0.2 + 0.7 * math.sin(tick * 0.023),
                          6.5 + 2.3 * math.sin(2.0 - tick * 0.017))
                r.depth(write=False)
                r.blend(True, 115)
                for far_side in (True, False):
                    triangles += draw_solid(r, glass_ball, (150, 225, 255), 0.7, centre,
                                            (tick * 0.011, tick * 0.007, 0.0), smooth, True, back=far_side)
                r.blend(False)
                r.depth()
            if alpha:
                # The glow: a rectangle that faces the eye, added to what is there by its texture's alpha.
                x, y, z = lamp
                r.texture(glow_texture._replace(levels=mip))
                r.depth(write=False)
                if blend_modes:     # the lamp: its ball covers, its light is added (and it is not put in fog)
                    r.blend(True, 255, mode="premultiplied")
                else:
                    r.blend(True, 255, add=True)
                    r.alpha_test("greater", 0)
                r.fog(False)
                triangles += draw_quad(r, [(x - 0.8, y + 0.8, z), (x + 0.8, y + 0.8, z), (x + 0.8, y - 0.8, z),
                                           (x - 0.8, y - 0.8, z)], [(0, 0), (32, 0), (32, 32), (0, 32)], perspective)
                r.fog(fog)
                r.alpha_test(False)
                r.blend(False)
                r.depth()
            if window:
                r.fog(False)
                triangles += draw_window(r, g, placed[0]._replace(levels=mip), tick)
                r.fog(fog)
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
          f"triangles a frame, sent as {SENT_AS[fmt]}"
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


def check(link, rounds, seed=1, screen=False, slow=None, fmt=None):
    """Random triangles, and rectangles between them, on the board and on the
    reference models, in a part of the memory that is not on screen; then the
    board's memory is read back and compared with the models'.

    With `screen` the drawing is where it can be watched: every round's
    surface is the page on the screen, cleared to a dark grey first (off
    screen it has a random size and place, and random words to start with).
    `slow` is a pause in seconds after each triangle, as in the demo, and
    five times that over the finished round; the comparison is the same.
    `fmt`: the submission format, how triangles are sent, one of FORMATS;
    None is the last that the design has."""
    import random

    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "sim" / "models"))
    import blit_model
    import gfx
    import raster_model

    fmt = fmt or format_of(link)
    blending, depth_state = has_blend(link), has_depth_state(link)     # a design may have neither,
    pixel_alpha = has_alpha_test(link)                                 #   nor an alpha for each pixel,
    scissoring, clamping = has_scissor(link), has_clamp(link)          #   a scissor rectangle, clamped textures,
    blend_modes = BLEND_MODES if has_blend_modes(link) else BLEND_MODES[:2]   #   more than two blend modes,
    two_textures = has_two_textures(link)                                     #   a second texture on a pixel,
    second_levels = has_second_levels(link)                                   #   or mip levels for that,
    vertex_alpha = has_vertex_alpha(link)                                     #   or an alpha at each vertex,
    color_combine = has_color_combine(link)                                   #   or ways to combine that with a texture,
    combines = TEXTURE_COMBINES if has_texture_mix(link) else COMBINES        #   or two textures mixed by an alpha
    persp_color = has_perspective_color(link)                                 #   or colour in perspective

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
        morton = not screen and rng.random() < 0.3    # a surface in Morton order: sides that are powers of two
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
        # blocks than the texture cache keeps, so its own blocks push each
        # other out), below the surface when that is off screen, and as many
        # random words after it as its mip levels take; a smaller texture,
        # or one of another shape, is the first words of that, and so are
        # its mip levels.
        texture_len = 256 * 256 * 4 // 3 + 1
        mem.update(enumerate([rng.getrandbits(16) for _ in range(texture_len)], texture_at))
        link.mem_write(texture_at, [mem[texture_at + i] for i in range(texture_len)])

        both = Both(mem, (gfx.BLT, blit_model.BlitModel(mem)), (RAST, raster_model.RasterModel(mem)))
        g, r = gfx.Gfx(both, base, width, height), Raster(both, base, width, height, fmt)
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
            pick = rng.random()
            if pick < 0.06:
                across = rng.choice([1, 2, 4, 8, 16, 32, 64, 128, 256])
                down = across if rng.random() < 0.4 else rng.choice([1, 2, 4, 8, 16, 32, 64, 128, 256])
                r.texture(texture_at, (across, down), filter=rng.random() < 0.5, levels=rng.random() < 0.7,
                          format=rng.choice(TEX_FORMATS) if pixel_alpha else "rgb565",
                          clamp=(rng.random() < 0.4, rng.random() < 0.4) if clamping else False)
                r.mip(rng.random() < 0.9, bias=rng.choice([0, 0, 0, -1, 1.5]),
                      **(dict(bias2=rng.choice([0, 0, -1.25, 2]), level2=rng.choice([None, None, None, 0.5, 3])) if second_levels else {}))
                r.trilinear(rng.random() < 0.5)
            elif pick < 0.08:
                r.depth(test=rng.random() < 0.7, write=rng.random() < 0.7)
            elif pick < 0.16:   # a rectangle between the triangles: the two units take turns
                g.fill(rng.randint(-9, width), rng.randint(-9, height), rng.randint(1, width), rng.randint(1, height),
                       rng.getrandbits(16))
            elif pick < 0.19:
                r.clear_depth()
            elif pick < 0.24:
                r.dither(rng.random() < 0.5)
            elif pick < 0.28:
                r.fog(rng.random() < 0.7, rng.getrandbits(16),
                      [rng.getrandbits(8) for _ in range(64)] if rng.random() < 0.3 else None)
            elif pick < 0.32 and blending:
                r.blend(rng.random() < 0.7, rng.choice([255, 0, 128, rng.randrange(256)]),
                        mode=rng.choice(blend_modes) if rng.random() < 0.5 else "over")
            elif pick < 0.35 and depth_state:
                r.depth(test=rng.random() < 0.8, write=rng.random() < 0.7, func=rng.choice(DEPTH_FUNCS),
                        only=rng.random() < 0.1)
            elif pick < 0.39 and pixel_alpha:
                r.alpha_test(rng.choice(DEPTH_FUNCS + ("gequal", "gequal", "greater", "always", "always")),
                             rng.choice([128, 128, 0, 255, rng.randrange(256)]))
            elif pick < 0.44 and scissoring:
                # A scissor rectangle: none, or some of the surface (over its sides too; at times empty).
                if rng.random() < 0.3:
                    r.scissor()
                else:
                    xs, ys = (sorted(rng.randint(0, limit + 8) for _ in range(2)) for limit in (width, height))
                    r.scissor(xs[0], ys[0], xs[1], ys[1])
            elif two_textures and pick < 0.50:
                # A second texture, or none: words of the same random ones.
                if rng.random() < 0.2:
                    r.texture2(None)
                else:
                    r.texture2(texture_at + TEX_BLOCK * rng.randrange(1024), (1 << rng.randrange(8), 1 << rng.randrange(8)),
                                filter=rng.random() < 0.7, combine=rng.choice(combines), format=rng.choice(TEX_FORMATS),
                                clamp=(rng.random() < 0.4, rng.random() < 0.4),
                                **(dict(levels=rng.random() < 0.7, trilinear=rng.random() < 0.5) if second_levels else {}))
            elif color_combine and pick < 0.54:
                r.color_combine(rng.choice(COLOR_COMBINES), rng.choice([None, True, False]), rng.random() < 0.8)
            elif persp_color and pick < 0.58:
                r.perspective_color(rng.random() < 0.7)
            elif fmt == "indexed" and rng.random() < 0.25:
                # Vertices that triangles share: loaded once, with any of
                # colours, texture coordinates and distances, and drawn
                # as a list, a strip or a fan of their indices, any indices;
                # some with one winding culled.
                count = rng.randint(3, 12)
                first = r.alloc_vertices(count)
                has = rng.randrange(8)
                parts = 4 if vertex_alpha and rng.random() < 0.5 else 3
                r.load_vertices(first, [(rng.uniform(-width / 4, 1.25 * width), rng.uniform(-height / 4, 1.25 * height),
                                rng.randrange(65536)) for _ in range(count)],
                       colors=[[rng.randrange(256) for _ in range(parts)] for _ in range(count)] if has & 1 else None,
                       uvs=[(rng.uniform(-100, 100), rng.uniform(-100, 100)) for _ in range(count)] if has & 2 else None,
                       ws=[rng.uniform(1.0, 8.0) for _ in range(count)] if has & 4 else None,
                       uvs2=[(rng.uniform(-60, 60), rng.uniform(-60, 60)) for _ in range(count)]
                       if two_textures and has & 2 and rng.random() < 0.6 else None)
                r.draw_indexed([first + rng.randrange(count) for _ in range(rng.randint(3, 14))], rng.choice(["list", "strip", "fan"]),
                       rng.choice([None, None, "cw", "ccw"]), color=rng.getrandbits(16))
            else:
                spread = rng.choice([1.0, 1.0, 3.0])   # some reach far outside the surface
                tri = [(rng.uniform(-spread * width / 2, (1 + spread / 2) * width),
                        rng.uniform(-spread * height / 2, (1 + spread / 2) * height),
                        rng.choice([0, 65535, rng.randrange(65536)])) for _ in range(3)]
                more = {}
                if rng.random() < 0.5:
                    reach = rng.choice([100, 100, 1500])     # the last: drawn small, from the smaller mip levels
                    more["uvs"] = [(rng.uniform(-reach, reach), rng.uniform(-reach, reach)) for _ in range(3)]
                    if two_textures and rng.random() < 0.6:
                        more["uvs2"] = [(rng.uniform(-reach, reach), rng.uniform(-reach, reach)) for _ in range(3)]
                    if rng.random() < 0.6:     # in perspective: vertices near and far
                        far = rng.choice([1.0, 1.3, 8.0, 300.0])
                        more["ws"] = [rng.uniform(1.0, far) for _ in range(3)]
                if rng.random() < 0.5:
                    more["color"] = rng.getrandbits(16)
                else:
                    parts = 4 if vertex_alpha and fmt != "pc_setup" and rng.random() < 0.5 else 3
                    more["colors"] = [[rng.choice([0, 255, rng.randrange(256)]) for _ in range(parts)] for _ in range(3)]
                    if persp_color and "uvs" not in more and rng.random() < 0.6:       # distances for the colours alone
                        more["ws"] = [rng.uniform(1.0, rng.choice([1.3, 8.0, 300.0])) for _ in range(3)]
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
        order = ", in Morton order" if morton else ""
        print(f"round {n + 1}: {width}x{height} at 0x{base:06x}{order}, {r.triangles} triangles  "
              f"{'FAIL' + detail if wrong else 'ok'}")

    # Textures that are drawn: triangles into one; that one and a given one
    # into a second; the mip levels of both; and both on a surface.
    at, width, height = 0x180000, 100, 80
    mem = {}
    both = Both(mem, (RAST, raster_model.RasterModel(mem)))
    r = Raster(both, at, width, height, fmt)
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
    print(f"drawn textures: 64x64, 32x32, 64x16 and 4x32 with their mip levels, on {width}x{height}, {r.triangles} triangles, "
          f"{r.fetches()} blocks fetched since the last change  {'FAIL' + detail if wrong else 'ok'}")
    print(("FAILED" if failures else "all ok") + f" (triangles sent as {SENT_AS[fmt]})")
    return 1 if failures else 0


def main():
    import argparse

    from hostlink import add_link_options, open_link

    parser = argparse.ArgumentParser(description="Draw triangles with the FPGA's rasteriser.")
    add_link_options(parser)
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
                   help="added to the floor's mip level: 0 is the rule, smoother; default -1, sharper")
    p.add_argument("--no-floor", action="store_true", help="the solids only")
    p.add_argument("--no-fog", action="store_true", help="no fog: the floor ends at a hard edge")
    p.add_argument("--no-glass", action="store_true", help="without the ball of glass (alpha blending)")
    p.add_argument("--no-alpha", action="store_true",
                   help="without the lattice (a texture with holes: the alpha test) and the glow (blended by its texture's alpha)")
    p.add_argument("--no-shadows", action="store_true",
                   help="without the solids' shadows on the floor (the multiplying blend mode)")
    p.add_argument("--no-window", action="store_true",
                   help="without the window in the upper left (the scissor rectangle; a texture clamped at its edges)")
    p.add_argument("--no-trilinear", action="store_true",
                   help="each pixel from one mip level of its texture: lines across the floor where the level changes")
    p.add_argument("--linear-color", action="store_true",
                   help="the light at the vertices straight across the screen, not in perspective as the texture is: see the floor")
    p.add_argument("--live", action="store_true",
                   help="the first solid shows a picture that the FPGA draws anew for every frame, into a texture")
    p.add_argument("--no-frieze", action="store_true", help="without the band at the back (a texture of 128 x 16)")
    p.add_argument("--ball", type=int, nargs="?", const=1, default=0, choices=[0, 1, 2],
                   help="the third solid is a ball of 80 faces (2: of 320), whose vertices are shared: for --format indexed")
    p.add_argument("--format", choices=FORMATS, default=None,
                   help="how a triangle is sent: edge parameters and gradients, set up here (obsolete); three vertices "
                        "with their attributes; or vertices in the FPGA's vertex buffer, and indices (default: the "
                        "last of these that the design has)")
    sub.add_parser("caps", help="what the design on the board is and has: its version, capabilities and sizes")
    p = sub.add_parser("check", help="random triangles off screen, compared with the reference model")
    p.add_argument("--format", choices=FORMATS, default=None,
                   help="how a triangle is sent: edge parameters and gradients, set up here (obsolete); three vertices "
                        "with their attributes; or vertices in the FPGA's vertex buffer, and indices (default: the "
                        "last of these that the design has)")
    p.add_argument("--rounds", type=int, default=5)
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--screen", action="store_true", help="draw on the screen, to be watched, and compare all the same")
    p.add_argument("--slow", type=float, nargs="?", const=0.2, default=None, metavar="SECONDS",
                   help="a pause after each triangle (0.2 s if not given): for --screen")
    args = parser.parse_args()

    with open_link(args) as link:
        caps = capabilities(link)
        if args.command == "caps":
            print(capabilities_text(caps))
            return 0
        if wrong_version(caps):
            sys.exit(wrong_version(caps))
        if args.command == "demo":
            return demo(link, args.frames, args.solids, not args.flat, not args.plain, not args.blocky,
                        not args.affine, not args.no_floor, not args.no_mip, args.floor_bias, args.slow, args.live,
                        not args.no_fog, not args.no_trilinear, not args.no_frieze, args.format, args.ball,
                        not args.no_glass, not args.no_alpha, not args.no_window, not args.no_shadows,
                        not args.linear_color)
        return check(link, args.rounds, args.seed, args.screen, args.slow, args.format)


if __name__ == "__main__":
    sys.exit(main())
