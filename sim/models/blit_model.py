"""Reference model of the 2D accelerator, rtl/blit/blitter.sv.

It has the hardware's registers and does to a memory exactly what the hardware
does to the SDRAM, word for word: the tests run the same register writes
through both and compare the memories. It is also the place where the rules
are written down in the plainest form; the register table itself is at the top
of rtl/blit/blit_regs.sv.

The rules
---------
A surface is a rectangle of 16-bit pixels in memory, one word per pixel, line
after line: pixel (x, y) is the word at base + y * width + x.

  FILL   the rectangle x, y, w, h of the destination surface gets one colour.
  BOX    its outline, one pixel thick, gets one colour.
  COPY   it gets the pixels of a rectangle of the same size in the source
         surface, whose top left corner is SRC_XY. With the key option, source
         pixels of the key colour are left out: what was there before stays.

x and y are signed, so a rectangle may lie partly or wholly outside the
destination surface; only the part inside is drawn, and for a COPY the source
rectangle shrinks with it. Nothing is ever written outside the surface.

A COPY reads each row completely before writing it, and goes through the rows
from the bottom up when the destination is lower than the source (y > source
y), from the top down otherwise. Within one surface that makes any overlap of
source and destination come out as if the source had been copied aside first.
"""

AW = 24                  # memory address bits
MASK = (1 << AW) - 1
MAX_SIZE = 1024          # largest surface width, height and stride

# Register offsets within the blitter's block. Keep in step with rtl/blit/blit_regs.sv.
CTRL, DST_BASE, DST_SIZE, SRC_BASE, SRC_STRIDE, XY, SIZE, SRC_XY, COLOR, KEY = range(0x00, 0x28, 4)

OP_FILL, OP_BOX, OP_COPY = 1, 2, 3
CTRL_KEY = 1 << 4


def signed16(value):
    value &= 0xFFFF
    return value - 0x10000 if value & 0x8000 else value


def clip(pos, length, limit, src):
    """One axis. `length` pixels starting at `pos` are wanted, the surface has
    pixels 0 .. limit-1, and `src` is the source coordinate that goes with
    `pos`. Returns None if nothing is left, else (first, count, src_first)."""
    low = max(pos, 0)
    high = min(pos + length, limit)
    if high <= low:
        return None
    return low, high - low, (src + low - pos) & 0xFFFF


class BlitModel:
    def __init__(self, mem):
        """`mem` is indexed by word address for reading and writing."""
        self.mem = mem
        self.dst_base = 0
        self.dst_w, self.dst_h = 320, 240
        self.src_base = 0
        self.src_stride = 320
        self.x = self.y = 0          # signed
        self.w = self.h = 0
        self.src_x = self.src_y = 0
        self.color = 0
        self.key = 0

    # ---- registers ---------------------------------------------------------
    def write(self, addr, value):
        value &= 0xFFFFFFFF
        size = lambda field: min(field & 0x7FF, MAX_SIZE)  # noqa: E731
        if addr == CTRL:
            self._command(value & 3, bool(value & CTRL_KEY))
        elif addr == DST_BASE:
            self.dst_base = value & MASK
        elif addr == DST_SIZE:
            self.dst_w, self.dst_h = size(value), size(value >> 16)
        elif addr == SRC_BASE:
            self.src_base = value & MASK
        elif addr == SRC_STRIDE:
            self.src_stride = size(value)
        elif addr == XY:
            self.x, self.y = signed16(value), signed16(value >> 16)
        elif addr == SIZE:
            self.w, self.h = value & 0xFFFF, value >> 16
        elif addr == SRC_XY:
            self.src_x, self.src_y = value & 0xFFFF, value >> 16
        elif addr == COLOR:
            self.color = value & 0xFFFF
        elif addr == KEY:
            self.key = value & 0xFFFF

    def read(self, addr):
        return {
            CTRL: 0,  # never busy: the model finishes each command at once
            DST_BASE: self.dst_base,
            DST_SIZE: self.dst_h << 16 | self.dst_w,
            SRC_BASE: self.src_base,
            SRC_STRIDE: self.src_stride,
            XY: (self.y & 0xFFFF) << 16 | (self.x & 0xFFFF),
            SIZE: self.h << 16 | self.w,
            SRC_XY: self.src_y << 16 | self.src_x,
            COLOR: self.color,
            KEY: self.key,
        }.get(addr, 0)

    # ---- commands ----------------------------------------------------------
    def _command(self, op, use_key):
        if self.w == 0 or self.h == 0:
            return
        x, y, w, h = self.x, self.y, self.w, self.h
        if op == OP_FILL:
            self._rect(x, y, w, h, copy=False)
        elif op == OP_BOX:
            self._rect(x, y, w, 1, copy=False)          # top
            self._rect(x, y + h - 1, w, 1, copy=False)  # bottom
            self._rect(x, y, 1, h, copy=False)          # left
            self._rect(x + w - 1, y, 1, h, copy=False)  # right
        elif op == OP_COPY:
            self._rect(x, y, w, h, copy=True, use_key=use_key)

    def _rect(self, x, y, w, h, copy, use_key=False):
        across = clip(x, w, self.dst_w, self.src_x)
        down = clip(y, h, self.dst_h, self.src_y)
        if across is None or down is None:
            return
        x0, width, src_x0 = across
        y0, height, src_y0 = down

        # From the bottom up if the destination is lower than the source.
        up = copy and self.y > self.src_y
        row = y0 + height - 1 if up else y0
        src_row = (src_y0 + height - 1) & 0xFFFF if up else src_y0
        dst_addr = (self.dst_base + row * self.dst_w + x0) & MASK
        src_addr = (self.src_base + src_row * self.src_stride + src_x0) & MASK
        for _ in range(height):
            if copy:
                line = [self.mem[(src_addr + i) & MASK] for i in range(width)]
                for i, pixel in enumerate(line):
                    if not (use_key and pixel == self.key):
                        self.mem[(dst_addr + i) & MASK] = pixel
            else:
                for i in range(width):
                    self.mem[(dst_addr + i) & MASK] = self.color
            dst_addr = (dst_addr + (-self.dst_w if up else self.dst_w)) & MASK
            src_addr = (src_addr + (-self.src_stride if up else self.src_stride)) & MASK
