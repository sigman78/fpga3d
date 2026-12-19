"""cocotb test for the rasteriser, rtl/rast/rasteriser.sv.

The test plays the host bridge on the register bus and the memory behind the
request port. Every test draws with the PC-side library (sw/host/raster.py)
on top of the reference model (sim/models/raster_model.py), which gives the
list of register writes and the lists of memory writes and reads the model
makes for them. The same register writes then go to the hardware, and the
hardware must make the same memory writes, in the same order, and the same
reads (of textures).

The depth buffer cannot be looked into from here, but every wrong value in it
shows in what is drawn over it later, so the tests draw many triangles over
each other. It is built small here (3000 words, not a whole number of block
RAMs), so that surfaces of a few thousand pixels reach past its end. The
texture store is built for 128 x 128 texels, which still has several block
RAMs in each of its four memories (six, the last one partly used); the
texture tests run a second time with a store for 32 x 32, where each memory
is a single block RAM.
"""

import os
import random
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, Timer
from cocotb_tools.runner import get_runner

from test_raster_model import (put_levels, quad, random_colours, random_levels, random_texture, random_triangle,
                               setup, smooth_texture)  # also puts the model and the library on the path
import raster
import raster_model as rm

ROOT = Path(__file__).resolve().parents[2]
DEPTH_WORDS = 3000
TEX_BITS = int(os.environ.get("RAST_TEX_BITS", "7"))   # the texture store's size in the build under test


class Bench:
    def __init__(self, dut, stall=0.0, seed=0):
        """`stall`: how often the memory is not ready for a request."""
        self.dut = dut
        self.stall = stall
        self.rng = random.Random(seed)
        self.log = []          # memory writes in the order taken: (address, data)
        self.reads = []        # addresses of the memory reads in the order taken
        self.mem = {}          # what the memory holds (words never written read as 0)
        self.answers = []      # reads on their way: (clock from which the answer may come, data)
        self.clock = 0
        self.busy_clocks = 0
        self.errors = []

    async def start(self):
        dut = self.dut
        cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
        dut.rst.value = 1
        dut.bus_valid.value = 0
        dut.bus_write.value = 0
        dut.bus_addr.value = 0
        dut.bus_wdata.value = 0
        dut.req_ready.value = 0
        dut.rsp_valid.value = 0
        dut.rsp_rdata.value = 0
        cocotb.start_soon(self._memory())
        await self.reset()

    async def reset(self):
        dut = self.dut
        dut.rst.value = 1
        await ClockCycles(dut.clk, 3)
        await FallingEdge(dut.clk)
        dut.rst.value = 0
        self.log = []
        self.reads = []
        self.busy_clocks = 0

    async def _memory(self):
        """The memory as the rasteriser sees it: a request is taken in a
        clock in which it is offered and the memory is ready. A read is
        answered some clocks later, answers in the order of the reads.
        Inputs are set at falling edges for the rising edge that follows."""
        dut = self.dut
        waiting = None     # the request that was offered and not taken
        while True:
            await FallingEdge(dut.clk)
            self.clock += 1
            self.busy_clocks += int(dut.busy.value)

            valid = int(dut.req_valid.value)
            write = int(dut.req_write.value) if valid else 0
            request = (int(dut.req_addr.value), int(dut.req_wdata.value) if write else None) if valid else None
            if waiting is not None and request != waiting:
                self.errors.append(f"clock {self.clock}: request {waiting} changed to {request} before it was taken")
            if valid and not int(dut.busy.value):
                self.errors.append(f"clock {self.clock}: a request while not busy")

            ready = self.rng.random() >= self.stall
            dut.req_ready.value = int(ready)
            waiting = None
            if valid and ready and write:
                self.log.append(request)
                self.mem[request[0]] = request[1]
            elif valid and ready:
                self.reads.append(request[0])
                after = max(self.clock + self.rng.randint(2, 6), self.answers[-1][0] + 1 if self.answers else 0)
                self.answers.append((after, self.mem.get(request[0], 0)))
            elif valid:
                waiting = request

            if self.answers and self.answers[0][0] <= self.clock:
                dut.rsp_valid.value = 1
                dut.rsp_rdata.value = self.answers.pop(0)[1]
            else:
                dut.rsp_valid.value = 0
                dut.rsp_rdata.value = self.rng.getrandbits(16)

    async def access(self, write, addr, data=0):
        """One bus access; returns the value read and the clocks it had to wait."""
        dut = self.dut
        dut.bus_valid.value = 1
        dut.bus_write.value = int(write)
        dut.bus_addr.value = addr
        dut.bus_wdata.value = data
        waited = 0
        while True:
            await Timer(1, unit="ns")
            ready = int(dut.bus_ready.value)
            value = int(dut.bus_rdata.value)
            await FallingEdge(dut.clk)
            if ready:
                break
            waited += 1
            assert waited < 2_000_000, "the bus access never finished"
        dut.bus_valid.value = 0
        return value, waited

    async def write(self, addr, data):
        return (await self.access(True, addr, data))[1]

    async def read(self, addr):
        return (await self.access(False, addr))[0]

    async def wait(self):
        """Until everything drawn is in the memory: as the library does it."""
        await self.write(rm.CTRL, 0)
        assert await self.read(rm.CTRL) == 0
        assert int(self.dut.req_valid.value) == 0


