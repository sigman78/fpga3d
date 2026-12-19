"""Reference model of the rasteriser, rtl/rast/rasteriser.sv.

It has the hardware's registers and does to a memory and to a depth buffer
exactly what the hardware does, pixel for pixel and in the same order. The
register table is at the top of rtl/rast/rast_regs.sv.

What the hardware draws
-----------------------
One thing: a triangle, described by a list of 16-bit parameter words written
one after the other to the PARAM register; the last one starts the drawing:
the one that makes the list 25 words long, or 43 with shading on.
(The PC works the numbers out: sw/host/raster.py.)

A triangle has one long edge, from its top corner to its bottom corner (the
"major" edge), and two short ones on the other side, one after the other
(the "minor" edges). It is drawn row by row from the top:

    for each row:
        the pixels between the major edge's x and the minor edge's x are
        drawn, starting at the major edge and walking away from it: to the
        right if the major edge is the left one (`dir` 0), to the left if it
        is the right one (`dir` 1);
        then both edges step to the next row.

The first `rows1` rows use the first minor edge, the next `rows2` rows the
second.

An edge is a whole-number x and a remainder. Stepping a row adds `step` to x
and `n` to the remainder `e`; when the remainder reaches `d` it gives one more
pixel to x and loses `d`. With n/d the fractional part of the edge's slope
this follows the true edge exactly, with no rounding that could add up.
An edge's x is the first pixel whose centre is at or to the right of it. So
with the major edge on the left the pixels are x_major .. x_minor - 1, and
with the major edge on the right they are x_major - 1 down to x_minor.

Besides its place, a pixel has values that change evenly across the
triangle: its depth and, with shading on, red, green and blue. Each such
value has three parameters, all 16.16 fixed point:

    start   the value at the first row's first pixel
    row     what is added from a row's first pixel to the next row's, when
            the major edge moves by its whole `step` only
    px      what is added per pixel to the right. Walking to the left it is
            subtracted; and when the major edge takes its extra pixel, the
            next row's first pixel is one further right, and gets it added.

What happens to a pixel
-----------------------
It is drawn only inside the destination surface. With the depth test on, it
is drawn only if its depth is less than the depth buffer's value there; with
depth writing on, a drawn pixel's depth replaces that value. The depth buffer
has DEPTH_WORDS entries, addressed by y * width + x: pixels past its end fail
the depth test and are never written to it. The upper half of the 16.16 depth
is what is compared and stored.

Its colour is the COLOR register's, or with shading on the red, green and
blue worked out for it (8 bits each: bits 23..16 of the 16.16 values). That
has 8 bits per part where the memory has 5, 6 and 5. Without dithering the
lowest bits are cut off. With dithering a number that depends on where the
pixel is (0 to 7, from a 4x4 pattern) is added first, so that an area of a
colour between two of the memory's colours comes out as a mix of both.
"""

AW = 24
MASK = (1 << AW) - 1
M16 = 0xFFFF
M32 = 0xFFFFFFFF
MAX_SIZE = 1024
DEPTH_WORDS = 320 * 240
FAR = 0xFFFF             # what a cleared depth buffer holds

# Register offsets within the rasteriser's block. Keep in step with rtl/rast/rast_regs.sv.
CTRL, DST_BASE, DST_SIZE, MODE, PARAM, COLOR = 0x00, 0x04, 0x08, 0x0C, 0x10, 0x14

CTRL_CLEAR_DEPTH = 1
MODE_DEPTH_TEST = 1
MODE_DEPTH_WRITE = 2
MODE_SHADE = 4
MODE_DITHER = 8
MODE_MASK = 0xF

# The parameter words of a triangle, in the order they are written.
P_FLAGS, P_Y, P_ROWS1, P_ROWS2 = 0, 1, 2, 3
P_MAJOR, P_MINOR1, P_MINOR2 = 4, 9, 14      # five words each: x, step, e, n, d
P_Z = 19                                    # six words each: start, row, px; low half first
P_R, P_G, P_B = 25, 31, 37                  # only with shading on
PARAMS_FLAT = 25
PARAMS_SHADE = 43
FLAG_DIR = 1                                # the major edge is the right one: walk to the left

BAYER = [[0, 8, 2, 10], [12, 4, 14, 6], [3, 11, 1, 9], [15, 7, 13, 5]]


def signed16(value):
    value &= M16
    return value - 0x10000 if value & 0x8000 else value


def edge_step(x, e, step, n, d):
    """One row down an edge. Returns the new x and remainder, and whether x
    took its extra pixel. All values are 16-bit words."""
    total = e + n                       # 17 bits
    extra = total >= d
    if extra:
        total -= d
    return (x + step + extra) & M16, total & M16, extra


def expand565(color):
    """An RGB565 word to 8 bits per part: the upper bits repeated below."""
    r, g, b = color >> 11, (color >> 5) & 0x3F, color & 0x1F
    return r << 3 | r >> 2, g << 2 | g >> 4, b << 3 | b >> 2


