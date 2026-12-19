"""Tests of the 2D accelerator's reference model and of the PC-side drawing
library, without any simulator.

The model (sim/models/blit_model.py) is what the RTL is compared with, so it
is checked here against the plainest possible statement of each command, made
pixel by pixel on a picture kept as a list of rows. The library
(sw/host/gfx.py) is run on top of the model through a stand-in for the link.
"""

import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "sim" / "models"))
sys.path.insert(0, str(ROOT / "sw" / "host"))

import blit_model as bm  # noqa: E402
import gfx  # noqa: E402


class Memory(dict):
    """Word-addressed memory: what was never written reads as a value made
    from the address, so a read from the wrong place shows."""

    def __missing__(self, addr):
        return (addr * 0x9E37 + 0x1234) & 0xFFFF


class ModelLink:
    """Stands in for the serial link: register writes go to the model."""

    def __init__(self, model):
        self.model = model
        self.writes = 0

    def write(self, addr, value):
        self.writes += 1
        if gfx.BLT <= addr < gfx.BLT + 0x100:
            self.model.write(addr - gfx.BLT, value)

    def read(self, addr):
        return self.model.read(addr - gfx.BLT) if gfx.BLT <= addr < gfx.BLT + 0x100 else 0


class Picture:
    """A surface as a list of rows, with each command stated per pixel."""

    def __init__(self, mem, base, width, height):
        self.width, self.height = width, height
        self.rows = [[mem[base + y * width + x] for x in range(width)] for y in range(height)]

    def inside(self, x, y):
        return 0 <= x < self.width and 0 <= y < self.height

    def fill(self, x, y, w, h, color):
        for py in range(y, y + h):
            for px in range(x, x + w):
                if self.inside(px, py):
                    self.rows[py][px] = color

    def box(self, x, y, w, h, color):
        for py in range(y, y + h):
            for px in range(x, x + w):
                on_outline = px in (x, x + w - 1) or py in (y, y + h - 1)
                if on_outline and self.inside(px, py):
                    self.rows[py][px] = color

    def copy_from(self, source, src_x, src_y, w, h, x, y, key=None):
        """`source` is a function (x, y) -> pixel, of the source as it was
        before the copy."""
        for py in range(y, y + h):
            for px in range(x, x + w):
                if self.inside(px, py):
                    pixel = source(src_x + px - x, src_y + py - y)
                    if key is None or pixel != key:
                        self.rows[py][px] = pixel

    def same_as(self, mem, base):
        for y in range(self.height):
            for x in range(self.width):
                if mem[base + y * self.width + x] != self.rows[y][x]:
                    return f"pixel {x}, {y}: memory has {mem[base + y * self.width + x]:#06x}, expected {self.rows[y][x]:#06x}"
        return None