def first_difference(got, expected):
    for i, (a, b) in enumerate(zip(got, expected)):
        if a != b:
            return f"write {i}: hardware {a}, model {b}"
    if len(got) != len(expected):
        return f"hardware made {len(got)} writes, the model {len(expected)}"
    return None


async def compare(bench, draw, base=0, width=40, height=30, seed=0, textures=None):
    """Run the same drawing on the model and, after a reset, on the hardware.
    The depth buffer and the texture store survive a reset, in the hardware:
    `draw` starts by clearing the one and loads the other before using it.
    `textures`: what is in the memory beforehand, {address: pictures that
    follow each other there, each a list of rows of words}.
    Returns the number of memory writes."""
    mem, _model, link, r = setup(width, height, base, depth_words=DEPTH_WORDS, tex_bits=TEX_BITS)
    for at, pictures in (textures or {}).items():
        put_levels(mem, pictures, at)
    before = dict(mem)
    draw(r, random.Random(seed))
    await bench.reset()
    bench.mem = before
    for addr, value in link.sent:
        await bench.write(addr, value)
    await bench.wait()
    assert not bench.errors, bench.errors[:3]
    assert (difference := first_difference(bench.log, mem.log)) is None, difference
    assert (difference := first_difference(bench.reads, mem.reads)) is None, "reads: " + difference
    return len(mem.log)


MEMORIES = [0.0, 0.3, 0.9]   # how often the memory is not ready

# The last one reaches past the end of the depth buffer, and the one before
# runs over the end of the memory and on at address 0.
SURFACES = [(0x1000, 40, 30), (0xFFFE00, 33, 21), (0x20000, 64, 48)]


TEX_A, TEX_B, TEX_C = 0x200000, 0x280000, 0xFFFFF0   # the last one runs over the end of the memory


def with_levels(rows):
    """A texture and its smaller copies as the library makes them, as a list
    of pictures."""
    words, pictures, size = raster.with_levels(rows), [], len(rows)
    while words:
        pictures.append([words[y * size:(y + 1) * size] for y in range(size)])
        words, size = words[size * size:], size // 2
    return pictures


def some_textures(rng):
    """Each with its smaller copies after it: random ones (so that a texel
    of the wrong copy shows), and for the smooth texture its real ones."""
    return {TEX_A: random_levels(rng, 16), TEX_B: with_levels(smooth_texture(128)), TEX_C: random_levels(rng, 8)}


TEXTURE_SIZES = {TEX_A: [16, 8, 4, 2, 1], TEX_B: [128, 64, 32], TEX_C: [8]}