def to565(r, g, b, x, y, dither):
    """8 bits per part to an RGB565 word, for the pixel at x, y."""
    if dither:
        t = BAYER[y & 3][x & 3]
        r, g, b = min(255, r + (t >> 1)), min(255, g + (t >> 2)), min(255, b + (t >> 1))
    return (r >> 3) << 11 | (g >> 2) << 5 | (b >> 3)


class RasterModel:
    def __init__(self, mem, depth_words=DEPTH_WORDS):
        """`mem` is indexed by word address for writing."""
        self.mem = mem
        self.depth = [0] * depth_words   # as a block RAM is after configuration
        self.dst_base = 0
        self.dst_w, self.dst_h = 320, 240
        self.mode = MODE_DEPTH_TEST | MODE_DEPTH_WRITE
        self.color = 0
        self.params = [0] * PARAMS_SHADE
        self.count = 0                   # parameter words received

    # ---- registers ---------------------------------------------------------
    def write(self, addr, value):
        value &= M32
        size = lambda field: min(field & 0x7FF, MAX_SIZE)  # noqa: E731
        if addr == CTRL:
            self.count = 0               # any write starts the parameter list afresh
            if value & CTRL_CLEAR_DEPTH:
                self.depth = [FAR] * len(self.depth)
        elif addr == DST_BASE:
            self.dst_base = value & MASK
        elif addr == DST_SIZE:
            self.dst_w, self.dst_h = size(value), size(value >> 16)
        elif addr == MODE:
            self.mode = value & MODE_MASK
        elif addr == COLOR:
            self.color = value & M16
        elif addr == PARAM:
            self.params[self.count] = value & M16
            self.count += 1
            # (>= and not ==: shading may have been turned off within a list.)
            if self.count >= (PARAMS_SHADE if self.mode & MODE_SHADE else PARAMS_FLAT):
                self.count = 0
                self._triangle()

    def read(self, addr):
        return {
            CTRL: 0,  # never busy: the model finishes each command at once
            DST_BASE: self.dst_base,
            DST_SIZE: self.dst_h << 16 | self.dst_w,
            MODE: self.mode,
            PARAM: self.count,
            COLOR: self.color,
        }.get(addr, 0)

    # ---- drawing -----------------------------------------------------------
    def _triangle(self):
        p = self.params
        shade = bool(self.mode & MODE_SHADE)
        left = bool(p[P_FLAGS] & FLAG_DIR)                # walking to the left
        y, rows1, rows2 = p[P_Y], p[P_ROWS1], p[P_ROWS2]
        x_major, e_major = p[P_MAJOR], p[P_MAJOR + 2]
        x_minor, e_minor = p[P_MINOR1], p[P_MINOR1 + 2]
        minor = P_MINOR1

        # The values that change across the triangle: depth, and with shading
        # red, green, blue. (Without it those three are not looked at.)
        places = [P_Z] + ([P_R, P_G, P_B] if shade else [])
        value = [p[at] | p[at + 1] << 16 for at in places]          # at the row's first pixel
        per_row = [p[at + 2] | p[at + 3] << 16 for at in places]
        per_px = [p[at + 4] | p[at + 5] << 16 for at in places]

        for i in range(rows1 + rows2):
            if i == rows1:                                           # on to the second minor edge
                minor = P_MINOR2
                x_minor, e_minor = p[minor], p[minor + 2]
            row = signed16(y)
            if 0 <= row < self.dst_h:
                if left:
                    first, count = signed16(x_major) - 1, signed16(x_major) - max(signed16(x_minor), 0)
                else:
                    first, count = signed16(x_major), min(signed16(x_minor), self.dst_w) - signed16(x_major)
                here = list(value)
                for k in range(count):
                    x = first - k if left else first + k
                    if 0 <= x < self.dst_w:        # the others only move the values along
                        self._pixel(x, row, here, shade)
                    here = [(v - s if left else v + s) & M32 for v, s in zip(here, per_px)]
            y = (y + 1) & M16
            x_major, e_major, extra = edge_step(x_major, e_major, p[P_MAJOR + 1], p[P_MAJOR + 3], p[P_MAJOR + 4])
            x_minor, e_minor, _ = edge_step(x_minor, e_minor, p[minor + 1], p[minor + 3], p[minor + 4])
            value = [(v + r + (s if extra else 0)) & M32 for v, r, s in zip(value, per_row, per_px)]

    def _pixel(self, x, row, here, shade):
        at = row * self.dst_w + x
        depth = here[0] >> 16
        known = at < len(self.depth)
        if self.mode & MODE_DEPTH_TEST and not (known and depth < self.depth[at]):
            return
        if self.mode & MODE_DEPTH_WRITE and known:
            self.depth[at] = depth
        r, g, b = [(v >> 16) & 0xFF for v in here[1:4]] if shade else expand565(self.color)
        self.mem[(self.dst_base + at) & MASK] = to565(r, g, b, x, row, bool(self.mode & MODE_DITHER))
