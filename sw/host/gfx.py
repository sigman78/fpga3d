"""Drawing with the FPGA's 2D accelerator (rtl/blit/blitter.sv) from the PC.

    from hostlink import HostLink
    from gfx import Gfx, rgb

    with HostLink() as link:
        g = Gfx(link)
        g.clear(rgb(0, 0, 64))
        g.fill(20, 30, 100, 50, rgb(255, 200, 0))
        g.box(18, 28, 104, 54, rgb(255, 255, 255))
        g.copy(20, 30, 100, 50, 150, 120)       # that rectangle again, further down
        g.show()

`link` is anything with write(addr, value) and read(addr) for the register bus:
a HostLink, or in the tests a stand-in that runs the reference model.

What each command does exactly is written down in sim/models/blit_model.py;
the register table is at the top of rtl/blit/blit_regs.sv, and the addresses
below must stay in step with it.

From the shell (after `source scripts/env.sh`), on the board:

    python sw/host/gfx.py demo            # sprites bouncing over a background
    python sw/host/gfx.py check           # random drawing, compared with the model
"""

import random
import sys
import time
from pathlib import Path

BLT = 0x0400
BLT_CTRL = BLT + 0x00
BLT_DST_BASE = BLT + 0x04
BLT_DST_SIZE = BLT + 0x08
BLT_SRC_BASE = BLT + 0x0C
BLT_SRC_STRIDE = BLT + 0x10
BLT_XY = BLT + 0x14
BLT_SIZE = BLT + 0x18
BLT_SRC_XY = BLT + 0x1C
BLT_COLOR = BLT + 0x20
BLT_KEY = BLT + 0x24

OP_FILL, OP_BOX, OP_COPY = 1, 2, 3
CTRL_KEY = 1 << 4
BUSY = 1

FB_CTRL = 0x0300
FB_BASE = 0x0304
FRAMES = 0x0010

# Commands are sent without waiting for the one before. The FPGA holds what
# arrives meanwhile in a 4096-byte FIFO, which takes the serial line 14 ms to
# fill at 3 Mbaud: over 1,100,000 clocks. After about this many clocks' worth
# of drawing with no reply in between, the library waits for the FPGA to catch
# up. (Gfx and Raster each count their own, so it can be twice this.)
SYNC_CLOCKS = 300_000


def rgb(r, g, b):
    """0..255 each, to the RGB565 word the framebuffer holds."""
    return (r >> 3) << 11 | (g >> 2) << 5 | (b >> 3)


def xy(x, y):
    return (y & 0xFFFF) << 16 | (x & 0xFFFF)