@cocotb.test()
async def registers(dut):
    bench = Bench(dut)
    await bench.start()
    model = rm.RasterModel({}, DEPTH_WORDS, TEX_BITS)
    for addr in range(0, 0x28, 4):
        assert await bench.read(addr) == model.read(addr), f"register {addr:#x} after reset"

    rng = random.Random(5)
    values = ([0, 0xFFFFFFFF, 0x04000400, 0x04010401, 0x03FF03FF, 2, 1, 4, 8, 16, 32, 64, 128]
              + [rng.getrandbits(32) for _ in range(6)])
    for value in values:
        for addr in (rm.DST_BASE, rm.DST_SIZE, rm.MODE, rm.COLOR, rm.TEX_BASE):
            await bench.write(addr, value)
            model.write(addr, value)
        for addr in range(0, 0x28, 4):
            assert await bench.read(addr) == model.read(addr), f"register {addr:#x} after writing {value:#x}"

    # The parameter list: the place of the next word counts up, leaves out
    # what the mode leaves out, and a write to CTRL starts it afresh.
    lengths = {0: 25, rm.MODE_SHADE: 43, rm.MODE_TEXTURE: 37, rm.MODE_SHADE | rm.MODE_TEXTURE: 55,
               rm.MODE_PERSP: 25, rm.MODE_PERSP | rm.MODE_SHADE: 43, rm.MODE_PERSP | rm.MODE_TEXTURE: 43,
               rm.MODE_PERSP | rm.MODE_SHADE | rm.MODE_TEXTURE: 61,
               rm.MODE_MIP: 25, rm.MODE_MIP | rm.MODE_PERSP | rm.MODE_SHADE: 43, rm.MODE_MIP | rm.MODE_TEXTURE: 38,
               rm.MODE_MIP | rm.MODE_SHADE | rm.MODE_TEXTURE: 56, rm.MODE_MIP | rm.MODE_PERSP | rm.MODE_TEXTURE: 44,
               rm.MODE_MIP | rm.MODE_PERSP | rm.MODE_SHADE | rm.MODE_TEXTURE: 62}
    for mode, length in lengths.items():
        assert rm.list_length(mode) == length
        for device in (bench, model):
            res = device.write(rm.MODE, mode)
            if device is bench:
                await res
        for n in range(1, 8):
            await bench.write(rm.PARAM, 0)      # zeros: a triangle of no rows, if it came to that
            assert await bench.read(rm.PARAM) == n
        await bench.write(rm.CTRL, 0)
        assert await bench.read(rm.PARAM) == 0
        for n in range(1, length):
            await bench.write(rm.PARAM, 0)
            model.write(rm.PARAM, 0)
            assert await bench.read(rm.PARAM) == model.read(rm.PARAM) != 0
        await bench.write(rm.PARAM, 0)          # the last word
        model.write(rm.PARAM, 0)
        assert await bench.read(rm.PARAM) == 0 == model.read(rm.PARAM)
    await bench.wait()
    assert not bench.log and not bench.errors


@cocotb.test()
@cocotb.parametrize(stall=MEMORIES)
async def triangles(dut, stall):
    """Triangles over each other: with the depth test and without, in one
    colour and with a colour per corner, with dithering and without."""
    def draw(r, rng):
        r.clear_depth()
        for n in range(30):
            if rng.random() < 0.2:
                r.depth(test=rng.random() < 0.7, write=rng.random() < 0.7)
            if rng.random() < 0.2:
                r.dither(rng.random() < 0.5)
            tri = random_triangle(rng, r.width, r.height)
            if rng.random() < 0.5:
                r.triangle(*tri, color=rng.getrandbits(16))
            else:
                r.triangle(*tri, colors=random_colours(rng))
            if rng.random() < 0.15:
                r.triangle(*tri, color=rng.getrandbits(16))   # the same again: nowhere nearer
            if rng.random() < 0.05:
                r.clear_depth()

    bench = Bench(dut, stall=stall, seed=1)
    await bench.start()
    for seed, (base, width, height) in enumerate(SURFACES):
        writes = await compare(bench, draw, base, width, height, seed=seed)
        assert writes > 500
        assert len({data for _addr, data in bench.log}) > 100    # many colours were seen


@cocotb.test()
async def colours(dut):
    """Every level of a part, with and without dithering, on rows that walk
    to the right and rows that walk to the left."""
    def draw(r, rng):
        r.depth(test=False, write=False)
        for dither in (False, True):
            r.dither(dither)
            for part in range(3):
                ends = [[0, 0, 0], [0, 0, 0]]
                ends[1][part] = 255
                left, right = (rng.choice(ends), rng.choice(ends)) if part == 2 else ends
                # A square of two triangles, the part going from 0 to 255 across.
                r.triangle((0, 0, 0), (64, 0, 0), (0, 8, 0), colors=[left, right, left])
                r.triangle((64, 0, 0), (64, 8, 0), (0, 8, 0), colors=[right, right, left])
                # And one colour at the very top of each part: it cannot go higher.
                r.triangle((0, 8, 0), (64, 8, 0), (0, 12, 0), colors=[[255, 254, 251]] * 3)
                r.triangle((0, 8, 0), (64, 8, 0), (0, 12, 0), color=0xFFFF)   # dithered or not, it stays
                r.triangle((0, 8, 0), (64, 8, 0), (0, 12, 0), color=0x8410)   # and this one does not, quite

    bench = Bench(dut)
    await bench.start()
    await compare(bench, draw, 0x800, 64, 12)
    reds = {data >> 11 for _addr, data in bench.log}
    greens = {(data >> 5) & 0x3F for _addr, data in bench.log}
    assert reds == set(range(32)) and greens == set(range(64))


