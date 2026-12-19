"""Reference model of the rasteriser, rtl/rast/rasteriser.sv.

It has the hardware's registers and does to a memory and to a depth buffer
exactly what the hardware does, pixel for pixel and in the same order. The
register table is at the top of rtl/rast/rast_regs.sv.

What the hardware draws
-----------------------
One thing: a trapezoid with horizontal top and bottom, in one colour. It is
described by 19 parameter words (the P_ names below), written one after the
other to the PARAM register; the 19th starts the drawing.

    for each of `rows` rows, starting at row `y`:
        the pixels from the left edge's x up to, not including, the right
        edge's x are drawn, each with a depth that starts at `z` for the
        left edge's pixel and grows by `zx` per pixel;
        then both edges step to the next row, and so does `z`.

An edge is a whole-number x and a remainder. Stepping a row adds `step` to x
and `n` to the remainder `e`; when the remainder reaches `d` it gives one more
pixel to x and loses `d`. With n/d the fractional part of the edge's slope
this follows the true edge exactly, with no rounding that could add up.
(The PC works out the numbers: sw/host/raster.py.)

The depth of the row's first pixel steps by `zrow` per row, and by `zx` more
whenever the left edge took its extra pixel: the first pixel moved one further
to the right, so its depth is one pixel's worth further along.

A pixel is drawn only inside the destination surface. With the depth test on,
it is drawn only if its depth is less than the depth buffer's value there;
with depth writing on, a drawn pixel's depth replaces that value. The depth
buffer has DEPTH_WORDS entries, addressed by y * width + x: pixels past its
end fail the depth test and are never written to it.

Depths are 16.16 fixed point; the upper half is what is compared and stored.
"""

AW = 24
MASK = (1 << AW) - 1
M16 = 0xFFFF
M32 = 0xFFFFFFFF
MAX_SIZE = 1024
DEPTH_WORDS = 320 * 240
FAR = 0xFFFF             # what a cleared depth buffer holds

# Register offsets within the rasteriser's block. Keep in step with rtl/rast/rast_regs.sv.
CTRL, DST_BASE, DST_SIZE, MODE, PARAM = 0x00, 0x04, 0x08, 0x0C, 0x10

CTRL_CLEAR_DEPTH = 1
MODE_DEPTH_TEST = 1
MODE_DEPTH_WRITE = 2

# The parameter words of a trapezoid, in the order they are written.
(P_COLOR,
 P_Y, P_ROWS,
 P_LX, P_LSTEP, P_LE, P_LN, P_LD,       # left edge
 P_RX, P_RSTEP, P_RE, P_RN, P_RD,       # right edge
 P_Z_LO, P_Z_HI,                        # depth of the first row's first pixel
 P_ZROW_LO, P_ZROW_HI,                  # added per row
 P_ZX_LO, P_ZX_HI) = range(19)          # added per pixel
PARAMS = 19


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


class RasterModel:
    def __init__(self, mem, depth_words=DEPTH_WORDS):
        """`mem` is indexed by word address for writing."""
        self.mem = mem
        self.depth = [0] * depth_words   # as a block RAM is after configuration
        self.dst_base = 0
        self.dst_w, self.dst_h = 320, 240
        self.mode = MODE_DEPTH_TEST | MODE_DEPTH_WRITE
        self.params = [0] * PARAMS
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
            self.mode = value & 3
        elif addr == PARAM:
            self.params[self.count] = value & M16
            self.count += 1
            if self.count == PARAMS:
                self.count = 0
                self._trapezoid()

    def read(self, addr):
        return {
            CTRL: 0,  # never busy: the model finishes each command at once
            DST_BASE: self.dst_base,
            DST_SIZE: self.dst_h << 16 | self.dst_w,
            MODE: self.mode,
            PARAM: self.count,
        }.get(addr, 0)

    # ---- drawing -----------------------------------------------------------
    def _trapezoid(self):
        p = self.params
        color = p[P_COLOR]
        y, rows = p[P_Y], p[P_ROWS]
        xl, el = p[P_LX], p[P_LE]
        xr, er = p[P_RX], p[P_RE]
        z = p[P_Z_HI] << 16 | p[P_Z_LO]
        zrow = p[P_ZROW_HI] << 16 | p[P_ZROW_LO]
        zx = p[P_ZX_HI] << 16 | p[P_ZX_LO]
        test = bool(self.mode & MODE_DEPTH_TEST)
        keep = bool(self.mode & MODE_DEPTH_WRITE)

        for _ in range(rows):
            row = signed16(y)
            if 0 <= row < self.dst_h:
                line = row * self.dst_w
                zz = z
                # From the left edge, also where that is left of the surface
                # (those pixels only move the depth along), to the right
                # edge or the surface's, whichever comes first.
                for x in range(signed16(xl), min(signed16(xr), self.dst_w)):
                    if x >= 0:
                        at = line + x
                        depth = zz >> 16
                        known = at < len(self.depth)
                        if not test or (known and depth < self.depth[at]):
                            if keep and known:
                                self.depth[at] = depth
                            self.mem[(self.dst_base + at) & MASK] = color
                    zz = (zz + zx) & M32
            y = (y + 1) & M16
            xl, el, extra = edge_step(xl, el, p[P_LSTEP], p[P_LN], p[P_LD])
            xr, er, _ = edge_step(xr, er, p[P_RSTEP], p[P_RN], p[P_RD])
            z = (z + zrow + (zx if extra else 0)) & M32