def random_rect(rng, width, height):
    """Mostly rectangles that touch the surface, hanging over any edge."""
    x = rng.randint(-width // 2, width + 3)
    y = rng.randint(-height // 2, height + 3)
    w = rng.choice([0, 1, 2, rng.randint(1, width), rng.randint(1, 2 * width)])
    h = rng.choice([0, 1, 2, rng.randint(1, height), rng.randint(1, 2 * height)])
    return x, y, w, h


def test_fill_and_box_match_the_definition_and_stay_inside():
    rng = random.Random(1)
    for _ in range(300):
        width, height = rng.randint(1, 40), rng.randint(1, 30)
        base = rng.choice([0, 0x1000, 0xFFFFF0 - width * height])
        mem = Memory()
        g = gfx.Gfx(ModelLink(bm.BlitModel(mem)), base, width, height)
        picture = Picture(mem, base, width, height)
        for _ in range(6):
            x, y, w, h = random_rect(rng, width, height)
            color = rng.getrandbits(16)
            if rng.random() < 0.5:
                g.fill(x, y, w, h, color)
                picture.fill(x, y, w, h, color)
            else:
                g.box(x, y, w, h, color)
                picture.box(x, y, w, h, color)
        assert (wrong := picture.same_as(mem, base)) is None, wrong
        # Nothing was written anywhere else.
        assert all(base <= addr < base + width * height for addr in mem)


def test_copy_within_a_surface_is_as_if_copied_aside_first():
    rng = random.Random(2)
    for _ in range(400):
        width, height = rng.randint(2, 40), rng.randint(2, 30)
        base = 0x2000
        mem = Memory()
        g = gfx.Gfx(ModelLink(bm.BlitModel(mem)), base, width, height)
        picture = Picture(mem, base, width, height)
        for _ in range(3):
            w, h = rng.randint(1, width), rng.randint(1, height)
            src_x, src_y = rng.randint(0, width - w), rng.randint(0, height - h)
            # Mostly overlapping the source, in every direction, and often
            # hanging over an edge of the surface.
            x = src_x + rng.randint(-w, w)
            y = src_y + rng.randint(-h, h)
            key = rng.choice([None, picture.rows[src_y][src_x]])
            before = [row[:] for row in picture.rows]
            g.copy(src_x, src_y, w, h, x, y, key)
            picture.copy_from(lambda sx, sy: before[sy][sx], src_x, src_y, w, h, x, y, key)
            assert (wrong := picture.same_as(mem, base)) is None, wrong
        assert all(base <= addr < base + width * height for addr in mem)


def test_copy_between_surfaces():
    rng = random.Random(3)
    for _ in range(300):
        width, height = rng.randint(1, 40), rng.randint(1, 30)
        stride, src_height = rng.randint(1, 50), rng.randint(1, 30)
        base, src_base = 0x10000, 0x40000
        mem = Memory()
        g = gfx.Gfx(ModelLink(bm.BlitModel(mem)), base, width, height)
        g.source(src_base, stride)
        picture = Picture(mem, base, width, height)
        source = Picture(mem, src_base, stride, src_height)

        w, h = rng.randint(1, stride), rng.randint(1, src_height)
        src_x, src_y = rng.randint(0, stride - w), rng.randint(0, src_height - h)
        x, y = rng.randint(-w, width), rng.randint(-h, height)
        key = rng.choice([None, source.rows[src_y][src_x]])
        g.copy(src_x, src_y, w, h, x, y, key)
        picture.copy_from(lambda sx, sy: source.rows[sy][sx], src_x, src_y, w, h, x, y, key)
        assert (wrong := picture.same_as(mem, base)) is None, wrong
        assert all(base <= addr < base + width * height for addr in mem)


def test_registers_read_back_and_sizes_are_limited():
    model = bm.BlitModel(Memory())
    assert model.read(bm.DST_SIZE) == (240 << 16) | 320
    assert model.read(bm.SRC_STRIDE) == 320
    model.write(bm.DST_BASE, 0xFFABCDEF)
    model.write(bm.XY, gfx.xy(-5, -32768))
    model.write(bm.SIZE, 0xFFFF0007)
    model.write(bm.SRC_XY, 0x12345678)
    model.write(bm.COLOR, 0xFFFF1234)
    model.write(bm.KEY, 0xF81F)
    assert model.read(bm.DST_BASE) == 0xABCDEF
    assert model.read(bm.XY) == 0x8000FFFB
    assert model.read(bm.SIZE) == 0xFFFF0007
    assert model.read(bm.SRC_XY) == 0x12345678
    assert model.read(bm.COLOR) == 0x1234
    assert model.read(bm.KEY) == 0xF81F
    # Widths, heights and strides stop at 1024.
    model.write(bm.DST_SIZE, (1024 << 16) | 1025)
    model.write(bm.SRC_STRIDE, 0x7FF)
    assert model.read(bm.DST_SIZE) == (1024 << 16) | 1024
    assert model.read(bm.SRC_STRIDE) == 1024


def test_library_sends_only_what_changed():
    link = ModelLink(bm.BlitModel(Memory()))
    g = gfx.Gfx(link, 0, 64, 48)
    start = link.writes
    g.fill(1, 2, 3, 4, 0x1111)
    assert link.writes - start == 4           # position, size, colour, command
    g.fill(1, 2, 3, 4, 0x1111)
    assert link.writes - start == 5           # the command alone
    g.box(5, 2, 3, 4, 0x1111)
    assert link.writes - start == 7           # position and command