@cocotb.test()
@cocotb.parametrize(stall=[0.0, 0.5])
async def any_parameters(dut, stall):
    """Numbers no triangle gives: remainders and fractions at or above d,
    rows above and below the surface, a short edge on the wrong side of the
    long one, steps, depths, colours and texture coordinates of any size,
    and with perspective any S, T and Q: a Q of 0, one that changes sign
    across the triangle, quotients that do not fit; with MIP levels any
    number for the level, with textures that have their smaller copies and
    ones that do not. The hardware does what the model does."""
    def draw(r, rng):
        r.clear_depth()
        r.texture(TEX_A, 16)
        word = lambda: rng.getrandbits(16)  # noqa: E731
        near = lambda limit: rng.randint(-8, limit + 8) & 0xFFFF  # noqa: E731
        for n in range(100):
            if rng.random() < 0.1:
                r.depth(test=rng.random() < 0.5, write=rng.random() < 0.5)
            if rng.random() < 0.1:
                r.dither(rng.random() < 0.5)
            if rng.random() < 0.1:
                at = rng.choice(list(TEXTURE_SIZES))
                r.texture(at, rng.choice(TEXTURE_SIZES[at]), levels=rng.random() < 0.6)
            shade, texture, persp, mip = (rng.random() < 0.5 for _ in range(4))
            r._set_mode((raster.MODE_SHADE, raster.MODE_TEXTURE, raster.MODE_FILTER, raster.MODE_PERSP, raster.MODE_MIP),
                        (shade, texture, rng.random() < 0.5, persp, mip))
            r._set(raster.RAST_COLOR, word())

            def edge():
                d = rng.choice([0, 1, 7, 100, word()])
                return [near(r.width), rng.randint(-3, 3) & 0xFFFF,
                        rng.choice([0, d, word()]), rng.choice([0, d, word(), max(d - 1, 0)]), d]

            def value():
                words = [word() for _ in range(6)]
                if rng.random() < 0.5:
                    words[5] = rng.choice([0, 0xFFFF])     # a step per pixel that is not wild
                return words

            y = rng.choice([near(r.height), near(r.height), 0xFFFF, 0x8000, 1023, 1024])
            rows = [rng.choice([0, 1, rng.randint(0, r.height + 4)]) for _ in range(2)]
            words = [word(), y] + rows + edge() + edge() + edge() + value()
            for _ in range((3 if shade else 0) + (2 if texture else 0)):
                words += value()
            if texture and persp:
                q = value()
                if rng.random() < 0.3:
                    q = [0] * 6                      # Q is 0 everywhere
                elif rng.random() < 0.5:
                    q[1], q[5] = rng.getrandbits(15), rng.choice([0, 0xFFFF])    # mostly not near 0
                words += q
            if texture and mip:                      # any number, or one that gives levels of all kinds
                words.append(rng.choice([word(), rng.randint(-700, 200) & 0xFFFF, rng.randint(-150, 60) & 0xFFFF]))
            assert len(words) == rm.list_length(r._mode)
            r.send(words)

    bench = Bench(dut, stall=stall, seed=2)
    await bench.start()
    for seed, (base, width, height) in enumerate(SURFACES):
        await compare(bench, draw, base, width, height, seed=seed + 10, textures=some_textures(random.Random(seed)))


@cocotb.test()
async def shading_turned_off_within_a_list(dut):
    """The list ends with the word that makes it long enough for the mode of
    the moment. With 30 words of a shaded triangle there and shading then
    turned off, the next word ends it, and the triangle is drawn in one
    colour from what is there."""
    def draw(r, rng):
        r.depth(test=False, write=False)
        words = raster.triangle_words((0, 0, 5), (16 * 12, 0, 5), (0, 16 * 12, 5), colors=[(255, 0, 0)] * 3)
        r._set_mode((raster.MODE_SHADE,), (True,))
        for word in words[:30]:
            r.link.write(raster.RAST_PARAM, word)
        r._set_mode((raster.MODE_SHADE,), (False,))
        r._set(raster.RAST_COLOR, 0x1234)
        r.link.write(raster.RAST_PARAM, words[30])
        r.triangle((8, 8, 0), (16, 8, 0), (16, 16, 0), color=0x4321)   # and the next list starts at its start

    bench = Bench(dut)
    await bench.start()
    assert await compare(bench, draw, 0x900, 16, 16) == 66 + 36
    assert [data for _addr, data in bench.log] == [0x1234] * 66 + [0x4321] * 36