class Gfx:
    def __init__(self, link, base=0, width=320, height=240):
        """Draws into the surface of `width` x `height` pixels at memory word
        address `base`, and copies from the same surface, until told otherwise
        with target() and source()."""
        self.link = link
        self._sent = {}   # register values as the FPGA has them, to skip repeats
        self._work = 0    # clocks of drawing sent since the FPGA was last known to be idle
        self.width, self.height = width, height
        self.target(base, width, height)
        self.source(base, width)

    def _set(self, addr, value):
        if self._sent.get(addr) != value:
            self.link.write(addr, value)
            self._sent[addr] = value

    # ---- surfaces ----------------------------------------------------------
    def target(self, base, width=None, height=None):
        """The surface drawn into from now on."""
        self.base = base
        self.width = self.width if width is None else width
        self.height = self.height if height is None else height
        self._set(BLT_DST_BASE, base)
        self._set(BLT_DST_SIZE, self.height << 16 | self.width)

    def source(self, base, stride=None):
        """The surface copy() takes its pixels from; `stride` is its width."""
        self._set(BLT_SRC_BASE, base)
        self._set(BLT_SRC_STRIDE, self.width if stride is None else stride)

    # ---- drawing -----------------------------------------------------------
    def fill(self, x, y, w, h, color):
        """A filled rectangle. Parts outside the surface are left out."""
        self._rect(x, y, w, h)
        self._set(BLT_COLOR, color)
        self._command(OP_FILL, rows=h, per_row=w + 12)

    def box(self, x, y, w, h, color):
        """The outline of a rectangle, one pixel thick."""
        self._rect(x, y, w, h)
        self._set(BLT_COLOR, color)
        self._command(OP_BOX, rows=h + 1, per_row=24, extra=2 * w)

    def clear(self, color=0):
        self.fill(0, 0, self.width, self.height, color)

    def copy(self, src_x, src_y, w, h, x, y, key=None):
        """Copy the rectangle src_x, src_y, w, h of the source surface to x, y.
        With `key`, source pixels of that colour are transparent."""
        self._rect(x, y, w, h)
        self._set(BLT_SRC_XY, xy(src_x, src_y))
        if key is not None:
            self._set(BLT_KEY, key)
        self._command(OP_COPY | (CTRL_KEY if key is not None else 0), rows=h, per_row=5 * w // 2 + 40)

    def _rect(self, x, y, w, h):
        if not (-32768 <= x <= 32767 and -32768 <= y <= 32767 and 0 <= w <= 65535 and 0 <= h <= 65535):
            raise ValueError(f"rectangle {x}, {y}, {w}, {h} does not fit the registers")
        self._set(BLT_XY, xy(x, y))
        self._set(BLT_SIZE, h << 16 | w)

    def _command(self, ctrl, rows, per_row, extra=0):
        """Send a command, and keep count of the time it may take: `rows`
        rows of `per_row` clocks, generously, for what is left after clipping."""
        self.link.write(BLT_CTRL, ctrl)
        self._work += min(rows, self.height) * min(per_row, 3 * self.width + 40) + min(extra, 2 * self.width) + 30
        if self._work > SYNC_CLOCKS:
            self.sync()

    def sync(self):
        """Return when the FPGA has finished everything sent so far. (The
        write waits for the drawing, and the reply to the read comes after it.)"""
        self.link.write(BLT_CTRL, 0)
        self.link.read(BLT_CTRL)
        self._work = 0

    # ---- display -----------------------------------------------------------
    def wait(self):
        """Return when everything drawn so far is in the memory. (A register
        write waits for the command before it, so one that changes nothing is
        enough.)"""
        self.link.write(BLT_CTRL, 0)

    def show(self, base=None):
        """Put a surface on the screen (the one drawn into, unless `base` is
        given), from the next frame on, once the drawing is finished."""
        self.wait()
        self.link.write(FB_BASE, self.base if base is None else base)
        self.link.write(FB_CTRL, 1)

    def next_frame(self):
        """Return at the start of the next frame."""
        frame = self.link.read(FRAMES)
        while self.link.read(FRAMES) == frame:
            pass
        self._work = 0


# ---- the demo and the on-board check -----------------------------------------
KEY = 0xF81F   # magenta: the transparent colour of the demo's sprites
BALL = 32      # sprite size


def draw_ball(g, x, y, dark, light):
    """A shaded ball of BALL x BALL pixels, out of one-pixel-high fills."""
    r = BALL // 2
    for row in range(BALL):
        dy = row - r + 0.5
        half = int((r * r - dy * dy) ** 0.5 + 0.5)
        g.fill(x + r - half, y + row, 2 * half, 1, dark)
        # The lit part: a smaller circle, up and to the left.
        ly = row - r * 0.7
        if abs(ly) < r * 0.55:
            lhalf = int(((r * 0.55) ** 2 - ly * ly) ** 0.5 + 0.5)
            g.fill(x + int(r * 0.75) - lhalf, y + row, 2 * lhalf, 1, light)
    g.fill(x + r // 2, y + r // 3, 3, 2, 0xFFFF)


def demo(link, frames, count, seed=1):
    """Sprites bouncing over a background, everything drawn by the FPGA: the
    PC sends rectangles only. Two pages are drawn in turn and shown when
    complete, so no half-drawn frame is ever on screen."""
    W, H = 320, 240
    pages, background, sheet = [0, W * H], 2 * W * H, 3 * W * H
    colours = [((200, 30, 30), (255, 130, 110)), ((30, 150, 40), (140, 240, 130)),
               ((40, 70, 220), (140, 170, 255)), ((220, 170, 20), (255, 235, 140))]
    g = Gfx(link, pages[0], W, H)

    # The sprite sheet: the balls side by side on the key colour.
    g.target(sheet, BALL * len(colours), BALL)
    g.clear(KEY)
    for i, (dark, light) in enumerate(colours):
        draw_ball(g, BALL * i, 0, rgb(*dark), rgb(*light))

    # The background: a sky in bands, a floor in tiles, a frame around it all.
    g.target(background, W, H)
    for band in range(20):
        g.fill(0, 8 * band, W, 8, rgb(10 + 3 * band, 20 + 6 * band, 90 + 8 * band))
    for ty in range(5):
        for tx in range(20):
            shade = 60 + 25 * ((tx + ty) % 2) + 12 * ty
            g.fill(16 * tx, 160 + 16 * ty, 16, 16, rgb(shade, shade // 2, shade // 4))
    for i in range(3):
        g.box(i, i, W - 2 * i, H - 2 * i, rgb(255 - 60 * i, 255 - 60 * i, 255))
    g.box(100, 20, 120, 30, rgb(255, 255, 0))
    g.fill(102, 22, 116, 26, rgb(0, 0, 0))
    for i in range(8):
        g.fill(106 + 14 * i, 26, 10, 18, rgb(255 if i & 1 else 60, 255 if i & 2 else 60, 255 if i & 4 else 60))

    rng = random.Random(seed)
    balls = [dict(x=rng.uniform(-BALL, W), y=rng.uniform(-BALL, H - BALL), dx=rng.uniform(-3, 3),
                  dy=rng.uniform(-2, 2), kind=i % len(colours)) for i in range(count)]

    first_frame = link.read(FRAMES)
    started = time.perf_counter()
    back, drawn = 0, 0
    try:
        while frames is None or drawn < frames:
            g.target(pages[back])
            g.source(background, W)
            g.copy(0, 0, W, H, 0, 0)
            g.source(sheet, BALL * len(colours))
            for b in balls:
                # They bounce half a ball outside the screen, to show the clipping.
                b["x"] += b["dx"]
                b["y"] += b["dy"]
                if not -BALL / 2 <= b["x"] <= W - BALL / 2:
                    b["dx"] = -b["dx"]
                if not -BALL / 2 <= b["y"] <= H - BALL / 2:
                    b["dy"] = -b["dy"]
                g.copy(BALL * b["kind"], 0, BALL, BALL, int(b["x"]), int(b["y"]), key=KEY)
            g.show(pages[back])
            g.next_frame()
            back ^= 1
            drawn += 1
    except KeyboardInterrupt:
        pass
    seconds = time.perf_counter() - started
    shown = (link.read(FRAMES) - first_frame) & 0xFFFFFFFF
    print(f"{drawn} frames drawn in {seconds:.1f} s ({drawn / seconds:.1f} a second); "
          f"the display showed {shown} frames meanwhile")
    return 0


def check(link, rounds, seed=1):
    """Random drawing on the board and on the reference model, in a part of
    the memory that is not on screen; then the board's memory is read back
    and compared with the model's."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "sim" / "models"))
    import blit_model

    class Both:
        """Register writes go to the board and to the model."""
        def __init__(self, model):
            self.model = model

        def write(self, addr, value):
            link.write(addr, value)
            if BLT <= addr < BLT + 0x100:
                self.model.write(addr - BLT, value)

        def read(self, addr):
            return link.read(addr)

    rng = random.Random(seed)
    failures = 0
    for n in range(rounds):
        width, height = rng.randint(8, 200), rng.randint(8, 120)
        stride, sheet_h = rng.randint(8, 100), 40
        base = rng.randrange(0x100000, 0xF00000)
        sheet = base + width * height + rng.randint(0, 5000)
        # Both start from the same contents.
        mem = dict(enumerate([rng.getrandbits(16) for _ in range(width * height)], base))
        mem.update(enumerate([rng.choice([KEY, rng.getrandbits(16)]) for _ in range(stride * sheet_h)], sheet))
        link.mem_write(base, [mem[base + i] for i in range(width * height)])
        link.mem_write(sheet, [mem[sheet + i] for i in range(stride * sheet_h)])

        g = Gfx(Both(blit_model.BlitModel(mem)), base, width, height)
        commands = 60
        for _ in range(commands):
            x, y = rng.randint(-width // 2, width), rng.randint(-height // 2, height)
            w, h = rng.randint(1, width), rng.randint(1, height)
            kind = rng.randrange(4)
            if kind == 0:
                g.fill(x, y, w, h, rng.getrandbits(16))
            elif kind == 1:
                g.box(x, y, w, h, rng.getrandbits(16))
            elif kind == 2:     # within the surface, usually overlapping
                g.source(base, width)
                sx, sy = rng.randint(0, width - w), rng.randint(0, height - h)
                g.copy(sx, sy, w, h, sx + rng.randint(-w, w), sy + rng.randint(-h, h))
            else:               # from the sheet, with the key colour
                g.source(sheet, stride)
                w, h = min(w, stride), min(h, sheet_h)
                g.copy(rng.randint(0, stride - w), rng.randint(0, sheet_h - h), w, h, x, y, key=KEY)
        got = link.mem_read(base, width * height)   # waits for the drawing by itself
        wrong = [i for i in range(width * height) if got[i] != mem[base + i]]
        failures += bool(wrong)
        detail = ""
        if wrong:
            i = wrong[0]
            detail = (f": {len(wrong)} pixels differ, first at {i % width}, {i // width}: "
                      f"board 0x{got[i]:04x}, model 0x{mem[base + i]:04x}")
        print(f"round {n + 1}: {width}x{height} at 0x{base:06x}, {commands} commands  "
              f"{'FAIL' + detail if wrong else 'ok'}")
    print("FAILED" if failures else "all ok")
    return 1 if failures else 0


def main():
    import argparse

    from hostlink import BAUD, HostLink

    parser = argparse.ArgumentParser(description="Draw with the FPGA's 2D accelerator.")
    parser.add_argument("--port", default="/dev/ttyUSB0")
    parser.add_argument("--baud", type=int, default=BAUD, help="as the bitstream was built: UART_BAUD in the Makefile")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("demo", help="sprites bouncing over a background; Ctrl-C stops it")
    p.add_argument("--frames", type=int, default=None, help="stop after this many (default: run on)")
    p.add_argument("--sprites", type=int, default=12)
    p = sub.add_parser("check", help="random drawing off screen, compared with the reference model")
    p.add_argument("--rounds", type=int, default=5)
    p.add_argument("--seed", type=int, default=1)
    args = parser.parse_args()

    with HostLink(args.port, args.baud) as link:
        if args.command == "demo":
            return demo(link, args.frames, args.sprites)
        return check(link, args.rounds, args.seed)


if __name__ == "__main__":
    sys.exit(main())