@cocotb.test()
@cocotb.parametrize(stall=[0.0, 0.4])
async def textured_triangles(dut, stall):
    """Triangles with a texture, over each other: filtered or not, in white,
    in a colour or shaded, with perspective (near corners and far ones) or
    without, with textures of all sizes loaded in between, with their
    smaller copies or without, drawn small and large."""
    def draw(r, rng):
        r.clear_depth()
        for n in range(40):
            if n == 0 or rng.random() < 0.2:
                at = rng.choice(list(TEXTURE_SIZES))
                size = rng.choice(TEXTURE_SIZES[at])
                r.texture(at, size, filter=rng.random() < 0.5, levels=rng.random() < 0.7)
            if rng.random() < 0.15:
                r.mip(rng.random() < 0.8, bias=rng.choice([0, 0, -1, 0.5, 2]))
            if rng.random() < 0.2:
                r.filter(rng.random() < 0.5)
            if rng.random() < 0.2:
                r.depth(test=rng.random() < 0.7, write=rng.random() < 0.7)
            if rng.random() < 0.2:
                r.dither(rng.random() < 0.5)
            tri = random_triangle(rng, r.width, r.height)
            spread = rng.choice([4, 40, 300])
            uvs = [(rng.uniform(-spread, spread), rng.uniform(-spread, spread)) for _ in range(3)]
            more = {}
            if rng.random() < 0.6:
                far = rng.choice([1, 1.2, 5, 60, 4000])
                more["ws"] = [rng.uniform(1, far) for _ in range(3)]
            kind = rng.random()
            if kind < 0.4:
                r.triangle(*tri, uvs=uvs, **more)
            elif kind < 0.6:
                r.triangle(*tri, uvs=uvs, color=rng.getrandbits(16), **more)
            elif kind < 0.85:
                r.triangle(*tri, uvs=uvs, colors=random_colours(rng), **more)
            else:
                r.triangle(*tri, colors=random_colours(rng))     # one without texture in between

    bench = Bench(dut, stall=stall, seed=4)
    await bench.start()
    for seed, (base, width, height) in enumerate(SURFACES):
        writes = await compare(bench, draw, base, width, height, seed=seed + 20, textures=some_textures(random.Random(seed)))
        assert writes > 500 and len(bench.reads) > 1000
        assert len({data for _addr, data in bench.log}) > 300


@cocotb.test()
async def texture_sizes(dut):
    """Every size of texture, drawn pixel for texel and enlarged, filtered
    and not; a size above the largest; and a texture that the rasteriser has
    drawn itself."""
    def draw(r, rng):
        r.depth(test=False, write=False)
        for n in range(TEX_BITS + 1):
            size = 1 << n
            for filtered in (False, True):
                r.texture(TEX_B, size, filter=filtered)
                quad(r, 0, 0, min(size, 64), min(size, 64), 0, 0, min(size, 64), min(size, 64))
                quad(r, 0, 0, 64, 64, -size / 2, -size / 4, size, size * 1.25, w=3 if n % 2 else None)
        r.texture(TEX_B, 256)                  # as much as the store holds: 128 x 128 words
        quad(r, 0, 0, 64, 64, 0, 0, 128, 128)
        # Draw a picture into the memory at 0x1000, 8 x 8, and use it as a texture.
        r.target(0x1000, 8, 8)
        r.triangle((0, 0, 0), (8, 0, 0), (0, 8, 0), colors=[(255, 0, 0), (0, 255, 0), (0, 0, 255)])
        r.triangle((8, 0, 0), (8, 8, 0), (0, 8, 0), color=0xFFFF)
        r.target(0x4000, 64, 64)
        r.texture(0x1000, 8, filter=True)
        quad(r, 0, 0, 64, 64, 0, 0, 16, 16)

    bench = Bench(dut, stall=0.1, seed=5)
    await bench.start()
    await compare(bench, draw, 0x4000, 64, 64, textures={TEX_B: [random_texture(random.Random(8), 128)]})
    assert len(bench.reads) == 2 * sum(4 ** n for n in range(TEX_BITS + 1)) + 4 ** TEX_BITS + 64


@cocotb.test()
async def texture_levels(dut):
    """Every size of texture with its smaller copies: each copy drawn pixel
    for texel, filtered and not, then a triangle that runs from near to far
    through all of them, and one without perspective that is drawn small.
    The copies are random pictures: any texel from a wrong place shows."""
    def draw(r, rng):
        r.depth(test=False, write=False)
        for n in range(TEX_BITS + 2):                 # the last one is above the largest
            size = 1 << n
            for filtered in (False, True):
                r.texture(TEX_B, size, filter=filtered, levels=True)
                n_store = min(n, TEX_BITS)
                assert r.link.read(raster.RAST_TEX_LOAD) == n_store | 16
                for level in range(n_store + 1):
                    side = min(size >> level, 64)
                    quad(r, 0, 0, side, side, 0, 0, side << level, side << level, w=2 if level % 2 else None)
                r.triangle((0, 0, 0), (64, 0, 0), (0, 64, 0), uvs=[(0, 0), (40, 0), (0, 40)], ws=[1, 5, 60])
                r.triangle((64, 0, 0), (64, 64, 0), (0, 64, 0), uvs=[(0, 0), (700, 100), (90, 800)])

    bench = Bench(dut, stall=0.1, seed=6)
    await bench.start()
    await compare(bench, draw, 0x4000, 64, 64, textures={TEX_B: random_levels(random.Random(9), 128)})
    assert len(bench.reads) == 2 * (sum(rm.pyramid_words(n) for n in range(TEX_BITS + 1)) + rm.pyramid_words(TEX_BITS))


@cocotb.test()
async def loading_takes_its_time(dut):
    """Loading a texture is a command like drawing: the next register write
    waits for it, and reads show `busy`."""
    bench = Bench(dut, stall=0.5, seed=51)
    await bench.start()
    assert await bench.write(rm.TEX_BASE, 0x123456) == 0
    assert await bench.write(rm.TEX_LOAD, 4) == 0
    assert await bench.read(rm.CTRL) == 1                  # busy from the very next clock
    assert await bench.read(rm.TEX_LOAD) == 4
    waited = await bench.write(rm.TEX_BASE, 0x654321)
    assert waited > 256                                    # 256 words to read
    assert await bench.read(rm.CTRL) == 0
    assert bench.reads == [0x123456 + n for n in range(256)] and not bench.log and not bench.errors
    assert not bench.answers
    # With its smaller copies: 64 + 16 + 4 + 1 words more.
    del bench.reads[:]
    assert await bench.write(rm.TEX_LOAD, 4 | rm.TEX_LEVELS) == 0
    assert await bench.read(rm.CTRL) == 1
    assert await bench.read(rm.TEX_LOAD) == 4 | rm.TEX_LEVELS
    assert await bench.write(rm.TEX_BASE, 0) > 341
    assert await bench.read(rm.CTRL) == 0
    assert bench.reads == [0x654321 + n for n in range(341)] and not bench.log and not bench.errors


@cocotb.test()
async def large_surface(dut):
    """The largest surface, 1024 wide, and a triangle that is mostly outside
    it on every side."""
    def draw(r, rng):
        r.depth(test=False, write=False)   # nearly all of it is beyond the depth buffer
        r.triangle((-300.3, 1.2, 0), (1500.6, 2.9, 0), (700, 5.1, 0), color=0x1234)
        r.depth(test=True, write=True)
        r.clear_depth()
        r.triangle((-300.3, 1.2, 9), (1500.6, 2.9, 9), (700, 5.1, 9), color=0x4321)   # only where there is a depth
        # Without the test but with depth writing, the pixels beyond the
        # buffer's end are drawn, and their depths go nowhere: in particular
        # not into the buffer's first words, which belong to row 0. A
        # triangle on row 0 afterwards finds "far" there.
        r.depth(test=False, write=True)
        r.triangle((-300.3, 1.2, 9), (1500.6, 2.9, 9), (700, 5.1, 9), color=0x5555)
        r.depth(test=True, write=True)
        r.triangle((0, 0, 100), (1024, 0, 100), (512, 1.2, 100), color=0x6666)

    bench = Bench(dut, stall=0.1, seed=3)
    await bench.start()
    await compare(bench, draw, 0x300000, 1024, 5)
    # Sizes above 1024 are taken as 1024.
    await compare(bench, draw, 0x300000, 1500, 5)


@cocotb.test()
async def nothing_to_draw(dut):
    """Triangles without area or wholly outside touch no memory, and take
    only a few clocks for each row they have."""
    def draw(r, rng):
        r.clear_depth()
        r.triangle((1, 1, 0), (5, 5, 0), (9, 9, 0), 1)             # no area
        r.triangle((3, 3, 0), (3, 3, 0), (8, 1, 0), 1)
        r.triangle((2.6, 2.6, 0), (3.4, 2.7, 0), (3.1, 3.4, 0), 1)   # between pixel centres
        r.triangle((-9, 2, 0), (-1, 4, 0), (-5, 9, 0), 1)          # to the left
        r.triangle((25, 2, 0), (35, 4, 0), (30, 9, 0), 1)          # to the right
        r.triangle((2, -9, 0), (9, -5, 0), (4, -1, 0), 1)          # above
        r.triangle((2, 16, 0), (9, 20, 0), (4, 25, 0), 1)          # below

    bench = Bench(dut)
    await bench.start()
    await compare(bench, draw, 0x500, 20, 15)
    assert not bench.log
    assert bench.busy_clocks < 1024 + 20 + 4 * 6 * 20


@cocotb.test()
async def the_farthest_depths(dut):
    """A cleared depth buffer holds 65535 everywhere. Depth 65534 is nearer
    than that and is drawn; 65535 is not."""
    def draw(r, rng):
        r.clear_depth()
        r.triangle((0, 0, 65535), (12, 0, 65535), (0, 12, 65535), color=1)
        r.triangle((0, 0, 65534), (12, 0, 65534), (0, 12, 65534), color=2)
        r.triangle((0, 0, 65534), (12, 0, 65534), (0, 12, 65534), color=3)   # the same again: not nearer

    bench = Bench(dut)
    await bench.start()
    assert await compare(bench, draw, 0x700, 16, 16) == 66    # rows of 11, 10, ... 1 pixels, once
    assert {data for _addr, data in bench.log} == {2}


@cocotb.test()
async def commands_wait_for_each_other(dut):
    """A register write during drawing or clearing waits until that is done;
    reads go through and show `busy`."""
    bench = Bench(dut, stall=0.5, seed=50)
    await bench.start()
    assert await bench.write(rm.DST_BASE, 0x100) == 0
    assert await bench.write(rm.DST_SIZE, (10 << 16) | 16) == 0
    assert await bench.write(rm.MODE, 3) == 0

    assert await bench.write(rm.CTRL, rm.CTRL_CLEAR_DEPTH) == 0
    assert await bench.read(rm.CTRL) == 1                  # busy from the very next clock
    waited = await bench.write(rm.MODE, 3)
    assert 1015 < waited < 1030                            # 1024 clocks to clear
    assert await bench.read(rm.CTRL) == 0

    # Two rectangles one behind the other: 8 x 4 pixels, then the same place
    # in another colour and further away, which must find the first one's
    # depths there and draw nothing. (As parameters a rectangle is a triangle
    # with upright edges: the long edge at x = 2, the first short one at 10
    # for 4 rows, and no rows for the second.)
    def square(z):
        return [0, 1, 4, 0] + [2, 0, 0, 0, 1] + [10, 0, 0, 0, 1] + [0] * 5 + [0, z, 0, 0, 0, 0]

    assert await bench.write(rm.COLOR, 0xAAAA) == 0
    for word in square(100):
        assert await bench.write(rm.PARAM, word) == 0
    assert await bench.read(rm.CTRL) == 1
    assert await bench.write(rm.COLOR, 0x5555) > 30        # waited for the drawing: the colour was in use
    for word in square(200):
        assert await bench.write(rm.PARAM, word) == 0
    await bench.wait()
    assert not bench.errors, bench.errors[:3]
    assert bench.log == [(0x100 + y * 16 + x, 0xAAAA) for y in range(1, 5) for x in range(2, 10)]

    # A mode written behind a triangle does not change that triangle.
    await bench.write(rm.COLOR, 0x7777)
    for word in square(300):                               # further away still: nothing
        await bench.write(rm.PARAM, word)
    await bench.write(rm.MODE, 0)                          # depth test off, but only from here on
    await bench.wait()
    assert len(bench.log) == 32


@cocotb.test()
async def speed(dut):
    """With a memory that keeps up: a pixel a clock along a row, drawn or
    not, and a few clocks per row."""
    def draw(r, rng):
        r.clear_depth()
        r.triangle((0, 0, 500), (64, 0, 500), (0, 46, 500), color=1)
        r.triangle((64, 0, 500), (64, 46, 500), (0, 46, 500), color=2)

    bench = Bench(dut)
    await bench.start()
    pixels = 64 * 46
    assert await compare(bench, draw, 0, 64, 48) == pixels
    clocks = bench.busy_clocks - 1024
    dut._log.info(f"two triangles, {pixels} pixels: {clocks} clocks, {clocks / pixels:.3f} per pixel")
    assert clocks < pixels + 4 * 46 * 6

    # The same with a colour per corner and dithering: not a clock more.
    def shaded(r, rng):
        r.clear_depth()
        r.dither()
        r.triangle((0, 0, 500), (64, 0, 500), (0, 46, 500), colors=[(255, 0, 0), (0, 255, 0), (0, 0, 255)])
        r.triangle((64, 0, 500), (64, 46, 500), (0, 46, 500), colors=[(0, 255, 0), (255, 255, 0), (0, 0, 255)])

    assert await compare(bench, shaded, 0, 64, 48) == pixels
    assert bench.busy_clocks - 1024 == clocks

    # And with a filtered texture on top: the same, but for loading the texture.
    def textured(r, rng):
        r.clear_depth()
        r.sync()
        r.texture(TEX_A, 16, filter=True)
        r.sync()
        r.triangle((0, 0, 500), (64, 0, 500), (0, 46, 500), uvs=[(0, 0), (40, 0), (0, 30)],
                   colors=[(255, 0, 0), (0, 255, 0), (0, 0, 255)])
        r.triangle((64, 0, 500), (64, 46, 500), (0, 46, 500), uvs=[(40, 0), (40, 30), (0, 30)],
                   colors=[(0, 255, 0), (255, 255, 0), (0, 0, 255)])

    assert await compare(bench, textured, 0, 64, 48, textures=some_textures(random.Random(1))) == pixels
    loading = bench.busy_clocks - 1024 - clocks
    dut._log.info(f"the same textured and filtered: {loading} clocks more, for loading 256 texels")
    assert 256 < loading < 256 * 4 + 60

    # And in perspective: the same again. The division is in every pixel's way anyhow.
    def deep(r, rng):
        r.clear_depth()
        r.sync()
        r.texture(TEX_A, 16, filter=True)
        r.sync()
        r.triangle((0, 0, 500), (64, 0, 500), (0, 46, 500), uvs=[(0, 0), (40, 0), (0, 30)], ws=[9, 9, 2],
                   colors=[(255, 0, 0), (0, 255, 0), (0, 0, 255)])
        r.triangle((64, 0, 500), (64, 46, 500), (0, 46, 500), uvs=[(40, 0), (40, 30), (0, 30)], ws=[9, 2, 2],
                   colors=[(0, 255, 0), (255, 255, 0), (0, 0, 255)])

    assert await compare(bench, deep, 0, 64, 48, textures=some_textures(random.Random(1))) == pixels
    assert bench.busy_clocks - 1024 - clocks == loading

    # And drawn from the texture's smaller copies: the same once more, but for loading those too.
    def small(r, rng):
        r.clear_depth()
        r.sync()
        r.texture(TEX_A, 16, filter=True, levels=True)
        r.sync()
        r.triangle((0, 0, 500), (64, 0, 500), (0, 46, 500), uvs=[(0, 0), (400, 0), (0, 300)], ws=[9, 9, 2],
                   colors=[(255, 0, 0), (0, 255, 0), (0, 0, 255)])
        r.triangle((64, 0, 500), (64, 46, 500), (0, 46, 500), uvs=[(400, 0), (400, 300), (0, 300)], ws=[9, 2, 2],
                   colors=[(0, 255, 0), (255, 255, 0), (0, 0, 255)])

    assert await compare(bench, small, 0, 64, 48, textures=some_textures(random.Random(1))) == pixels
    more = bench.busy_clocks - 1024 - clocks - loading
    dut._log.info(f"the same with MIP levels: {more} clocks more, for loading 85 texels more")
    assert 85 <= more < 85 * 4 + 20


def run(tex_bits, only=None):
    build_dir = ROOT / "build" / "cocotb" / f"rasteriser_tex{tex_bits}"
    rtl = ROOT / "rtl"
    runner = get_runner("verilator")
    runner.build(
        sources=[
            rtl / "rast" / "rasteriser.sv",
            rtl / "rast" / "rast_regs.sv",
            rtl / "rast" / "rast_engine.sv",
            rtl / "rast" / "rast_edge.sv",
            rtl / "rast" / "rast_attr.sv",
            rtl / "rast" / "rast_persp.sv",
            rtl / "rast" / "rast_recip.sv",
            rtl / "rast" / "rast_tex.sv",
            rtl / "rast" / "rast_texram.sv",
            rtl / "rast" / "rast_texload.sv",
            rtl / "rast" / "rast_depth.sv",
            rtl / "common" / "ram_dual_clock.sv",
            rtl / "common" / "fifo_sync.sv",
            rtl / "common" / "pipe_reg.sv",
        ],
        hdl_toplevel="rasteriser",
        parameters={"DEPTH_WORDS": DEPTH_WORDS, "TEX_BITS": tex_bits},
        build_args=["-Wall"],
        timescale=("1ns", "1ps"),
        build_dir=build_dir,
        always=True,
    )
    runner.test(
        hdl_toplevel="rasteriser",
        test_module="test_rasteriser",
        build_dir=build_dir,
        test_dir=build_dir,
        extra_env={"RAST_TEX_BITS": str(tex_bits)},
        test_filter=only,
    )


def test_rasteriser():
    run(7)


def test_rasteriser_small_texture_store():
    run(5, only="textured_triangles|texture_sizes|texture_levels|any_parameters")
