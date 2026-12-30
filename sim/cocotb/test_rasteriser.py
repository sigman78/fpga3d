"""cocotb test for the rasteriser, rtl/rast/rasteriser.sv.

The test plays the host bridge on the register bus and the memory behind the
request port. Every test draws with the PC-side library (sw/host/raster.py)
on top of the reference model (sim/models/raster_model.py), which gives the
list of register writes and the list of memory writes the model makes for
them. The same register writes then go to the hardware, and the hardware
must make the same memory writes, in the same order.

The hardware's memory reads are those of its texture cache, which fetches
blocks of 64 words. Which blocks, and in which order, follows from the
pixels' order and the cache's size: CachedRasterModel is the model with that
added, and the hardware must make exactly those reads, in that order.

The depth buffer cannot be looked into from here, but every wrong value in it
shows in what is drawn over it later, so the tests draw many triangles over
each other. It is built small here (3000 words, not a whole number of block
RAMs), so that surfaces of a few thousand pixels reach past its end. The
texture cache keeps 64 blocks here, a quarter of the largest texture's, so
blocks push each other out; the texture tests run a second time with a cache
of 8 blocks, the smallest there is, where a pixel at the corner of four
blocks takes half of it.

Most tests draw with one texture. Two on a pixel (docs/two-textures.md) have
`two_textures`, `combined` and `lists_with_two_textures`, and are among what
`any_parameters` and `speed` go through. Vertices have an alpha
(docs/vertex-alpha.md) in `vertex_alpha`, and wherever `random_colours` are.
"""

import collections
import os
import random
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, Timer
from cocotb_tools.runner import get_runner

from test_raster_model import (CountingMemory, ModelLink, put_levels, quad, random_levels,
                               random_texture, random_triangle,
                               smooth_texture)  # also puts the model and the library on the path
from test_raster_model import random_colours as three_colours
import raster
import raster_model as rm
from vertex_buffer import BufferRaster

ROOT = Path(__file__).resolve().parents[2]
DEPTH_WORDS = 3000
TEX_BITS = int(os.environ.get("RAST_TEX_BITS", "7"))       # the largest texture of the build under test,
CACHE_SETS = int(os.environ.get("RAST_CACHE_SETS", "6"))   #   and its cache: 2**CACHE_SETS blocks
BLOCK = rm.TEX_BLOCK
# Every test's triangles are sent as edge parameters and gradients; or
# (RAST_FORMAT=unindexed) as their three vertices, for
# rtl/rast/rast_edge_setup.sv and rtl/rast/rast_attr_setup.sv to work those
# out; or (RAST_FORMAT=indexed) as three vertices written into the vertex
# buffer and drawn by their indices, for rtl/rast/rast_prim_assembly.sv to
# make that list of. (A test that sends a list's words itself sends the list
# of three vertices then.)
FORMAT = os.environ.get("RAST_FORMAT", "pc_setup")
FPGA_SETUP, INDEXED = FORMAT != "pc_setup", FORMAT == "indexed"
SET_UP = {"pc_setup": 0, "unindexed": 160 + 70, "indexed": 120 + 160 + 70}[FORMAT]     # clocks a triangle's setup may take


def random_colours(rng):
    """Any colours for three vertices; half of the time with an alpha each,
    in the formats that have one. (By numbers of their own: what else a test
    draws is as it was before there was vertex alpha.)"""
    colours = three_colours(rng)
    own = random.Random(repr(colours))
    if not FPGA_SETUP or own.random() < 0.5:
        return colours
    return [[*colour, own.choice([0, 255, own.randrange(256)])] for colour in colours]


def setup(width, height, base):
    mem = CountingMemory()
    model = rm.CachedRasterModel(mem, DEPTH_WORDS, TEX_BITS, sets=CACHE_SETS)
    link = ModelLink(model)
    r = BufferRaster(link, base, width, height)
    r.send_as(FORMAT)
    return mem, model, link, r


class Bench:
    memory = None      # the task that plays the memory: one at a time, the newest bench's

    def __init__(self, dut, stall=0.0, seed=0):
        """`stall`: how often the memory is not ready for a request."""
        self.dut = dut
        self.stall = stall
        self.rng = random.Random(seed)
        self.log = []          # memory writes in the order taken: (address, data)
        self.reads = []        # addresses of the texture cache's memory reads in the order taken
        self.dst_reads = []    # those of the reads for blending
        self.asked = []        # who asked for each request on its way to the memory: "fetch", "blend" or "write"
        self.mem = {}          # what the memory holds (words never written read as 0)
        self.answers = []      # reads on their way: (clock from which the answer may come, data, who asked)
        self.clock = 0
        self.busy_clocks = 0
        self.ahead = 0         # clocks in which `busy` was high and the flip-flop that is counted from was not yet
        self.errors = []
        self.overlap = 0       # clocks in which a triangle was set up while another was drawn,
        self.queued = 0        #   and in which one was ready and waited for that

    async def start(self):
        dut = self.dut
        cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
        dut.rst.value = 1
        dut.bus_valid.value = 0
        dut.bus_write.value = 0
        dut.bus_addr.value = 0
        dut.bus_kind.value = 0
        dut.bus_wdata.value = 0
        dut.req_ready.value = 0
        dut.rsp_valid.value = 0
        dut.rsp_rdata.value = 0
        # A test that makes a second bench must not leave the first one's
        # memory running beside it: the two would not agree on which
        # requests were taken.
        if Bench.memory is not None and not Bench.memory.done():
            Bench.memory.cancel()
        Bench.memory = cocotb.start_soon(self._memory())
        await self.reset()

    async def reset(self):
        """After a reset the texture cache empties itself, which shows as
        `busy`: wait for that."""
        dut = self.dut
        dut.rst.value = 1
        await ClockCycles(dut.clk, 3)
        await FallingEdge(dut.clk)
        dut.rst.value = 0
        await ClockCycles(dut.clk, 2)
        await FallingEdge(dut.clk)
        clocks = 0
        while int(dut.busy.value):
            await FallingEdge(dut.clk)
            clocks += 1
            assert clocks < 100_000, "busy does not end after a reset"
        self.log = []
        self.reads = []
        self.dst_reads = []
        self.asked = []
        self.busy_clocks = self.ahead = 0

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
            busy = int(dut.busy.value)
            self.busy_clocks += busy
            self.ahead += busy and not int(dut.u_regs.busy_q.value)
            if busy and int(dut.u_engine.working.value):
                self.overlap += int(dut.u_regs.setting_up.value)
                self.queued += int(dut.u_regs.waiting.value)

            valid = int(dut.req_valid.value)
            write = int(dut.req_write.value) if valid else 0
            request = (int(dut.req_addr.value), int(dut.req_wdata.value) if write else None) if valid else None
            if waiting is not None and request != waiting:
                self.errors.append(f"clock {self.clock}: request {waiting} changed to {request} before it was taken")
            if valid and not int(dut.busy.value):
                self.errors.append(f"clock {self.clock}: a request while not busy")
            # The engine keeps its side with the cache: no lookup while it is
            # busy, but for the one that is on its way when the miss is said.
            cache = dut.u_cache
            if int(cache.lk_valid.value) and int(cache.busy.value) and not int(cache.lk_miss.value):
                self.errors.append(f"clock {self.clock}: a lookup while the cache is busy")
            # Two read from the memory, the cache and the blending, and the
            # answers carry no name: never both with reads on the way. Who a
            # request is from is noted where it goes into the pipeline
            # register, in the order in which they come out here.
            if int(dut.u_pipe.in_valid.value) and int(dut.u_pipe.in_ready.value):
                self.asked.append("fetch" if int(dut.to_fetch.value) else "write" if int(dut.out_write.value) else "blend")

            ready = self.rng.random() >= self.stall
            dut.req_ready.value = int(ready)
            waiting = None
            if valid and ready and write:
                if self.asked.pop(0) != "write":
                    self.errors.append(f"clock {self.clock}: a write where a read went in")
                self.log.append(request)
                self.mem[request[0]] = request[1]
            elif valid and ready:
                who = self.asked.pop(0)
                if who == "write":
                    self.errors.append(f"clock {self.clock}: a read where a write went in")
                (self.dst_reads if who == "blend" else self.reads).append(request[0])
                after = max(self.clock + self.rng.randint(2, 6), self.answers[-1][0] + 1 if self.answers else 0)
                self.answers.append((after, self.mem.get(request[0], 0), who))
            elif valid:
                waiting = request

            if self.answers and self.answers[0][0] <= self.clock:
                _after, word, who = self.answers.pop(0)
                dut.rsp_valid.value = 1
                dut.rsp_rdata.value = word
                # The answer goes to whoever `blend_reading` says, so that
                # has to be who asked; and the pixel it is for is waiting.
                if int(dut.blend_reading.value) != (who == "blend"):
                    self.errors.append(f"clock {self.clock}: an answer to the {who}'s read goes to the other")
                if who == "blend" and not int(dut.u_blend.u_waiting.out_valid.value):
                    self.errors.append(f"clock {self.clock}: an answer for the blending, and its pixel is not waiting yet")
            else:
                dut.rsp_valid.value = 0
                dut.rsp_rdata.value = self.rng.getrandbits(16)

    async def access(self, write, addr, data=0):
        """One bus access; returns the value read and the clocks it had to wait."""
        dut = self.dut
        dut.bus_valid.value = 1
        dut.bus_write.value = int(write)
        dut.bus_addr.value = addr
        dut.bus_kind.value = 1 if addr in (rm.PARAM, rm.PRIM, rm.INDEX) else 2 if addr in (rm.VTX_ADDR, rm.VTX_DATA) else 0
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


async def compare(bench, draw, base=0, width=40, height=30, seed=0, textures=None, words=None, gaps=0.0):
    """Run the same drawing on the model and, after a reset, on the hardware.
    The depth buffer survives a reset, in the hardware: `draw` starts by
    clearing it. The texture cache does not: it starts empty.
    `textures`: what is in the memory beforehand, {address: pictures that
    follow each other there, each a list of rows of words}; `words`: more of
    it, {address: word}. `gaps`: how often a write comes some clocks after the one before.
    Returns the number of memory writes."""
    mem, model, link, r = setup(width, height, base)
    for at, pictures in (textures or {}).items():
        put_levels(mem, pictures, at)
    for at, word in (words or {}).items():
        dict.__setitem__(mem, at & 0xFFFFFF, word)
    before = dict(mem)
    draw(r, random.Random(seed))
    assert not getattr(link, "uploaded", False), "the test's memory is not the hardware's: put textures there beforehand"
    await bench.reset()
    await bench.write(rm.CTRL, rm.CTRL_ZERO)     # the counters: the cache has emptied itself since the reset
    bench.mem = before
    bench.overlap = bench.queued = 0
    for addr, value in link.sent:
        if gaps and bench.rng.random() < gaps:
            await ClockCycles(bench.dut.clk, bench.rng.choice([1, 2, 3, 10, 40, 200]))
            await FallingEdge(bench.dut.clk)
        await bench.write(addr, value)
    await bench.wait()
    assert not bench.errors, bench.errors[:3]
    assert (difference := first_difference(bench.log, mem.log)) is None, difference
    assert (difference := first_difference(bench.reads, model.reads())) is None, "reads: " + difference
    assert (difference := first_difference(bench.dst_reads, model.dst_reads)) is None, "reads for blending: " + difference
    bench.blended = len(model.dst_reads)
    bench.model = model
    assert await bench.read(rm.TEX_FETCHES) == model.since_flush
    # The counters. Four are the model's. The busy clocks are those that
    # the bench saw `busy` in, less the one clock by which `busy` is ahead
    # each time something starts with nothing else under way: at most once
    # for each drawing, rejected or culled triangle, clear or flush, and for each write to RAST_INDEX
    # that does not complete a triangle. The cache's
    # are among them, and are at least what its fetching (64 reads a block)
    # and its flush (a clock a place) take.
    counted = {addr: await bench.read(addr) for addr in model.counters}
    assert counted == model.counters, f"counters: hardware {counted}, model {model.counters}"
    clocks, waited = await bench.read(rm.CLOCKS), await bench.read(rm.CACHE_CLOCKS)
    orders = [value for addr, value in link.sent if addr == rm.CTRL]
    flushes = sum(1 for value in orders if value & rm.CTRL_FLUSH_TEX)
    starts = model.counters[rm.TRIANGLES] + model.rejected + model.culled + sum(1 for value in orders if value & 3)
    starts += sum(1 for addr, _value in link.sent if addr == rm.INDEX) - model.indexed_count
    assert clocks == bench.busy_clocks - bench.ahead, f"{clocks} clocks counted, {bench.busy_clocks} busy, {bench.ahead} ahead"
    assert bench.ahead <= starts, f"{bench.ahead} times ahead, {starts} starts"
    assert 64 * model.counters[rm.FETCHED] + flushes * 2**CACHE_SETS <= waited <= clocks - model.counters[rm.TRIANGLES]
    await bench.write(rm.CTRL, rm.CTRL_ZERO)
    await FallingEdge(bench.dut.clk)
    assert [await bench.read(addr) for addr in range(rm.TRIANGLES, rm.CACHE_CLOCKS + 4, 4)] == [0] * 6
    bench.fetched = model.fetched
    return len(mem.log)


MEMORIES = [0.0, 0.3, 0.9]   # how often the memory is not ready

# The last one reaches past the end of the depth buffer, and the one before
# runs over the end of the memory and on at address 0.
SURFACES = [(0x1000, 40, 30), (0xFFFE00, 33, 21), (0x20000, 64, 48)]


# The first two take the same places in the cache. The last one ends with the
# memory, and its mip levels are at address 0 and on.
TEX_A, TEX_B, TEX_C = 0x200000, 0x280000, 0xFFFFC0


def with_levels(rows):
    """A texture and its mip levels as the library makes them, as a list of
    pictures."""
    words, pictures, size = raster.texture_words(rows), [], len(rows)
    while words:
        pictures.append([[words[rm.morton(u, v)] for u in range(size)] for v in range(size)])
        words, size = words[size * size:], size // 2
    return pictures


def textures_for(r):
    """The textures that triangles on this surface can be drawn with: not
    one that the surface shares memory with. (Drawing into a texture while
    drawing with it gives what the cache happens to have fetched before.)"""
    over_the_end = r.base + r.width * r.height > 1 << 24
    return [at for at in TEXTURE_SIZES if not (at == TEX_C and over_the_end)]


def some_textures(rng):
    """Each with its mip levels after it: random ones (so that a texel of
    the wrong level shows), and for the smooth texture its real ones."""
    return {TEX_A: random_levels(rng, 16), TEX_B: with_levels(smooth_texture(128)), TEX_C: random_levels(rng, 8)}


# (A few that are not square among them; `not_square` has every shape.)
TEXTURE_SIZES = {TEX_A: [16, 8, 4, 2, 1, (16, 4), (2, 8)], TEX_B: [128, 64, 32, (128, 32), (16, 64)], TEX_C: [8, (8, 2)]}


@cocotb.test()
async def registers(dut):
    bench = Bench(dut)
    await bench.start()
    model = rm.RasterModel({}, DEPTH_WORDS, TEX_BITS)
    for addr in [*range(0, 0x34, 4), rm.FOG_COLOR, rm.DEPTH, rm.BLEND, rm.ALPHA_TEST, rm.SCISSOR_MIN, rm.SCISSOR_MAX, rm.TEX2_BASE,
                 rm.TEX2_SIZE, rm.TEX_LOD, rm.COMBINE]:
        assert await bench.read(addr) == model.read(addr), f"register {addr:#x} after reset"
    assert await bench.read(rm.SCISSOR_MIN) == 0 and await bench.read(rm.SCISSOR_MAX) == 0x04000400   # everything

    # What the design is and has: version 2, the fifteen capabilities, and the
    # sizes that this build was given. Read only: a write changes nothing,
    # here or anywhere else.
    constants = {rm.CAPS: 0x02007FFF, rm.LIMITS: TEX_BITS | CACHE_SETS << 4 | 8 << 8 | 6 << 12, rm.DEPTH_WORDS_REG: DEPTH_WORDS}
    others = [*range(0, 0x34, 4), rm.FOG_COLOR, rm.DEPTH, rm.BLEND, rm.ALPHA_TEST, rm.SCISSOR_MIN, rm.SCISSOR_MAX, rm.PRIM,
              rm.VTX_ADDR, rm.TEX2_BASE, rm.TEX2_SIZE, rm.TEX_LOD, rm.COMBINE]
    before = [await bench.read(addr) for addr in others]
    for value in (0, 0xFFFFFFFF, 0x12345678):
        for addr, constant in constants.items():
            assert await bench.read(addr) == constant, f"register {addr:#x}"
            await bench.write(addr, value)
            assert await bench.read(addr) == constant, f"register {addr:#x} after writing {value:#x}"
    assert [await bench.read(addr) for addr in others] == before
    assert await bench.read(rm.DEPTH_WORDS_REG + 4) == 0
    cached = rm.CachedRasterModel({}, DEPTH_WORDS, TEX_BITS, CACHE_SETS)
    assert all(cached.read(addr) == constant for addr, constant in constants.items())       # the model says the same
    assert await bench.read(rm.DEPTH) == 0x1FFFF      # less; a clear writes the farthest depth
    assert await bench.read(rm.BLEND) == 0xFF         # blending off; alpha 255
    assert await bench.read(rm.ALPHA_TEST) == 0x700   # always

    rng = random.Random(5)
    values = ([0, 0xFFFFFFFF, 0x04000400, 0x04010401, 0x03FF03FF, 2, 1, 4, 8, 16, 32, 64, 128, 256, 512, 1024, 2048, 4096, 8192, 16384, 1 << 17]
              + [rng.getrandbits(32) for _ in range(6)])
    for value in values:
        for addr in (rm.DST_BASE, rm.DST_SIZE, rm.MODE, rm.COLOR, rm.TEX_BASE, rm.TEX_SIZE, rm.FOG_COLOR, rm.FOG_TABLE, rm.DEPTH,
                     rm.BLEND, rm.ALPHA_TEST, rm.SCISSOR_MIN, rm.SCISSOR_MAX, rm.TEX2_BASE, rm.TEX2_SIZE, rm.TEX_LOD, rm.COMBINE):
            word = {rm.FOG_COLOR: value ^ 0x5A5A, rm.BLEND: value ^ 0x33, rm.ALPHA_TEST: value ^ 0x2C6,
                    rm.SCISSOR_MIN: value ^ 0x01230456, rm.SCISSOR_MAX: value ^ 0x06540321, rm.TEX2_BASE: value ^ 0x00F1E2C0,
                    rm.TEX2_SIZE: value ^ 0x9A35, rm.TEX_LOD: value ^ 0x1A5C, rm.COMBINE: value ^ 0x15}.get(addr, value)   # each its own
            await bench.write(addr, word)
            model.write(addr, word)
        for addr in [*range(0, 0x34, 4), rm.FOG_COLOR, rm.FOG_TABLE, rm.FOG_TABLE + 4, rm.DEPTH, rm.BLEND, rm.ALPHA_TEST,
                     rm.SCISSOR_MIN, rm.SCISSOR_MAX, rm.SCISSOR_MAX + 4, rm.TEX2_BASE - 4, rm.TEX2_BASE, rm.TEX2_SIZE, rm.TEX_LOD,
                     rm.TEX_LOD + 4]:
            assert await bench.read(addr) == model.read(addr), f"register {addr:#x} after writing {value:#x}"

    # A reset puts every one of them back, whatever it was.
    settings = (rm.DST_BASE, rm.DST_SIZE, rm.MODE, rm.COLOR, rm.TEX_BASE, rm.TEX_SIZE, rm.FOG_COLOR, rm.DEPTH, rm.BLEND, rm.ALPHA_TEST,
                rm.SCISSOR_MIN, rm.SCISSOR_MAX, rm.PRIM, rm.TEX2_BASE, rm.TEX2_SIZE, rm.TEX_LOD, rm.COMBINE)
    model = rm.RasterModel({}, DEPTH_WORDS, TEX_BITS)
    for value in (0xFFFFFFFF, 0x5A5A5A5A):
        for addr in settings:
            await bench.write(addr, value)
        await bench.reset()
        for addr in settings:
            assert await bench.read(addr) == model.read(addr), f"register {addr:#x} after {value:#x} and a reset"

    # The parameter list: the place of the next word counts up, leaves out
    # what the mode leaves out, and a write to CTRL starts it afresh.
    lengths = {0: 25, rm.MODE_SHADE: 43, rm.MODE_TEXTURE: 37, rm.MODE_SHADE | rm.MODE_TEXTURE: 55,
               rm.MODE_PERSP: 25, rm.MODE_PERSP | rm.MODE_SHADE: 43, rm.MODE_PERSP | rm.MODE_TEXTURE: 43,
               rm.MODE_PERSP | rm.MODE_SHADE | rm.MODE_TEXTURE: 61,
               rm.MODE_MIP: 25, rm.MODE_MIP | rm.MODE_PERSP | rm.MODE_SHADE: 43, rm.MODE_MIP | rm.MODE_TEXTURE: 38,
               rm.MODE_MIP | rm.MODE_SHADE | rm.MODE_TEXTURE: 56, rm.MODE_MIP | rm.MODE_PERSP | rm.MODE_TEXTURE: 44,
               rm.MODE_MIP | rm.MODE_PERSP | rm.MODE_SHADE | rm.MODE_TEXTURE: 62}
    # With triangle setup: six words for the edges' nineteen, three for depth's six, six for
    # the colours' eighteen; the texture's as many as before, and no triangle LOD.
    lengths.update({rm.MODE_SETUP | mode: length - 13 - 3 - (12 if mode & rm.MODE_SHADE else 0)
                    - (1 if mode & rm.MODE_MIP and mode & rm.MODE_TEXTURE else 0) for mode, length in lengths.items()})
    lengths.update({rm.MODE_VERTEX_ALPHA | mode: length for mode, length in lengths.items()})      # not a word more
    assert lengths[rm.MODE_SETUP] == 9 and max(lengths.values()) == 62 and len(lengths) == 56
    assert lengths[rm.MODE_SETUP | rm.MODE_MIP | rm.MODE_PERSP | rm.MODE_SHADE | rm.MODE_TEXTURE] == 33
    # 12 words more with bit 13, and only with texture.
    lengths.update({rm.MODE_TWO_TEXTURES | mode: length + (12 if mode & rm.MODE_TEXTURE else 0) for mode, length in lengths.items()})
    assert max(lengths.values()) == 74 and len(lengths) == 112
    lengths.update({rm.MODE_PERSP_COLOR | mode: length for mode, length in lengths.items() if mode & rm.MODE_PERSP and mode & rm.MODE_SHADE})     # nothing to a list
    for mode, length in lengths.items():
        assert rm.list_length(mode) == length
        for device in (bench, model):
            res = device.write(rm.MODE, mode)
            if device is bench:
                await res
        assert await bench.read(rm.MODE) == mode
        for n in range(1, 8):
            await bench.write(rm.PARAM, 0)      # zeros: a triangle of no rows, if it came to that
            assert await bench.read(rm.PARAM) == (n + 13 if mode & rm.MODE_SETUP and n >= 6 else n)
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
    colour and with a colour per vertex, with dithering and without."""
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
    long one, gradients, depths, colours and texture coordinates of any
    size, and with perspective any S, T and Q: a Q of 0, one that changes
    sign across the triangle, quotients that do not fit; with mip levels any
    triangle LOD (sent, or made of any words at the vertices), LOD bias and fixed level, with textures that have their mip levels and ones that do not,
    from one level or with trilinear filtering; with a second texture of any
    kind, combined in any way; on surfaces that are not
    square in Morton order; in fog of any colour and any amounts. The
    hardware does what the model does.

    One rule of the edges' stepper is broken here on purpose, and its check
    is off meanwhile: at a step, n and the remainder are below d
    (rtl/rast/rast_edge.sv). The PC keeps that for every triangle; these are
    not triangles."""
    rules = [edge.below_d_at_go.off for edge in (dut.u_engine.u_major, dut.u_engine.u_minor)]
    for rule in rules:
        rule.value = 1

    def draw(r, rng):
        r.clear_depth()
        r.texture(TEX_A, 16)
        textures = textures_for(r)
        r._set(raster.RAST_TEX2_BASE, TEX_A)        # (after a reset it is address 0, which one of the surfaces covers)
        word = lambda: rng.getrandbits(16)  # noqa: E731
        r.fog(False, word(), [rng.getrandbits(8) for _ in range(64)])
        near = lambda limit: rng.randint(-8, limit + 8) & 0xFFFF  # noqa: E731
        third = random.Random(r.base + 1)   # (for vertex alpha, the same way)
        other = random.Random(r.base)       # (its own numbers: the rest of the drawing is as it was before the scissor)
        for n in range(100):
            if other.random() < 0.15:  # the scissor rectangle: none, some of the surface, any words
                low, high = other.choice([(0, 0x04000400), (0x00030005, r.height - 4 << 16 | r.width - 3),
                                          (other.getrandbits(32), other.getrandbits(32))])
                r._set(raster.RAST_SCISSOR_MIN, low)
                r._set(raster.RAST_SCISSOR_MAX, high)
            if rng.random() < 0.1:
                r.depth(test=rng.random() < 0.5, write=rng.random() < 0.5)
            if rng.random() < 0.1:
                r.dither(rng.random() < 0.5)
            if rng.random() < 0.1:
                at = rng.choice(textures)
                r.texture(at, rng.choice(TEXTURE_SIZES[at]), levels=rng.random() < 0.6, format=rng.choice(raster.TEX_FORMATS))
            if rng.random() < 0.05:     # any word: any texel format, also the one that there is not
                r._set(raster.RAST_TEX_SIZE, rng.getrandbits(32))
            if rng.random() < 0.03:
                r.textures_changed()
            if rng.random() < 0.1:
                r._set(raster.RAST_FOG_COLOR, word())
            if rng.random() < 0.15:    # the alpha test: off, a cut-out's, any word
                r._set(raster.RAST_ALPHA_TEST, rng.choice([0x700, 0x680, 0x700, rng.getrandbits(32)]))
            if rng.random() < 0.1:     # any word: an entry and its amount
                r.link.write(raster.RAST_FOG_TABLE, rng.getrandbits(32))
            if rng.random() < 0.2:     # blending: off, over, additive, any alpha; any word
                r._set(raster.RAST_BLEND, rng.choice([0xFF, 0x1FF, 0x180, 0x100, 0x300 | rng.getrandbits(8), 0x500 | rng.getrandbits(8),
                                                      0x700 | rng.getrandbits(8), rng.getrandbits(32)]))
            if other.random() < 0.2:   # the second texture: one that is there, with any settings; or any word
                at = other.choice(textures)
                width, height = raster.sides(other.choice(TEXTURE_SIZES[at]))
                r._set(raster.RAST_TEX2_BASE, at if other.random() < 0.9 else other.getrandbits(32))
                r._set(raster.RAST_TEX2_SIZE, other.choice([width.bit_length() - 1 | (height.bit_length() - 1) << 4
                                                            | other.getrandbits(24) << 8, other.getrandbits(32)]))
            two = other.random() < 0.5
            shade, texture, persp, mip = (rng.random() < 0.5 for _ in range(4))
            r._set_mode((raster.MODE_SHADE, raster.MODE_TEXTURE, raster.MODE_FILTER, raster.MODE_PERSP, raster.MODE_MIP,
                         raster.MODE_MORTON, raster.MODE_FOG, raster.MODE_TRILINEAR, raster.MODE_TWO_TEXTURES),
                        (shade, texture, rng.random() < 0.5, persp, mip, rng.random() < 0.25, rng.random() < 0.5,
                         rng.random() < 0.5, two))
            r._set_mode((raster.MODE_VERTEX_ALPHA,), (third.random() < 0.5,))
            if third.random() < 0.4:   # the colour combine mode: any word
                r._set(raster.RAST_COMBINE, third.getrandbits(32))
            r._set(raster.RAST_COLOR, word())

            def edge():
                d = rng.choice([0, 1, 7, 100, word()])
                return [near(r.width), rng.randint(-3, 3) & 0xFFFF,
                        rng.choice([0, d, word()]), rng.choice([0, d, word(), max(d - 1, 0)]), d]

            def value():
                words = [word() for _ in range(6)]
                if rng.random() < 0.5:
                    words[5] = rng.choice([0, 0xFFFF])     # a gradient per pixel that is not wild
                return words

            y = rng.choice([near(r.height), near(r.height), 0xFFFF, 0x8000, 1023, 1024])
            rows = [rng.choice([0, 1, rng.randint(0, r.height + 4)]) for _ in range(2)]
            if FPGA_SETUP:     # any six words: mostly about the surface, top to bottom or not
                about = lambda limit: rng.choice([rng.randint(-99, 16 * limit + 99), rng.randint(-99, 16 * limit + 99), word()]) & 0xFFFF  # noqa: E731
                ys = [about(r.height) for _ in range(3)]
                if rng.random() < 0.8:
                    ys.sort(key=lambda y: y - 65536 if y & 0x8000 else y)
                words = [part for y in ys for part in (about(r.width), y)]
            else:
                words = [word(), y] + rows + edge() + edge() + edge()
            if FPGA_SETUP:      # any words at the vertices: depth, colours, texture coordinates
                words += [word() for _ in range(3 + (6 if shade else 0) + (12 if texture else 0))]
                if texture and persp:
                    kind = rng.random()              # Q is 0 everywhere; or mostly not near 0; or anything
                    words += [0] * 6 if kind < 0.3 else [word(), rng.getrandbits(15)] * 3 if kind < 0.65 else [word() for _ in range(6)]
            else:
                for _ in range(1 + (3 if shade else 0) + (2 if texture else 0)):
                    words += value()
                if texture and persp:
                    q = value()
                    if rng.random() < 0.3:
                        q = [0] * 6                      # Q is 0 everywhere
                    elif rng.random() < 0.5:
                        q[1], q[5] = rng.getrandbits(15), rng.choice([0, 0xFFFF])    # mostly not near 0
                    words += q
            if texture and mip and not FPGA_SETUP:   # any triangle LOD, or one that gives levels of all kinds
                words.append(rng.choice([word(), rng.randint(-700, 200) & 0xFFFF, rng.randint(-150, 60) & 0xFFFF]))
            if texture and two:                      # S2 and T2: any, or gradients that are not wild
                for _ in range(2):
                    more = [other.getrandbits(16) for _ in range(6)]
                    if not FPGA_SETUP and other.random() < 0.5:
                        more[3], more[5] = (other.choice([0, 0xFFFF]) for _ in range(2))
                    words += more
            if texture and mip:                      # the LOD bias, or a fixed level
                r._set(raster.RAST_TEX_LOD, other.choice([0, other.randint(-60, 60) & 0xFFF, other.getrandbits(32), (other.randint(-60, 60) & 0xFFF) << 16,
                                                          rm.LOD_FIXED | other.randrange(160)]))
            assert len(words) == rm.list_length(r._mode)
            r.send(words)

    bench = Bench(dut, stall=stall, seed=2)
    await bench.start()
    try:
        for seed, (base, width, height) in enumerate(SURFACES):
            await compare(bench, draw, base, width, height, seed=seed + 10, textures=some_textures(random.Random(seed)))
    finally:
        for rule in rules:
            rule.value = 0


@cocotb.test()
async def shading_turned_off_within_a_list(dut):
    """The list ends with the word that makes it long enough for the mode of
    the moment. With 30 words of a shaded triangle there and shading then
    turned off, the next word ends it, and the triangle is drawn in one
    colour from what is there."""
    def draw(r, rng):
        r.depth(test=False, write=False)
        words = raster.triangle_words((0, 0, 5), (16 * 12, 0, 5), (0, 16 * 12, 5), colors=[(255, 0, 0)] * 3, fpga_setup=FPGA_SETUP)
        # (With triangle setup the list has 15 words, and the last goes to place 30 all the same.)
        there = 14 if FPGA_SETUP else 30
        r._set_mode((raster.MODE_SHADE,), (True,))
        for word in words[:there]:
            r.link.write(raster.RAST_PARAM, word)
        r._set_mode((raster.MODE_SHADE,), (False,))
        r._set(raster.RAST_COLOR, 0x1234)
        r.link.write(raster.RAST_PARAM, words[there])
        r.triangle((8, 8, 0), (16, 8, 0), (16, 16, 0), color=0x4321)   # and the next list starts at its start

    bench = Bench(dut)
    await bench.start()
    assert await compare(bench, draw, 0x900, 16, 16) == 66 + 36
    assert [data for _addr, data in bench.log] == [0x1234] * 66 + [0x4321] * 36


@cocotb.test()
@cocotb.parametrize(stall=[0.0, 0.4])
async def scissored(dut, stall):
    """Triangles of every kind inside scissor rectangles: within the
    surface, over its sides, empty ones, any words in the two registers,
    and none in between. Rows and pixels outside are stepped over: the
    hardware writes what the model writes, and counts the same pixels."""
    def draw(r, rng):
        r.clear_depth()
        r.texture(TEX_A, 16, filter=True, levels=True)
        for n in range(60):
            if n == 0 or rng.random() < 0.3:
                pick = rng.random()
                if pick < 0.15:
                    r.scissor()
                elif pick < 0.3:
                    r._set(raster.RAST_SCISSOR_MIN, rng.getrandbits(32))
                    r._set(raster.RAST_SCISSOR_MAX, rng.getrandbits(32))
                else:       # mostly a rectangle; now and then the wrong way round, which is empty
                    xs, ys = ([rng.randint(0, limit + 6) for _ in range(2)] for limit in (r.width, r.height))
                    if rng.random() < 0.9:
                        xs.sort(), ys.sort()
                    r.scissor(xs[0], ys[0], xs[1], ys[1])
            if rng.random() < 0.2:
                r.depth(test=rng.random() < 0.7, write=rng.random() < 0.7)
            if rng.random() < 0.15:
                r.blend(rng.random() < 0.5, rng.randrange(256))
            if rng.random() < 0.1:
                r.clear_depth()             # all of it, whatever the rectangle
            # Large ones too: over the whole rectangle and out on every side.
            reach = rng.choice([0, 0, 30, 200])
            tri = [(rng.uniform(-reach, r.width + reach), rng.uniform(-reach, r.height + reach), rng.randrange(65536))
                   for _ in range(3)] if reach else random_triangle(rng, r.width, r.height)
            kind = rng.random()
            if kind < 0.4:
                r.triangle(*tri, color=rng.getrandbits(16))
            elif kind < 0.7:
                r.triangle(*tri, colors=random_colours(rng))
            else:
                r.triangle(*tri, uvs=[(rng.uniform(-40, 40), rng.uniform(-40, 40)) for _ in range(3)],
                           ws=[rng.uniform(1, 5) for _ in range(3)] if rng.random() < 0.5 else None)

    bench = Bench(dut, stall=stall, seed=31)
    await bench.start()
    for seed, (base, width, height) in enumerate(SURFACES):
        writes = await compare(bench, draw, base, width, height, seed=seed + 300, textures=some_textures(random.Random(seed)))
        assert writes > 300
        # Pixels were left out: every write is inside the surface, and far from every pixel of it was written.
        assert all((addr - base) % (1 << 24) < width * height for addr, _data in bench.log)


@cocotb.test()
@cocotb.parametrize(stall=[0.0, 0.4])
async def clamped_textures(dut, stall):
    """Textures whose u, v or both are clamped at the edges, among ones
    that repeat: filtered or not, of any size and shape, from one mip
    level or two, with perspective or without, with coordinates inside the
    texture and far beyond its edges on both sides."""
    def draw(r, rng):
        r.clear_depth()
        textures = textures_for(r)
        for n in range(45):
            if n == 0 or rng.random() < 0.3:
                at = rng.choice(textures)
                r.texture(at, rng.choice(TEXTURE_SIZES[at]), filter=rng.random() < 0.6, levels=rng.random() < 0.7,
                          format=rng.choice(raster.TEX_FORMATS), clamp=(rng.random() < 0.7, rng.random() < 0.7))
            if rng.random() < 0.15:
                r.mip(rng.random() < 0.8, bias=rng.choice([0, 0, -1, 0.5, 2]))
            if rng.random() < 0.15:
                r.trilinear(rng.random() < 0.5)
            if rng.random() < 0.2:
                r.depth(test=rng.random() < 0.6, write=rng.random() < 0.7)
            tri = random_triangle(rng, r.width, r.height)
            # Around the texture (most pixels near an edge or just beyond), and far out.
            size = max(r._tex_size)
            spread, middle = rng.choice([(size, size / 2), (size, 0), (3 * size, size / 2), (300, 0), (1500, 0)])
            uvs = [(middle + rng.uniform(-spread, spread), middle + rng.uniform(-spread, spread)) for _ in range(3)]
            ws = [rng.uniform(1, rng.choice([1.2, 5, 60])) for _ in range(3)] if rng.random() < 0.5 else None
            if rng.random() < 0.7:
                r.triangle(*tri, uvs=uvs, ws=ws)
            else:
                r.triangle(*tri, uvs=uvs, ws=ws, colors=random_colours(rng))

    bench = Bench(dut, stall=stall, seed=32)
    await bench.start()
    for seed, (base, width, height) in enumerate(SURFACES):
        writes = await compare(bench, draw, base, width, height, seed=seed + 320, textures=some_textures(random.Random(seed)))
        # (Enough was fetched to be worth it: less with the smallest build's textures of 32 x 32.)
        assert writes > 500 and len(bench.reads) > (1000 if TEX_BITS > 5 else 500)


@cocotb.test()
@cocotb.parametrize(stall=[0.0, 0.4])
async def textured_triangles(dut, stall):
    """Triangles with a texture, over each other: filtered or not, in white,
    in a colour or shaded, with perspective (near vertices and far ones) or
    without, going from one texture to another of any size, with their mip
    levels or without, drawn small and large."""
    def draw(r, rng):
        textures = textures_for(r)
        for n in range(80):
            if n % 10 == 0:          # (or most pixels are hidden after a while, and those ask the cache for nothing)
                r.clear_depth()
            if n == 0 or rng.random() < 0.2:
                at = rng.choice(textures)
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
        # Blocks were pushed out and fetched again.
        assert len(bench.fetched) > len(set(bench.fetched)) > 10


@cocotb.test()
async def texture_sizes(dut):
    """Every size of texture, drawn pixel for texel and enlarged, filtered
    and not; a size above the largest; and a texture that the rasteriser has
    drawn itself, over one that it had drawn with before."""
    def draw(r, rng):
        r.depth(test=False, write=False)
        for n in range(TEX_BITS + 1):
            size = 1 << n
            for filtered in (False, True):
                r.texture(TEX_B, size, filter=filtered)
                quad(r, 0, 0, min(size, 64), min(size, 64), 0, 0, min(size, 64), min(size, 64))
                quad(r, 0, 0, 64, 64, -size / 2, -size / 4, size, size * 1.25, w=3 if n % 2 else None)
        r.texture(TEX_B, 256)                  # taken as the largest there is: 128 x 128 words
        quad(r, 0, 0, 64, 64, 0, 0, 128, 128)
        # Draw with the 8 x 8 words at 0x1000 as a texture; then draw a
        # picture there, say so, and draw with that. (A surface is row after
        # row, a texture is not: the picture is used as it comes out.)
        r.texture(0x1000, 8, filter=True)
        quad(r, 0, 0, 64, 64, 0, 0, 16, 16)
        r.target(0x1000, 8, 8)
        r.triangle((0, 0, 0), (8, 0, 0), (0, 8, 0), colors=[(255, 0, 0), (0, 255, 0), (0, 0, 255)])
        r.triangle((8, 0, 0), (8, 8, 0), (0, 8, 0), color=0xFFFF)
        r.textures_changed()
        r.target(0x4000, 64, 64)
        quad(r, 0, 0, 64, 64, 0, 0, 16, 16)

    bench = Bench(dut, stall=0.1, seed=5)
    await bench.start()
    await compare(bench, draw, 0x4000, 64, 64,
                  textures={TEX_B: [random_texture(random.Random(8), 128)], 0x1000: [random_texture(random.Random(7), 8)]})
    assert bench.fetched.count(0x1000 // BLOCK) == 2 and bench.fetched[-1] == 0x1000 // BLOCK
    assert set(range(TEX_B // BLOCK, TEX_B // BLOCK + 4 ** TEX_BITS // BLOCK)) <= set(bench.fetched)
    last = bench.log[-64 * 64:]
    assert len({data for _addr, data in last}) > 100 and 0xFFFF in {data for _addr, data in last}


@cocotb.test()
async def texture_levels(dut):
    """Every size of texture with its mip levels: each level drawn pixel
    for texel, filtered and not, then a triangle that runs from near to far
    through all of them, and one without perspective that is drawn small.
    The levels are random pictures: any texel from a wrong place shows."""
    def draw(r, rng):
        r.depth(test=False, write=False)
        for n in range(min(TEX_BITS + 2, 9)):         # the last one is above the build's largest (if the library has such)
            size = 1 << n
            for filtered in (False, True):
                r.texture(TEX_B, size, filter=filtered, levels=True)
                n_store = min(n, TEX_BITS)
                assert r.link.read(raster.RAST_TEX_SIZE) == n_store * 0x11 | 256
                for level in range(n_store + 1):
                    side = min(size >> level, 64)
                    quad(r, 0, 0, side, side, 0, 0, side << level, side << level, w=2 if level % 2 else None)
                r.triangle((0, 0, 0), (64, 0, 0), (0, 64, 0), uvs=[(0, 0), (40, 0), (0, 40)], ws=[1, 5, 60])
                r.triangle((64, 0, 0), (64, 64, 0), (0, 64, 0), uvs=[(0, 0), (700, 100), (90, 800)])

    bench = Bench(dut, stall=0.1, seed=6)
    await bench.start()
    await compare(bench, draw, 0x4000, 64, 64, textures={TEX_B: random_levels(random.Random(9), max(128, 1 << TEX_BITS))})
    # Blocks of the largest texture and its mip levels and no others; all of
    # them, where the 64 x 64 pixels show all of the texture.
    blocks = set(range(TEX_B // BLOCK, TEX_B // BLOCK - (-rm.pyramid_words(TEX_BITS) // BLOCK)))
    # (Of a 256 x 256 one they show a 16th, and all of its mip levels from the third on.)
    assert set(bench.fetched) <= blocks and len(set(bench.fetched)) > len(blocks) // (2 if TEX_BITS < 8 else 4)
    assert TEX_BITS > 6 or set(bench.fetched) == blocks


@cocotb.test()
@cocotb.parametrize(stall=[0.0, 0.4])
async def two_levels(dut, stall):
    """Trilinear filtering, pixels from two mip levels of the texture:
    triangles in perspective that run through the levels, and ones without
    that name a level and a fraction; filtered and not; with trilinear
    filtering switched on and off between them, with textures that have no
    mip levels, with the mip levels not in use, and with triangles without
    texture in between; behind and in front of each other. Three textures,
    of which two share places in the cache: a pixel's second visit can
    throw out what the next pixel's first needs. Every write, every fetch
    and all the counters are the model's: a pixel counts once."""
    def draw(r, rng):
        r.clear_depth()
        textures = textures_for(r)
        r.texture(TEX_A, 16, filter=True, levels=True)
        for n in range(44):
            if n % 4 == 0:
                r.trilinear(rng.random() < 0.8)
            if rng.random() < 0.3:
                at = rng.choice(textures)
                r.texture(at, rng.choice(TEXTURE_SIZES[at]), filter=rng.random() < 0.6, levels=rng.random() < 0.85)
            if rng.random() < 0.2:
                r.depth(test=rng.random() < 0.6, write=rng.random() < 0.6)
            if rng.random() < 0.05:
                r.textures_changed()
            r.mip(rng.random() < 0.9, bias=rng.choice([0, 0, -1, 0.5]))
            # What the library never sends: the mode says "with its mip levels"
            # for a texture that was set without them. One level, then.
            levels = r._tex_levels
            r._tex_levels = levels or rng.random() < 0.6
            tri = random_triangle(rng, r.width, r.height)
            spread = rng.choice([30, 200, 900])
            uvs = [(rng.uniform(-spread, spread), rng.uniform(-spread, spread)) for _ in range(3)]
            kind = rng.random()
            if kind < 0.1:
                r.triangle(*tri, color=rng.getrandbits(16))
            elif kind < 0.55:      # near to far, through the levels
                far = rng.choice([2, 8, 60])
                r.triangle(*tri, uvs=uvs, ws=[rng.uniform(1, far) for _ in range(3)],
                           **({"colors": random_colours(rng)} if rng.random() < 0.4 else {}))
            else:                  # a level by name, with a fraction: also below 0 and beyond the last
                r.mip(level=rng.choice([0, 0.5, 1.25, 2.9375, 3, 6.5, -0.25, rng.randrange(0, 90) / 16]))
                r.triangle(*tri, uvs=uvs)
            r._tex_levels = levels

    bench = Bench(dut, stall=stall, seed=14)
    await bench.start()
    for seed, (base, width, height) in enumerate(SURFACES):
        writes = await compare(bench, draw, base, width, height, seed=70 + seed, textures=some_textures(random.Random(seed)))
        assert writes > 1500 and len(bench.fetched) > 20


@cocotb.test()
@cocotb.parametrize(stall=[0.0, 0.4])
async def two_textures(dut, stall):
    """Two textures on a pixel: each of any size, texel format, filtering
    and clamping of its own, combined in all four ways; the first one with
    its mip levels or without, from one level or two, and the second one
    the same, by settings of its own; the same texture for both among them; with triangles of one texture and of none in between,
    in perspective or not, shaded, in fog, blended, cut out by the first
    one's alpha, behind and in front of each other. Every write and every
    fetch is the model's: the cache is split for the ones and whole for the
    others, with what it holds staying in it."""
    def draw(r, rng):
        r.clear_depth()
        textures = textures_for(r)
        second = lambda: {"levels": rng.random() < 0.7, "trilinear": rng.random() < 0.5}  # noqa: E731

        def one_of_them(**more):
            at = rng.choice(textures)
            return {"base": at, "size": rng.choice(TEXTURE_SIZES[at]), "format": rng.choice(raster.TEX_FORMATS),
                    "clamp": rng.choice([False, False, True, (True, False), (False, True)]), "filter": rng.random() < 0.6, **more}

        r.fog(False, rng.getrandbits(16), [rng.getrandbits(8) for _ in range(64)])
        r.texture(**one_of_them(levels=True))
        r.texture2(**one_of_them(**second()))
        for n in range(60):
            if rng.random() < 0.3:
                r.texture(**one_of_them(levels=rng.random() < 0.7))
            if rng.random() < 0.5:
                r.texture2(**one_of_them(combine=rng.choice(raster.TEXTURE_COMBINES), **second()))
            if rng.random() < 0.3:
                r.trilinear(rng.random() < 0.6)
            if rng.random() < 0.2:
                r.depth(test=rng.random() < 0.6, write=rng.random() < 0.6)
            if rng.random() < 0.2:
                r._set(raster.RAST_ALPHA_TEST, rng.choice([0x700, 0x700, 0x680, 0x120]))
            if rng.random() < 0.2:
                r._set(raster.RAST_BLEND, rng.choice([0xFF, 0xFF, 0x1FF, 0x180, 0x3FF, 0x5FF]))
            if rng.random() < 0.05:
                r.textures_changed()
            r.fog(rng.random() < 0.3)
            r.mip(rng.random() < 0.9, bias=rng.choice([0, 0, -1, 0.5]), bias2=rng.choice([0, 0, 1.25, -2]),
                  level2=rng.choice([None, None, 0, 0.5, 1.8125, 3, 9]))
            tri = random_triangle(rng, r.width, r.height)
            coordinates = lambda: [(rng.uniform(-spread, spread), rng.uniform(-spread, spread)) for _ in range(3)]  # noqa: E731
            spread = rng.choice([20, 90, 400])
            more = {"uvs": coordinates()}
            spread = rng.choice([5, 20, 90, 400])
            if rng.random() < 0.85:
                more["uvs2"] = coordinates()
            if rng.random() < 0.6:
                far = rng.choice([1.2, 5, 60])
                more["ws"] = [rng.uniform(1, far) for _ in range(3)]
            if rng.random() < 0.1:
                more = {}
            if rng.random() < 0.4:
                more["colors"] = random_colours(rng)
            r.triangle(*tri, **more)

    bench = Bench(dut, stall=stall, seed=15)
    await bench.start()
    for seed, (base, width, height) in enumerate(SURFACES):
        writes = await compare(bench, draw, base, width, height, seed=170 + seed, textures=some_textures(random.Random(seed)))
        assert writes > 1500 and len(bench.fetched) > 40, (writes, len(bench.fetched))


@cocotb.test()
@cocotb.parametrize(stall=[0.0, 0.4])
async def two_textures_with_levels(dut, stall):
    """Two textures that are alike in nothing, so that what belongs to the one
    shows if the other gets it: size and shape, how small they are drawn,
    LOD bias, fixed level or not, trilinear filtering of the one, the
    other, both or neither, mip levels the same. Large triangles: many
    pixels in a row whose visits end two in a clock. With the FPGA's
    triangle setup, edge parameters and gradients in between: the second
    texture is then at level 0, whatever the triangle before had."""
    seen, two_ended = set(), 0

    def draw(r, rng):
        nonlocal two_ended
        model = r.link.model
        points, chosen = model.texture_points, []

        def noting(here, second=False):
            out = points(here, second)
            chosen.append((second, [level for _u, _v, level in out[0]]))
            return out

        model.texture_points = noting
        r.clear_depth()
        r.depth(test=False, write=True)
        shapes = [((TEX_A, 16), (TEX_B, (128, 32))), ((TEX_B, (16, 64)), (TEX_A, 8)), ((TEX_B, 64), (TEX_A, (2, 8))),
                  ((TEX_A, (16, 4)), (TEX_B, 128))]
        ways = [(levels, levels2, trilinear, trilinear2) for levels in (True, False) for levels2 in (True, False)
                for trilinear in (False, True) for trilinear2 in (False, True) if levels or levels2]
        rng.shuffle(ways)
        turn = 0
        for n, (levels, levels2, trilinear, trilinear2) in enumerate(ways):
            (one, size), (two, size2) = shapes[n % 4]
            r.texture(one, size, filter=rng.random() < 0.5, levels=levels)
            r.texture2(two, size2, filter=rng.random() < 0.5, levels=levels2, trilinear=trilinear2,
                       combine=rng.choice(["add", "add_signed", "modulate"]))
            r.trilinear(trilinear)
            turn += levels2 and not trilinear2
            r.mip(bias=rng.choice([0, 1.5, -1]), bias2=rng.choice([0.25, -1.75, 2]), level=rng.choice([None, None, 1.3125]),
                  level2=rng.choice([None, None, None, 2.6875]) if FPGA_SETUP
                  else [None, 1.25, 2.6875, 0.5][turn % 4] if not trilinear2 else rng.choice([0.5, 0.5, 1.25]))
            if n % 6 == 5:         # both have mip levels or one has, and the mode is without them
                r.mip(False)
                r._set(raster.RAST_TEX_LOD, 0x00380024)     # (biases, not looked at)
            for way in (FORMAT, "pc_setup", FORMAT) if FPGA_SETUP and n % 3 == 0 else (FORMAT,):
                r.send_as(way)
                small, small2 = rng.choice([(1, 6), (6, 1), (0.5, 3), (4, 12)])     # texels a pixel, about
                w, h = r.width, r.height
                corners = [(0, 0), (w, rng.randrange(h // 3)), (rng.randrange(w // 2), h)]
                at = [[(x * k + 3, y * k - 5) for x, y in corners] for k in (small, small2)]
                more = {"ws": [rng.uniform(1, rng.choice([1.5, 5])) for _ in range(3)]} if rng.random() < 0.6 else {}
                chosen.clear()
                r.triangle(*[(x, y, 500) for x, y in corners], uvs=at[0], uvs2=at[1], **more)
                assert chosen
                if way == "pc_setup" and r._level2 is None:
                    assert {level for second, out in chosen if second for level in out} <= {0, 1 if trilinear2 else 0}
                seen.update((second, len(out), level) for second, out in chosen for level in out)
                two_ended += len(chosen) // 2 if trilinear2 and levels2 and r._mip is not None else 0

    bench = Bench(dut, stall=stall, seed=17)
    await bench.start()
    for seed, (base, width, height) in enumerate(SURFACES[::2]):
        await compare(bench, draw, base, width, height, seed=270 + seed, textures=some_textures(random.Random(seed)))
    dut._log.info(f"{two_ended} pixels with trilinear filtering of the second texture; levels {sorted(seen)}")
    assert two_ended > 2000
    # (Without triangle setup the second one's are the fixed levels above, and 0.)
    assert all({level for which, visits, level in seen if (which, visits) == (second, n)} >= ({0, 1, 2} if FPGA_SETUP or not second else {0, 1})
               for second in (False, True) for n in (1, 2)), sorted(seen)


@cocotb.test()
async def combined(dut):
    """The four ways to combine two textures: one that goes from black to
    white from left to right with one that does from top to bottom, both
    filtered, so that about every part of the one meets every part of the
    other, up to where the result stops at black and at white; in white and
    in a colour. Not in one part of the colour only: each has its own
    numbers. (The model's formulas are tried with every pair of numbers in
    test_raster_model.py.)"""
    side = 32
    ramp = [n << 11 | (n * 63 // 31) << 5 | 31 - n for n in range(side)]      # red and green rise, blue falls
    pictures = {TEX_A: [[ramp for _ in range(side)]], TEX_B: [[[ramp[v]] * side for v in range(side)]]}
    seen = {}
    bench = Bench(dut, stall=0.1, seed=16)
    await bench.start()
    for color in (0xFFFF, 0x8C5F):
        for way in raster.COMBINES:
            def draw(r, rng):
                r.depth(test=False, write=False)
                r.texture(TEX_A, side, filter=True, clamp=True)
                r.texture2(TEX_B, side, filter=True, clamp=True, combine=way)
                for verts in ([(0, 0), (64, 0), (0, 64)], [(64, 0), (64, 64), (0, 64)]):
                    uvs = [(x / 2, y / 2) for x, y in verts]
                    r.triangle(*[(x, y, 0) for x, y in verts], uvs=uvs, uvs2=uvs, color=color)
            assert await compare(bench, draw, 0x1000, 64, 64, textures=pictures) == 64 * 64
            seen[way, color] = {data for _addr, data in bench.log}
    reds = {way: {data >> 11 for data in seen[way, 0xFFFF]} for way in raster.COMBINES}
    assert all(red == set(range(32)) for red in reds.values()), reds
    assert len({frozenset(data) for data in seen.values()}) == 8


@cocotb.test()
async def mixed(dut):
    """Two textures mixed by an alpha: by the vertices', from none to all across
    a square; and by the second texture's, each that a texel can have. In all four
    numbers of the two, with parts of either texture from black to white; nearest,
    filtered and with trilinear filtering of the second; with the constant alpha and
    COMBINE set to things that must not matter to it; and triangles of one
    texture and of none in between, at once. Every pixel is drawn, and most show neither texture alone."""
    greys = [[a << 12 | x << 8 | (15 - x) << 4 | (x ^ 5) for x in range(16)] for a in range(16)]
    ramp = [[n << 11 | (n * 63 // 31) << 5 | 31 - n for n in range(0, 32, 2)]] * 16
    levels = random_levels(random.Random(3), 16)[1:]
    kinds = collections.Counter()

    def draw(r, rng):
        r.depth(test=False, write=False)
        r.alpha_test("always", 0)
        ways = [(number, look, turned) for number in (4, 5, 6, 7) for look in ("nearest", "filtered", "trilinear") for turned in (False, True)] * 2
        rng.shuffle(ways)
        for number, look, turned in ways:
            r.dither(rng.random() < 0.3)
            r.blend(rng.random() < 0.3, rng.choice([0, 90, 255]))
            r.color_combine(rng.choice(raster.COLOR_COMBINES) if rng.random() < 0.4 else "modulate", rng.choice([None, True, False]), rng.random() < 0.5)
            r.texture(TEX_B, 16, filter=look != "nearest")
            r.texture2(TEX_A, 16, filter=look != "nearest", levels=look == "trilinear", trilinear=look == "trilinear",
                       combine=raster.TEXTURE_COMBINES[number & 5], format=rng.choice(("argb4444", "argb4444", "argb4444", "argb1555", "rgb565")))
            r._set(raster.RAST_TEX2_SIZE, r._sent[raster.RAST_TEX2_SIZE] | number << 14)
            corners = [(0, 0), (16, 0), (0, 16), (16, 16)]
            uvs, uvs2 = ([corner[::-1] for corner in corners], corners) if turned else (corners, [corner[::-1] for corner in corners])
            alphas = rng.choice([(0, 255, 0, 255), (0, 0, 255, 255), (255, 0, 0, 255), [rng.randrange(256) for _ in range(4)]])
            colours = [(255, 255, 255, alpha) if FPGA_SETUP else (255, 255, 255) for alpha in alphas]
            for three in ((0, 1, 2), (1, 3, 2)):
                r.triangle(*[(*corners[n], 30000) for n in three], colors=[colours[n] for n in three], uvs=[uvs[n] for n in three],
                           uvs2=[uvs2[n] for n in three])
            if rng.random() < 0.4:
                r.triangle((0, 0, 9), (9, 0, 9), (0, 9, 9), colors=[colours[n] for n in (0, 1, 2)], uvs=corners[:3] if rng.random() < 0.5 else None)
            kinds[number, look] += 1

    bench = Bench(dut, stall=0.1, seed=17)
    await bench.start()
    assert await compare(bench, draw, 0x1000, 16, 16, textures={TEX_A: [greys, *levels], TEX_B: [ramp]}) >= 48 * 256
    assert len(kinds) == 12, kinds


@cocotb.test()
@cocotb.parametrize(stall=[0.0, 0.4])
async def fog(dut, stall):
    """Triangles in fog: from the nearest depth to the farthest, in one
    colour, shaded and textured, dithered or not; the fog's amounts none
    at all, nothing but fog, growing, and anything; changed between
    triangles. The fog table outlives a reset, so every drawing writes it."""
    tables = [[0] * 64, [255] * 64, [4 * n for n in range(64)], None, [0] * 40 + [255] * 24, None]

    def draw(r, rng):
        r.clear_depth()
        r.texture(TEX_A, 16, filter=True, levels=True)
        for n in range(36):
            if n % 6 == 0:
                table = tables[n // 6] or [rng.getrandbits(8) for _ in range(64)]
                r.fog(True, rng.choice([0, 0xFFFF, rng.getrandbits(16)]), table)
            if rng.random() < 0.2:
                r.fog(rng.random() < 0.8, rng.getrandbits(16))
            if rng.random() < 0.3:
                r.dither(rng.random() < 0.5)
            if rng.random() < 0.2:
                r.depth(test=rng.random() < 0.5, write=rng.random() < 0.5)
            tri = [(x, y, rng.choice([0, 65535, 1023, 1024, 64511, 64512, rng.randrange(65536)]))
                   for x, y, _z in random_triangle(rng, r.width, r.height)]
            kind = rng.random()
            if kind < 0.3:
                r.triangle(*tri, color=rng.getrandbits(16))
            elif kind < 0.6:
                r.triangle(*tri, colors=random_colours(rng))
            else:
                r.triangle(*tri, uvs=[(rng.uniform(-40, 40), rng.uniform(-40, 40)) for _ in range(3)],
                           colors=random_colours(rng), ws=[rng.uniform(1, 5) for _ in range(3)])

    bench = Bench(dut, stall=stall, seed=8)
    await bench.start()
    for seed, (base, width, height) in enumerate(SURFACES[::2]):
        writes = await compare(bench, draw, base, width, height, seed=40 + seed, textures=some_textures(random.Random(seed)))
        assert writes > 1500


@cocotb.test()
async def drawn_textures(dut):
    """Textures that the rasteriser draws: shaded triangles into one, with
    the depth buffer; that one and a given one into a second; the mip
    levels of both; both on a surface that is row after row; then into the
    first again, which the cache has blocks of by then. The memory writes
    are the model's, and so is every fetch: the library says that textures
    have changed whenever the drawing leaves one."""
    DRAWN = 0x300000

    def draw(r, rng):
        textures = raster.Textures(r, DRAWN)
        plain, mixed = textures.room(16), textures.room(32)
        r.clear_depth()
        r.target(plain)
        r.dither()
        for _ in range(6):
            r.triangle(*random_triangle(rng, 16, 16), colors=random_colours(rng))
        r.make_levels(plain)

        r.clear_depth()
        r.target(mixed)
        r.texture(plain, filter=True)
        r.mip()
        quad(r, 0, 0, 32, 32, 0, 0, 40, 40)
        r.texture(TEX_A, 16, filter=False, levels=True)
        r.triangle((0, 0, 0), (32, 0, 0), (0, 32, 0), uvs=[(0, 0), (64, 0), (0, 64)], ws=[1, 3, 2],
                   colors=random_colours(rng))
        r.make_levels(mixed)

        # Two that are not square, each drawn with the first one and a triangle on top.
        wide, tall = textures.room((32, 8)), textures.room((2, 16))
        for drawn in (wide, tall):
            width, height = drawn.size
            r.clear_depth()
            r.target(drawn)
            r.texture(plain, filter=True)
            quad(r, 0, 0, width, height, 0, 0, 16, 16)
            r.triangle(*random_triangle(rng, width, height), colors=random_colours(rng))
            r.make_levels(drawn)

        r.target(0x4000, 64, 48)
        r.clear_depth()
        r.depth(test=False)         # (a hidden pixel fetches nothing, and here the fetches count)
        for _ in range(14):
            r.texture(rng.choice([plain, mixed, wide, tall]), filter=rng.random() < 0.7)
            r.mip(rng.random() < 0.8)
            more = {"ws": [rng.uniform(1, 9) for _ in range(3)]} if rng.random() < 0.5 else {}
            r.triangle(*random_triangle(rng, 64, 48), uvs=[(rng.uniform(-60, 60), rng.uniform(-60, 60)) for _ in range(3)], **more)

        r.target(plain)
        r.triangle((0, 0, 0), (16, 0, 0), (0, 16, 0), color=0xFFFF)
        r.target(0x4000, 64, 48)
        r.texture(plain, filter=True)
        quad(r, 0, 0, 64, 48, 0, 0, 16, 16)

    bench = Bench(dut, stall=0.2, seed=7)
    await bench.start()
    writes = await compare(bench, draw, 0x4000, 64, 48, seed=30, textures=some_textures(random.Random(3)))
    first = DRAWN // BLOCK
    assert writes > 6000 and bench.fetched.count(first) >= 4          # fetched again after each change
    assert {addr for addr, _data in bench.log if addr >= DRAWN} >= set(range(DRAWN + 384, DRAWN + 384 + 1365))
    assert 0xFFFF in {data for _addr, data in bench.log[-64 * 48:]}


@cocotb.test()
async def the_largest_surface_in_morton_order(dut):
    """1024 x 1024 in Morton order: small triangles in its corners and
    where its halves and quarters meet, so that every bit of x and of y has
    been 0 and 1."""
    def draw(r, rng):
        r.target(0x400000, 1024, 1024, morton=True)
        r.depth(test=False, write=False)     # the depth buffer is not that large
        r.dither()
        for x, y in ((1016, 1017), (506, 508), (760, 250), (-2, 1018), (1019, -3), (340, 680)):
            r.triangle((x, y, 9), (x + 8, y + 1, 9), (x + 2, y + 7, 9), colors=random_colours(rng))
            r.triangle((x + 1, y, 3), (x + 6, y + 2, 3), (x, y + 5, 3), color=rng.getrandbits(16))
        # With the depth test, only what is within the depth buffer is drawn: the first 76,800 numbers.
        r.depth()
        r.clear_depth()
        r.triangle((0, 0, 5), (300, 0, 5), (0, 300, 5), color=rng.getrandbits(16))

    bench = Bench(dut, stall=0.3, seed=9)
    await bench.start()
    assert await compare(bench, draw, 0x400000, 1024, 1024, seed=31) > 150
    assert max(addr for addr, _data in bench.log) > 0x4FFA00


@cocotb.test()
async def thin_surfaces_in_morton_order(dut):
    """Surfaces in Morton order that are far from square: x and y take
    turns for as many bits as the shorter side has, and the longer side's
    other bits follow. Each drawn all over and with a triangle on top, also
    with the depth test (which then goes by the same numbers)."""
    def draw(r, rng):
        r.dither()
        for width, height in ((1024, 4), (2, 1024), (512, 1), (1, 256), (64, 32), (16, 128)):
            r.target(0x400000, width, height, morton=True)
            r.depth(test=False, write=False)
            r.triangle((0, 0, 9), (width, 0, 9), (0, height, 9), colors=random_colours(rng))
            r.triangle((width, 0, 9), (width, height, 9), (0, height, 9), color=rng.getrandbits(16))
            r.depth()
            r.clear_depth()
            for _ in range(3):
                verts = [(rng.uniform(-6, width + 6), rng.uniform(-6, height + 6), rng.randrange(65536)) for _ in range(3)]
                r.triangle(*verts, colors=random_colours(rng))

    bench = Bench(dut, stall=0.2, seed=12)
    await bench.start()
    assert await compare(bench, draw, 0x400000, 1024, 4, seed=33) > 12000
    assert {addr for addr, _data in bench.log} >= set(range(0x400000, 0x400000 + 4096))


@cocotb.test()
async def surfaces_in_morton_order_of_any_size(dut):
    """Sides that are not powers of two, in Morton order, with the depth
    test: each surface drawn all over twice at one depth (the second time
    nothing may be drawn), then triangles at random depths. Every pixel
    has an address of its own, so a pixel never reads a depth that the one
    just before it in its row is still about to write. (Found by the review
    of December 2026: with a surface 3 wide, x = 0 and x = 2 were at one
    address, and the hardware drew both where the model drew one.)"""
    sizes = ((3, 8), (8, 3), (5, 7), (6, 6), (7, 2), (40, 30), (33, 21), (100, 5), (3, 3))

    def draw(r, rng):
        for width, height in sizes:
            r._set(raster.RAST_DST_SIZE, height << 16 | width)       # the library refuses these: straight to the registers
            r._set_mode((raster.MODE_MORTON,), (True,))
            r.width, r.height = width, height
            r.clear_depth()
            for color in (0x1234, 0x4321):
                r.triangle((0, 0, 100), (2 * width, 0, 100), (0, 2 * height, 100), color=color)
            for _ in range(6):
                verts = [(rng.uniform(-3, width + 3), rng.uniform(-3, height + 3), rng.randrange(200)) for _ in range(3)]
                r.triangle(*verts, colors=random_colours(rng))

    for stall, seed in ((0.0, 1), (0.4, 2)):
        bench = Bench(dut, stall=stall, seed=seed)
        await bench.start()
        writes = await compare(bench, draw, 0x400000, 3, 8, seed=40 + seed)
        assert writes > sum(width * height for width, height in sizes)
        assert 0x4321 not in {data for _addr, data in bench.log}


@cocotb.test()
async def not_square(dut):
    """Every shape of texture, with its mip levels: each level drawn
    pixel for texel (up to 24 pixels each way), filtered and not; the
    texture between its texels over its ends and its middle, the cache
    empty before; enlarged and repeated, off by fractions of a texel; a triangle
    that runs from near to far through the levels; and one with trilinear
    filtering. The memory is random words, the same for every shape: a
    texel from any wrong place shows."""
    def draw(r, rng):
        r.depth(test=False, write=False)
        for nu in range(TEX_BITS + 1):
            for nv in range(TEX_BITS + 1):
                if nu == nv and nu not in (0, 3):
                    continue                         # squares have tests of their own
                width, height = size = (1 << nu, 1 << nv)
                r.trilinear(False)
                for filtered in (False, True):
                    r.texture(TEX_B, size, filter=filtered, levels=True)
                    assert r.link.read(raster.RAST_TEX_SIZE) == nu | nv << 4 | 256
                    for level, (w, h) in enumerate(raster.level_sizes(size)):
                        across, down = min(w, 24), min(h, 24)
                        r.mip(level=level)
                        quad(r, 0, 0, across, down, 0, 0, across * width / w, down * height / h)
                # The texture itself between its texels, along each side: over
                # its end and on from its beginning, and over the middle (in
                # a row of 128 texels, from one block of 64 words into the
                # next, of which the pixels before have fetched only the first).
                r.mip(level=0)
                for middle in (1, 2):
                    quad(r, 0, 0, 20, 3, width / middle - 11.6, 0.3, width / middle + 8.4, 3.3)
                    quad(r, 0, 0, 3, 20, 0.3, height / middle - 11.6, 3.3, height / middle + 8.4)
                    r.textures_changed()
                r.mip()
                r.filter(rng.random() < 0.7)
                quad(r, 0, 0, 28, 12, -width / 2, -height / 4, width, height * 1.25, w=3 if (nu + nv) % 2 else None)
                r.triangle((0, 0, 0), (30, 0, 0), (0, 30, 0), uvs=[(0, 0), (2.5 * width, 0), (0, 2.5 * height)], ws=[1, 5, 60])
                r.trilinear()
                r.triangle((30, 0, 0), (30, 30, 0), (0, 30, 0), uvs=[(0, 0), (9 * width, 3 * height), (width, 11 * height)],
                           ws=[2, 1, 7])

    bench = Bench(dut, stall=0.1, seed=13)
    await bench.start()
    writes = await compare(bench, draw, 0x4000, 32, 32, textures={TEX_B: random_levels(random.Random(14), 1 << TEX_BITS)})
    blocks = set(range(TEX_B // BLOCK, TEX_B // BLOCK - (-rm.pyramid_words(TEX_BITS) // BLOCK)))
    assert set(bench.fetched) <= blocks and len(set(bench.fetched)) > len(blocks) // 8
    assert len({data for _addr, data in bench.log}) > 5000
    dut._log.info(f"textures that are not square: {writes} pixels")


def a_square(r, rng):
    """A filtered texture of 16 x 16 on 32 x 32 pixels."""
    r.depth(test=False, write=False)
    r.texture(TEX_A, 16, filter=True)
    quad(r, 0, 0, 32, 32, 0, 0, 16, 16)


async def send(bench, link):
    del bench.log[:], bench.reads[:]
    for addr, value in link.sent:
        await bench.write(addr, value)
    await bench.wait()
    assert not bench.errors, bench.errors[:3]


@cocotb.test()
async def what_is_cached_is_not_read_again(dut):
    """A texture's words are fetched when the first pixel needs them, and
    then not again: not for the next triangle, and not when the memory has
    changed meanwhile, which is why whoever changes it has to say so. Then
    everything is fetched afresh."""
    bench = Bench(dut, stall=0.2, seed=50)
    await bench.start()
    drawn = []
    for seed in (1, 2):                                    # the same square with two different pictures
        mem, _model, link, r = setup(32, 32, 0x4000)
        put_levels(mem, [random_texture(random.Random(seed), 16)], TEX_A)
        before = dict(mem)
        a_square(r, None)
        drawn.append((before, mem.log))
    blocks = [TEX_A + n for n in range(256)]

    bench.mem = dict(drawn[0][0])
    await send(bench, link)
    assert bench.log == drawn[0][1] and sorted(bench.reads) == blocks
    assert await bench.read(rm.TEX_FETCHES) == 4

    await send(bench, link)                                # once more: not one read
    assert bench.log == drawn[0][1] and bench.reads == []

    bench.mem = dict(drawn[1][0])                          # another picture in the memory, and nothing said:
    await send(bench, link)                                #   the old one is drawn
    assert bench.log == drawn[0][1] and bench.reads == []
    assert await bench.read(rm.TEX_FETCHES) == 4

    await bench.write(rm.CTRL, rm.CTRL_FLUSH_TEX)
    await bench.wait()
    assert await bench.read(rm.TEX_FETCHES) == 0
    await send(bench, link)                                # said: the new one
    assert bench.log == drawn[1][1] != drawn[0][1] and sorted(bench.reads) == blocks
    assert await bench.read(rm.TEX_FETCHES) == 4


@cocotb.test()
async def flushing_takes_its_time(dut):
    """A texture cache flush is a command like drawing: the next register
    write waits for it, and reads show `busy`. Nothing is read or written."""
    bench = Bench(dut, stall=0.5, seed=51)
    await bench.start()
    assert await bench.write(rm.TEX_BASE, 0x123456) == 0
    assert await bench.read(rm.TEX_BASE) == 0x123440       # a multiple of 64
    assert await bench.write(rm.TEX_SIZE, 0x34 | rm.TEX_LEVELS) == 0
    assert await bench.read(rm.CTRL) == 0                  # the size is a number and no command
    assert await bench.write(rm.CTRL, rm.CTRL_FLUSH_TEX) == 0
    assert await bench.read(rm.CTRL) == 1                  # busy from the very next clock
    assert await bench.read(rm.TEX_SIZE) == 0x34 | rm.TEX_LEVELS
    waited = await bench.write(rm.TEX_BASE, 0x654321)
    assert (1 << CACHE_SETS) <= waited < (1 << CACHE_SETS) + 12, waited     # a clock for each place
    assert await bench.read(rm.CTRL) == 0
    assert not bench.reads and not bench.log and not bench.errors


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
async def rejected_triangles(dut):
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
    assert bench.busy_clocks < 1024 + 20 + 4 * 6 * 20 + 7 * SET_UP


@cocotb.test()
async def lists_of_vertices(dut):
    """The list that has the three vertices (whichever submission format the
    rest of this file sends its triangles in): triangles of every shape, and
    with every set of attributes; rejected lists, which draw nothing and are
    not counted; the height that counts is the surface's when the list is
    complete; the mode's bit 11 turned on and off within a list; bit 12,
    which does nothing, with it and without; and lists of the other format
    after it. Then how long a write behind such a list waits, and a reset in
    the middle of either setup. That part writes bit 11 alone, where the
    library writes bit 12 too."""
    nothing = [[16, 16 * 9, 16 * 30, 16 * 2, 16 * 3, 16 * 20],                      # the first is below the second
               [0, 0, 160, 160, 320, 320],                                          # on one line
               [0, 9, 160, 12, 320, 23],                                            # between two rows' centres
               [77, 77, 77, 77, 77, 77],                                            # one point
               [0, -300 & 0xFFFF, 300, -200 & 0xFFFF, 100, -100 & 0xFFFF],          # above the surface
               [0, 16 * 30, 300, 16 * 40, 100, 16 * 50]]                            # below it
    colors, uvs = [(255, 0, 0), (0, 255, 0), (0, 0, 255)], [(0, 0), (16, 0), (0, 16)]

    def draw(r, rng):
        r.clear_depth()
        r.texture(TEX_A, 16)
        r.send_as("unindexed")
        model = r.link.model
        r.triangle((1, 1, 100), (30, 4, 100), (8, 25, 100), color=0x1111)                                  # depth only; the bend on the right
        r.triangle((30, 2, 50), (2, 12, 60), (25, 28, 70), colors=colors)                                   # colour; on the left
        r.triangle((3, 3, 20), (20, 3, 30), (10, 20, 40), uvs=uvs)                                          # texture; a flat top
        r.triangle((3, 3, 20), (20, 3, 20), (10, 20, 20), color=0x2222)
        r.triangle((10, 5, 10), (2, 22, 10), (28, 22, 10), uvs=uvs, ws=[1, 2, 3])                           # in perspective; a flat bottom
        r.triangle((10, 5, 9), (2, 22, 9), (28, 22, 9), color=0x3333)
        r.triangle((-30, -20, 5), (70, 10, 6), (5, 60, 7), colors=colors, uvs=uvs, ws=[3, 1, 2])            # everything; over all four sides
        r.triangle((-30, -20, 4), (70, 10, 4), (5, 60, 4), color=0x4444)
        # One whose vertices are as far out as vertices go: its area has all 32 bits.
        far_out = [(-2000, -2000, 9), (2000, -1500, 60000), (-1900, 2040, 30000)]
        (ax, ay, _), (bx, by, _), (cx, cy, _) = [(16 * x, 16 * y, z) for x, y, z in far_out]
        assert (bx - ax) * (cy - ay) - (cx - ax) * (by - ay) >= 1 << 31
        r.triangle(*far_out, colors=colors)
        drawn = model.read(rm.TRIANGLES)
        assert drawn == 9

        # Rejected: not drawn, not counted. With depth only, and with colours.
        for more in ({}, {"colors": colors}):
            values = raster.triangle_words((16, 16, 3), (16 * 30, 16 * 2, 3), (16 * 3, 16 * 20, 3), **more, fpga_setup=True)[6:]
            assert len(values) == (9 if more else 3)
            r._set_mode((raster.MODE_SHADE, raster.MODE_TEXTURE, raster.MODE_PERSP), (bool(more), False, False))
            before = model.rejected
            for verts in nothing:
                r.send(verts + values)
            assert model.read(rm.TRIANGLES) == drawn and model.rejected == before + len(nothing)
        # One row more by the time the last word comes, and the last of these has a row.
        r._set_mode((raster.MODE_SHADE,), (False,))
        r._set(raster.RAST_COLOR, 0x5555)
        for word in (nothing[-1] + [3, 3, 3])[:-1]:
            r.link.write(raster.RAST_PARAM, word)
        r._set(raster.RAST_DST_SIZE, 31 << 16 | r.width)
        r.link.write(raster.RAST_PARAM, 3)
        r._set(raster.RAST_DST_SIZE, r.height << 16 | r.width)
        assert model.read(rm.TRIANGLES) == drawn + 1

        # Triangle setup turned on after three words: the next three are vertex positions all the
        # same, then the depths.
        r.send_as("pc_setup")
        tri = ((16 * 4, 16 * 2, 2), (16 * 36, 16 * 9, 2), (16 * 12, 16 * 27, 2))
        words = raster.triangle_words(*tri, fpga_setup=True)
        for word in words[:3]:
            r.link.write(raster.RAST_PARAM, word)
        r.send_as("unindexed")
        r._set(raster.RAST_COLOR, 0x6666)
        for word in words[3:]:
            r.link.write(raster.RAST_PARAM, word)
        # Turned off after eight words (places 0 to 5, and two of the depths): the list goes on at
        # word 21 as one of the other format, and words 6 to 18 are still the ones that edge setup
        # made for the triangle before. With that triangle's words 0 to 5 in their places (the
        # model's: edge setup's were there until this list began), it is that one again, nearer
        # and in another colour.
        head = rm.edge_setup_words(words[:6], r.height)[:6]
        for word in head + [0x8000, 1]:
            r.link.write(raster.RAST_PARAM, word)
        r.send_as("pc_setup")
        r._set(raster.RAST_COLOR, 0x7777)
        for word in [0, 0, 0, 0]:
            r.link.write(raster.RAST_PARAM, word)
        assert model.read(rm.TRIANGLES) == drawn + 3
        # Turned off after nine, with shading on: after the three depths the list has gone on to word
        # 25, and takes the colours' 18 words from there. The same triangle again, in colours. (The
        # three depths are taken for the first three of a depth's six words: so without the test.)
        r.send_as("unindexed")
        r._set_mode((raster.MODE_SHADE,), (True,))
        r.depth(test=False, write=False)
        for word in head + [2, 2, 2]:
            r.link.write(raster.RAST_PARAM, word)
        r.send_as("pc_setup")
        assert model.read(rm.PARAM) == 25
        for word in raster.triangle_words(*tri, colors=colors)[25:]:
            r.link.write(raster.RAST_PARAM, word)
        assert model.read(rm.PARAM) == 0 and model.read(rm.TRIANGLES) == drawn + 4
        r.depth()

        # Bit 11 alone is all of the triangle setup, and bit 12 (with an alpha of 0 here) shows in no colour.
        z = 1
        for bits in (rm.MODE_VERTEX_ALPHA, 0, rm.MODE_SETUP, rm.MODE_SETUP | rm.MODE_VERTEX_ALPHA):
            r.link.write(raster.RAST_MODE, bits | rm.MODE_SHADE | rm.MODE_DEPTH_TEST | rm.MODE_DEPTH_WRITE)
            r.clear_depth()
            words = raster.triangle_words((16 * 2, 16 * 20, z), (16 * 12, 16 * 20, z), (16 * 2, 16 * 29, z), colors=[(0, 0, 255)] * 3,
                                          fpga_setup=bool(bits & rm.MODE_SETUP))
            r.send(words)
            r.send(raster.triangle_words((16 * 20, 16, z), (16 * 39, 16 * 11, 9), (16 * 18, 16 * 28, 7), colors=colors,
                                         fpga_setup=bool(bits & rm.MODE_SETUP)))
        assert model.read(rm.TRIANGLES) == drawn + 12
        r._sent.pop(raster.RAST_MODE)
        # And lists of both formats after that.
        r.clear_depth()
        for way, x, color in (("pc_setup", 2, 0x8888), ("unindexed", 28, 0xAAAA), ("pc_setup", 15, 0x9999)):
            r.send_as(way)
            r.triangle((x, 2, 1), (x + 10, 2, 1), (x, 11, 1), color=color)

    bench = Bench(dut, stall=0.3, seed=8)
    await bench.start()
    writes = await compare(bench, draw, 0x3000, 40, 30, textures=some_textures(random.Random(1)))
    colours = [data for _addr, data in bench.log]
    assert writes > 1500 and all(colours.count(c) > 30 for c in (0x1111, 0x2222, 0x3333, 0x4444, 0x8888, 0x9999, 0xAAAA))
    assert colours.count(0x5555) == 1                    # in the one row that the surface got for a moment
    assert colours.count(0x6666) == colours.count(0x7777) > 200 and colours.count(0x001F) > 4 * 30

    # A write behind a list waits for edge setup and attribute setup: a few
    # clocks if edge setup rejects the triangle (attribute setup does not
    # run then), about 150 and 28 and the drawing if there is depth only,
    # 6 more for each colour. Reads show `busy`.
    six_pixels = [16 * 2, 16 * 2, 16 * 6, 16 * 2, 16 * 2, 16 * 6]
    await bench.wait()
    assert await bench.write(rm.MODE, rm.MODE_SETUP) == 0
    for word in nothing[2] + [0] * 3:
        assert await bench.write(rm.PARAM, word) == 0
    assert await bench.read(rm.CTRL) == 1 and await bench.read(rm.PARAM) == 0
    waited = await bench.write(rm.COLOR, 0xAAAA)
    assert 2 <= waited <= 12, waited
    assert await bench.read(rm.CTRL) == 0
    waits = []
    for mode, more in ((rm.MODE_SETUP, 0), (rm.MODE_SETUP | rm.MODE_SHADE, 6)):
        assert await bench.write(rm.MODE, mode) == 0
        before = len(bench.log)
        for word in six_pixels + [0] * (3 + more):
            assert await bench.write(rm.PARAM, word) == 0
        assert await bench.read(rm.CTRL) == 1
        waits.append(await bench.write(rm.COLOR, 0xBBBB))
        await bench.wait()
        assert len(bench.log) - before == 6 and not bench.errors
    dut._log.info(f"a write behind a triangle of six pixels sent in the unindexed format waited {waits[0]} clocks, "
                  f"with colour {waits[1]}")
    # (The memory here answers late now and then: the drawing's clocks are not the same twice.)
    assert 148 + 28 < waits[0] < 148 + 28 + 120 and abs(waits[1] - waits[0] - 3 * 6) < 20, waits

    # A reset in the middle of either setup: not busy after it, the bit is
    # off again, and the next list is taken and drawn.
    for after in (1, 20, 50, 100, 115, 125, 140, 155):       # (the setups are about 160 clocks here: edge setup 111, as below)
        assert await bench.write(rm.MODE, rm.MODE_SETUP | rm.MODE_SHADE) == 0
        for word in six_pixels + [0] * 9:
            assert await bench.write(rm.PARAM, word) == 0
        await ClockCycles(dut.clk, after)
        await FallingEdge(dut.clk)
        assert int(dut.busy.value)
        dut.rst.value = 1
        await ClockCycles(dut.clk, 2)
        await FallingEdge(dut.clk)
        dut.rst.value = 0
        for _ in range(2**CACHE_SETS + 20):          # (after a reset the texture cache empties itself: busy for that long)
            await FallingEdge(dut.clk)
        assert not int(dut.busy.value), f"still busy after a reset {after} clocks into the setups"
        assert await bench.read(rm.MODE) == rm.MODE_DEPTH_TEST | rm.MODE_DEPTH_WRITE and await bench.read(rm.PARAM) == 0
        for addr, value in ((rm.DST_BASE, 0x3000), (rm.DST_SIZE, 30 << 16 | 40), (rm.MODE, rm.MODE_SETUP), (rm.COLOR, 0xCCCC)):
            assert await bench.write(addr, value) == 0
        before = len(bench.log)
        for word in six_pixels + [0] * 3:
            assert await bench.write(rm.PARAM, word) == 0
        await bench.wait()
        assert [data for _addr, data in bench.log[before:]] == [0xCCCC] * 6 and not bench.errors


@cocotb.test(skip=not INDEXED)
async def lists_with_two_textures(dut):
    """The whole parameter list, all 80 places, against the model's after
    every triangle: sent in every format or made of three vertices in the
    vertex buffer, in every mode, with two textures and with one; the place
    of the next word after every word of a list, and of a vertex, also when
    the mode changes within one. The scissor rectangle is empty: this is about
    the lists, and with nothing to draw there can be many. Then how much
    longer the setup for two takes."""
    rules = [edge.below_d_at_go.off for edge in (dut.u_engine.u_major, dut.u_engine.u_minor)]     # (as in any_parameters)
    for rule in rules:
        rule.value = 1
    bench = Bench(dut, seed=9)
    await bench.start()
    model = rm.RasterModel({}, DEPTH_WORDS, TEX_BITS)
    rng = random.Random(91)
    word = lambda: rng.getrandbits(16)  # noqa: E731
    width, height = 40, 30

    async def write(addr, value):
        await bench.write(addr, value)
        model.write(addr, value)

    async def same_list(what):
        """Wait for the setup, and compare."""
        while int(dut.busy.value):
            await FallingEdge(dut.clk)
        got = int(dut.u_regs.params.value)
        have = [(got >> 16 * place) & 0xFFFF for place in range(rm.PLACES)]
        wrong = [place for place in range(known) if have[place] != model.params[place]]
        assert not wrong, (f"{what}, mode {model.mode:#06x}: places {wrong}\n  hardware {[have[p] for p in wrong]}\n"
                           f"  model    {[model.params[p] for p in wrong]}")

    def positions():
        """Three vertex positions about the surface, mostly top to bottom."""
        about = lambda limit: rng.choice([rng.randint(-99, 16 * limit + 99)] * 3 + [word()]) & 0xFFFF  # noqa: E731
        ys = [about(height) for _ in range(3)]
        if rng.random() < 0.9:
            ys.sort(key=rm.signed16)
        return [part for y in ys for part in (about(width), y)]

    def random_mode(two=None):
        bits = [rm.MODE_SHADE, rm.MODE_TEXTURE, rm.MODE_TEXTURE, rm.MODE_PERSP, rm.MODE_MIP, rm.MODE_SETUP, rm.MODE_VERTEX_ALPHA,
                rm.MODE_PERSP_COLOR]
        mode = sum({bit for bit in bits if rng.random() < 0.6})
        return mode | (rm.MODE_TWO_TEXTURES if (rng.random() < 0.7 if two is None else two) else 0)

    async def send_list(changes=0.0):
        """A list of any words, the first of them as the format wants them;
        `changes`: how often the mode changes before a word."""
        head = positions() if model.mode & rm.MODE_SETUP else [word(), rng.randrange(height), rng.randrange(9), rng.randrange(9)]
        sent = 0
        while True:
            if rng.random() < changes:
                await write(rm.MODE, random_mode())
            await write(rm.PARAM, head[sent] if sent < len(head) else word())
            sent += 1
            place = model.read(rm.PARAM)
            assert await bench.read(rm.PARAM) == place, f"after {sent} words, mode {model.mode:#06x}"
            if place == 0:
                return sent

    async def load_vertex(number, changes=0.0):
        await write(rm.VTX_ADDR, number)
        about = positions()[:2]
        at = 0
        while True:
            if rng.random() < changes:
                await write(rm.MODE, random_mode())
            await write(rm.VTX_DATA, about[at] if at < 2 else word())
            at = model.vtx_word
            assert await bench.read(rm.VTX_ADDR) == model.read(rm.VTX_ADDR), f"mode {model.mode:#06x}"
            if at == 0:
                return

    # Every place of the list gets a word first (it is in flip-flops
    # without a reset), and every word of the vertices in use.
    await write(rm.DST_SIZE, height << 16 | width)
    await write(rm.SCISSOR_MIN, 0)
    await write(rm.SCISSOR_MAX, 0)
    everything = rm.MODE_SHADE | rm.MODE_TEXTURE | rm.MODE_PERSP | rm.MODE_MIP | rm.MODE_TWO_TEXTURES
    await write(rm.MODE, everything)
    known = rm.PARAMS_TWO
    assert await send_list() == rm.PARAMS_TWO == 74
    await same_list("the first list")
    vertices = [0, 1, 2, 3, 128, 254, 255]
    for number in vertices:
        await load_vertex(number)
    # (Alpha's six are never sent: a triangle that has alpha fills them.)
    await write(rm.MODE, rm.MODE_SETUP | rm.MODE_SHADE | rm.MODE_VERTEX_ALPHA)
    before = model.read(rm.TRIANGLES)
    while model.read(rm.TRIANGLES) == before:
        await send_list()
    known = rm.PLACES
    await same_list("the first with alpha")

    seen = collections.Counter()
    for n in range(700):
        await write(rm.MODE, random_mode())
        await write(rm.TEX_LOD, rng.choice([0, word()]))
        changes = 0.04 if rng.random() < 0.3 else 0.0
        mode = model.mode
        if rng.random() < 0.5:
            sent = await send_list(changes)
            assert changes or sent == rm.list_length(mode)
            what = "a list"
        else:
            if rng.random() < 0.5:
                await load_vertex(rng.choice(vertices), changes)
            if rng.random() < 0.3:
                await write(rm.MODE, random_mode())
            mode, before = model.mode, model.indexed_count
            await write(rm.PRIM, rng.randrange(16))
            while model.indexed_count == before:
                await write(rm.INDEX, rng.choice(vertices))
            what = "an indexed triangle"
        await same_list(f"{n}: {what}")
        seen[what, rm.two_textures_on(mode), bool(mode & rm.MODE_PERSP)] += 1
        assert await bench.read(rm.TRIANGLES) == model.read(rm.TRIANGLES)
    assert len(seen) == 8 and min(seen.values()) > 20, seen
    assert model.rejected > 50 and model.culled > 20 and model.read(rm.TRIANGLES) > 300, (model.rejected, model.culled)
    assert not bench.log and not bench.reads and not bench.errors

    # The setup's clocks for one triangle, with one texture and with two: 12
    # more in primitive assembly, or 36 in perspective, and 12 in attribute setup.
    for number, (x, y) in enumerate([(16, 16), (300, 40), (90, 400)]):
        await write(rm.VTX_ADDR, number)
        await write(rm.MODE, everything)
        for value in (x, y, 5, 0, 0, *[word() for _ in range(4)], 0, 0x0400, *[word() for _ in range(4)]):
            await write(rm.VTX_DATA, value)
    await write(rm.PRIM, 0)
    for persp, more in ((0, 24), (rm.MODE_PERSP, 48)):
        waits = []
        for two in (0, rm.MODE_TWO_TEXTURES):
            await write(rm.MODE, rm.MODE_TEXTURE | persp | two)
            before = model.read(rm.TRIANGLES)
            for number in range(3):
                await write(rm.INDEX, number)
            waits.append(await bench.write(rm.COLOR, 0))
            await same_list("timed")
            assert await bench.read(rm.TRIANGLES) == model.read(rm.TRIANGLES) == before + 1
        dut._log.info(f"an indexed triangle{' in perspective' if persp else ''} with nothing to draw: {waits[0]} clocks with one texture, "
                      f"{waits[1]} with two")
        assert waits[1] - waits[0] == more, waits
    # And with vertex alpha: 6 in attribute setup, none in primitive assembly.
    waits = []
    for alpha in (0, rm.MODE_VERTEX_ALPHA):
        await write(rm.MODE, rm.MODE_SHADE | alpha)
        for number in range(3):
            await write(rm.INDEX, number)
        waits.append(await bench.write(rm.COLOR, 0))
        await same_list("timed, colours")
    assert waits[1] - waits[0] == 6, waits
    for rule in rules:
        rule.value = 0


@cocotb.test()
async def indexed_triangles(dut):
    """Vertices loaded into the vertex buffer and drawn by their indices
    (whichever submission format the rest of this file sends its triangles
    in): a grid whose vertices are loaded once, as strips, as a list and as
    fans; with colours, with a texture, in perspective with mip levels; triangles culled by their winding;
    primitive restarts; rejected triangles; vertices of any words drawn in
    any mode; and lists of the other formats in between. Then how long
    writes wait, and a reset in the middle."""
    across, down = 5, 4
    at = lambda i, j: j * (across + 1) + i  # noqa: E731
    squares = [(i, j) for j in range(down) for i in range(across)]
    as_list = [k for i, j in squares for k in (at(i, j), at(i + 1, j), at(i, j + 1), at(i + 1, j), at(i + 1, j + 1), at(i, j + 1))]
    strips = [[at(i, j + k) for i in range(across + 1) for k in (0, 1)] for j in range(down)]
    fans = [[at(i, j), at(i + 1, j), at(i + 1, j + 1), at(i, j + 1)] for i, j in squares]

    def draw(r, rng):
        r.clear_depth()
        r.texture(TEX_A, 16)
        model = r.link.model
        points = [(i * r.width / across + rng.uniform(-2, 2), j * r.height / down + rng.uniform(-2, 2), rng.randrange(65536))
                  for j in range(down + 1) for i in range(across + 1)]
        colors = [tuple(rng.randrange(256) for _ in range(3)) for _ in points]
        faded = [(*colour, 37 * k % 256) for k, colour in enumerate(colors)]
        uvs = [(rng.uniform(-40, 80), rng.uniform(-40, 80)) for _ in points]
        ws = [rng.uniform(3, 40) for _ in points]
        count = 2 * across * down

        def all_topologies(first, **more):
            """The grid three times over: strips, a list, fans."""
            drawn = 0
            for strip in strips:
                drawn += r.draw_indexed([first + k for k in strip], "strip", **more)
            drawn += r.draw_indexed([first + k for k in as_list], "list", **more)
            for fan in fans:
                drawn += r.draw_indexed([first + k for k in fan], "fan", **more)
            assert drawn == 3 * count
            return drawn

        # Depth only, one colour; with colours; with a texture; in perspective; with mip levels.
        before = model.read(rm.TRIANGLES)
        r.load_vertices(0, points)
        all_topologies(0, color=0x1234)
        r.load_vertices(40, points, colors)
        all_topologies(40)
        r.load_vertices(230, points, colors, uvs)                         # (the indices wrap past 255)
        all_topologies(230)
        r.near_plane(2)
        r.load_vertices(100, points, colors, uvs, ws)
        all_topologies(100)
        r.texture(TEX_A, 16, levels=True)
        r.trilinear(True)
        all_topologies(100)
        r.mip(bias=-0.75)
        all_topologies(100)
        r.mip(level=1.5)
        all_topologies(100)
        r.mip()
        r.load_vertices(140, points, uvs=uvs)
        all_topologies(140)                                           # and without perspective
        r.trilinear(False)
        r.texture(TEX_A, 16)
        assert model.read(rm.TRIANGLES) == before + 8 * 3 * count and model.culled == 0

        # With an alpha at each vertex, seen through the alpha test; and vertices of both kinds.
        r.load_vertices(40, points, faded)
        r.load_vertices(140, points, colors)
        r.alpha_test("gequal", 100)
        r.clear_depth()
        all_topologies(40)
        assert r._mode & raster.MODE_VERTEX_ALPHA
        r.draw_indexed([40, 141, 46])
        assert not r._mode & raster.MODE_VERTEX_ALPHA
        r.alpha_test(False)
        r.load_vertices(140, points, uvs=uvs)
        r.clear_depth()
        before += 3 * count + 1

        # Back-face culling by winding: the list's triangles and the fans
        # are clockwise, the strips counter-clockwise.
        r.clear_depth()
        before = model.read(rm.TRIANGLES)
        all_topologies(40, cull="cw")
        assert (model.read(rm.TRIANGLES) - before, model.culled) == (count, 2 * count)
        r.clear_depth()
        all_topologies(40, cull="ccw")
        assert (model.read(rm.TRIANGLES) - before, model.culled) == (3 * count, 3 * count)

        # Indices that make no triangle, restarted by RAST_PRIM and by bit 15; and the registers read back.
        before = model.read(rm.TRIANGLES)
        r.link.write(raster.RAST_PRIM, 0)                        # (a fan was the last: it would go on)
        r.link.write(raster.RAST_INDEX, 41)
        r.link.write(raster.RAST_INDEX, 47)
        r.link.write(raster.RAST_PRIM, 0)
        for number in (40, 41, 46, 42 | raster.INDEX_RESTART, 43):
            r.link.write(raster.RAST_INDEX, number)
        r.link.write(raster.RAST_VTX_ADDR, 77)
        for number in (0x7F00 | 49, 40, 41, 46):                 # (the upper half of an index word is not looked at, but for bit 15)
            r.link.write(raster.RAST_INDEX, number)
        r._sent.pop(raster.RAST_PRIM, None)
        r._vtx_addr = None
        assert model.read(rm.TRIANGLES) == before + 3 and model.read(rm.VTX_ADDR) == 77 and model.read(rm.PRIM) == 0

        # Rejected: three vertices on a line, and a triangle below the surface.
        nothing = model.rejected
        r.load_vertices(200, [(1, 1, 5), (11, 11, 5), (21, 21, 5), (5, r.height + 1, 5), (15, r.height + 9, 5), (9, r.height + 20, 5)])
        r.draw_indexed([200, 201, 202, 203, 204, 205])
        assert model.rejected == nothing + 2 and model.read(rm.TRIANGLES) == before + 3

        # Vertices of any words, drawn in any mode, any topology, any indices.
        r.clear_depth()
        word = lambda: rng.getrandbits(16)  # noqa: E731
        about = lambda limit: rng.choice([rng.randint(-99, 16 * limit + 99), rng.randint(-99, 16 * limit + 99), word()]) & 0xFFFF  # noqa: E731
        for number in range(16):
            r.link.write(raster.RAST_VTX_ADDR, number)
            r._set_mode((raster.MODE_SHADE, raster.MODE_TEXTURE, raster.MODE_PERSP), (True, True, True))
            words = [about(r.width), about(r.height)] + [word() for _ in range(7)]
            w = rng.getrandbits(rng.randint(1, 32))
            r._block(raster.RAST_VTX_DATA, words + [w & 0xFFFF, w >> 16])
        for _ in range(60):
            shade, texture, persp, mip = (rng.random() < 0.5 for _ in range(4))
            r._set(raster.RAST_TEX_LOD, rng.choice([0, rng.getrandbits(32)]))
            r._set_mode((raster.MODE_SHADE, raster.MODE_TEXTURE, raster.MODE_PERSP, raster.MODE_MIP, raster.MODE_FILTER),
                        (shade, texture, persp, mip, rng.random() < 0.5))
            if rng.random() < 0.3:
                r.texture(TEX_A, rng.choice(TEXTURE_SIZES[TEX_A]), levels=rng.random() < 0.6)
            r.link.write(raster.RAST_COLOR, word())
            kind = rng.randrange(16)
            r.link.write(raster.RAST_PRIM, kind)
            seen = 0
            for _ in range(rng.randint(3, 12)):
                number = rng.randrange(16) | rng.getrandbits(7) << 8 | (rng.random() < 0.15) << 15
                r.link.write(raster.RAST_INDEX, number)
                seen = (0 if number & raster.INDEX_RESTART else seen) + 1
                if seen == 3:                                     # a triangle
                    seen = 2 if kind & 3 in (1, 2) else 0
        r._sent.clear()                                           # (what the library believes is sent no longer holds)
        r._set(raster.RAST_MODE, r._mode)
        r.mip()
        r._vtx_addr = None

        # And lists of the other formats afterwards, and indexed again.
        r._set_mode((raster.MODE_SHADE, raster.MODE_TEXTURE, raster.MODE_PERSP, raster.MODE_MIP), (False,) * 4)
        r.depth(test=False)
        for way, colour in (("pc_setup", 0x8888), ("unindexed", 0xAAAA), ("indexed", 0xBBBB)):
            r.send_as(way)
            r.triangle((2, 2, 1), (38, 2, 1), (2, 28, 1), color=colour)
        # An indexed triangle is set up from its vertices whatever mode bit
        # 11 says; and a list that was begun is at its first word again
        # afterwards.
        r.send_as("pc_setup")
        r.load_vertices(60, [(2, 2, 1), (38, 2, 1), (2, 28, 1)])
        r.link.write(raster.RAST_PARAM, 0x1111)
        r.link.write(raster.RAST_PARAM, 0x2222)
        assert model.read(rm.PARAM) == 2 and not model.read(rm.MODE) & rm.MODE_SETUP
        r.draw_indexed([60, 61, 62], color=0xCCCC)
        assert model.read(rm.PARAM) == 0
        r.triangle((38, 28, 1), (38, 2, 1), (2, 28, 1), color=0xEEEE)
        # Back-face culling is for indexed triangles: a list is drawn whatever its winding.
        before = model.read(rm.TRIANGLES)
        for kind in (rm.PRIM_CULL, rm.PRIM_CULL | rm.PRIM_CULL_CCW):
            r.link.write(raster.RAST_PRIM, kind)
            for way in ("pc_setup", "unindexed"):
                r.send_as(way)
                r.triangle((2, 2, 1), (38, 2, 1), (2, 28, 1), color=0xFFFF)
                r.triangle((2, 2, 1), (2, 28, 1), (38, 2, 1), color=0xFFFF)
        r._sent.pop(raster.RAST_PRIM, None)
        assert model.read(rm.TRIANGLES) == before + 8
        # The same with mip levels, where a list has its triangle LOD.
        r.send_as("pc_setup")
        r.texture(TEX_A, 16, levels=True)
        verts = [(2, 2, 1), (38, 2, 1), (2, 28, 1), (38, 28, 1)]
        uvs = [(0, 0), (16, 0), (0, 16), (16, 16)]
        r.load_vertices(64, verts, uvs=uvs)
        r.triangle(*verts[:3], uvs=uvs[:3])
        r.link.write(raster.RAST_PARAM, 0x3333)
        before = model.read(rm.TRIANGLES)
        assert r.draw_indexed([64, 65, 66]) == 1 and model.read(rm.PARAM) == 0 and model.read(rm.TRIANGLES) == before + 1
        r.triangle(*verts[1:], uvs=uvs[1:])
        assert r.draw_indexed([65, 67, 66]) == 1 and model.read(rm.TRIANGLES) == before + 3
        r.texture(TEX_A, 16)
        r.depth()

    bench = Bench(dut, stall=0.3, seed=9)
    await bench.start()
    writes = await compare(bench, draw, 0x3000, 40, 30, textures=some_textures(random.Random(1)))
    colours = [data for _addr, data in bench.log]
    assert writes > 8000 and all(colours.count(c) > 100 for c in (0x1234, 0x8888, 0xAAAA, 0xBBBB, 0xCCCC, 0xEEEE))

    # The registers: what is kept of a write, and after a reset.
    await bench.wait()
    for value in (0, 1, 6, 0xF, 0xFFFFFFF5):
        assert await bench.write(rm.PRIM, value) == 0
        assert await bench.read(rm.PRIM) == value & 0xF
    assert await bench.write(rm.PRIM, 0) == 0
    assert await bench.write(rm.MODE, rm.MODE_SHADE | rm.MODE_TEXTURE | rm.MODE_PERSP) == 0
    assert await bench.write(rm.VTX_ADDR, 0x3FE) == 0                # eight bits of it: 254
    for number in (254, 255, 0):
        for place in range(11):
            assert await bench.read(rm.VTX_ADDR) == place << 8 | number
            assert await bench.write(rm.VTX_DATA, 0) == 0
    assert await bench.read(rm.VTX_ADDR) == 1
    assert await bench.read(rm.VTX_DATA) == 0 and await bench.read(rm.INDEX) == 0     # nothing to read there
    # The words a vertex has in each mode; and a word after a mode's last
    # (the mode changed in the middle of a vertex) ends the vertex too.
    for mode, places in ((0, [0, 1, 2]), (rm.MODE_SHADE, [0, 1, 2, 3, 4]), (rm.MODE_TEXTURE, [0, 1, 2, 5, 6, 7, 8]),
                         (rm.MODE_PERSP, [0, 1, 2]), (rm.MODE_SHADE | rm.MODE_PERSP, [0, 1, 2, 3, 4]),
                         (rm.MODE_SHADE | rm.MODE_TEXTURE, list(range(9))), (rm.MODE_TEXTURE | rm.MODE_PERSP, [0, 1, 2, 5, 6, 7, 8, 9, 10])):
        assert await bench.write(rm.MODE, mode) == 0
        assert await bench.write(rm.VTX_ADDR, 7) == 0
        for place in places:
            assert await bench.read(rm.VTX_ADDR) == place << 8 | 7, f"mode {mode:#x}"
            assert await bench.write(rm.VTX_DATA, 0) == 0
        assert await bench.read(rm.VTX_ADDR) == 8, f"mode {mode:#x}"
    for there, mode in ((6, 0), (9, rm.MODE_SHADE), (10, rm.MODE_SHADE | rm.MODE_TEXTURE), (3, 0), (4, 0)):
        assert await bench.write(rm.MODE, rm.MODE_SHADE | rm.MODE_TEXTURE | rm.MODE_PERSP) == 0
        assert await bench.write(rm.VTX_ADDR, 30) == 0
        for _ in range(there):
            assert await bench.write(rm.VTX_DATA, 0) == 0
        assert await bench.write(rm.MODE, mode) == 0
        assert await bench.read(rm.VTX_ADDR) == there << 8 | 30
        assert await bench.write(rm.VTX_DATA, 0) == 0
        assert await bench.read(rm.VTX_ADDR) == 31

    # A write behind the index that completes a triangle waits for
    # primitive assembly, edge setup, attribute setup and the drawing: 25
    # clocks more than behind the same triangle sent as a list of three
    # vertices. A vertex's word waits like any other write. Behind a
    # triangle that is rejected, or one that is culled: primitive assembly
    # and the first clocks of edge setup only: until the direction's sum is
    # there, which says that this rejected one's vertices are on one line,
    # and for the culled one its winding. The two wait the same.
    async def verts(first, xys, mode=0):
        assert await bench.write(rm.MODE, mode) == 0
        assert await bench.write(rm.VTX_ADDR, first) == 0
        for x, y in xys:
            for word in (16 * x, 16 * y, 0) + ((0, 0) if mode & rm.MODE_SHADE else ()):
                assert await bench.write(rm.VTX_DATA, word) == 0

    six_pixels = [(2, 2), (6, 2), (2, 6)]
    waits = {}
    for name, mode, kind, xys, pixels in (("depth only", 0, 0, six_pixels, 6), ("with colours", rm.MODE_SHADE, 0, six_pixels, 6),
                                          ("rejected", 0, 0, [(1, 1), (2, 2), (3, 3)], 0),
                                          ("culled", 0, rm.PRIM_CULL, six_pixels, 0),
                                          ("the other winding culled", 0, rm.PRIM_CULL | rm.PRIM_CULL_CCW, six_pixels, 6)):
        await verts(9, xys, mode)
        assert await bench.write(rm.PRIM, kind) == 0
        before = len(bench.log)
        for number in (9, 10):
            assert await bench.write(rm.INDEX, number) == 0
            await ClockCycles(dut.clk, 3)                             # (busy for two clocks after any index)
            await FallingEdge(dut.clk)
            assert await bench.read(rm.CTRL) == 0                     # two indices are no triangle
        assert await bench.write(rm.INDEX, 11) == 0
        assert await bench.read(rm.CTRL) == 1
        # A vertex's word waits for primitive assembly, which reads the vertices; the state for everything.
        assembly = await bench.write(rm.VTX_DATA, 0x55)
        assert 20 <= assembly <= 25 + 6 * bool(mode & rm.MODE_SHADE), assembly
        assert await bench.read(rm.VTX_ADDR) == 1 << 8 | 12
        waits[name] = assembly + 2 + await bench.write(rm.COLOR, 0xCCCC)
        await bench.wait()
        assert len(bench.log) - before == pixels and not bench.errors, name
    dut._log.info(f"a write behind a triangle of six pixels drawn indexed waited: {waits}")
    assert 148 + 28 + 25 < waits["depth only"] < 148 + 28 + 25 + 120
    assert abs(waits["with colours"] - waits["depth only"] - 3 * 6 - 6) < 20
    # (The edge setup of this triangle is 111 clocks: it has a flat side, so one edge has no rows.)
    assert 25 <= waits["rejected"] <= 25 + 12 and waits["culled"] == waits["rejected"]
    assert abs(waits["the other winding culled"] - waits["depth only"]) < 20

    # A reset in the middle of primitive assembly, of either setup or of
    # the drawing: not busy after it, the registers are 0 again, the
    # vertices are still there (a memory is not cleared), and the next
    # triangle is taken and drawn.
    # After it a shaded triangle sent as a list of three vertices is set up
    # from that list.
    mem, _model, link, r = setup(40, 30, 0x3000)
    r.send_as("unindexed")
    r.depth(test=False)
    r.triangle((20, 3, 1), (33, 9, 1), (22, 14, 1), colors=[(255, 0, 0), (0, 255, 0), (0, 0, 255)])
    a_list, its_writes = list(link.sent), list(mem.log)
    assert len(its_writes) > 40
    await verts(24, [(2, 2), (12, 2), (2, 4)])                      # nine pixels: not the six of the other
    for after in (1, 5, 12, 22, 24, 30, 60, 100, 140, 150, 165, 180):       # (busy for about 200 clocks here)
        await verts(20, six_pixels, rm.MODE_SHADE)
        assert await bench.write(rm.VTX_DATA, 0) == 0                   # and the first word of vertex 23
        assert await bench.write(rm.TEX_LOD, 0x1FFF) == 0
        assert await bench.write(rm.PRIM, rm.PRIM_STRIP | rm.PRIM_CULL | rm.PRIM_CULL_CCW) == 0
        for number in (20, 21, 22):
            assert await bench.write(rm.INDEX, number) <= 2            # (an index is two busy clocks)
        await ClockCycles(dut.clk, after)
        await FallingEdge(dut.clk)
        assert int(dut.busy.value)
        dut.rst.value = 1
        await ClockCycles(dut.clk, 2)
        await FallingEdge(dut.clk)
        dut.rst.value = 0
        for _ in range(2**CACHE_SETS + 20):          # (after a reset the texture cache empties itself: busy for that long)
            await FallingEdge(dut.clk)
        assert not int(dut.busy.value), f"still busy after a reset {after} clocks in"
        assert await bench.read(rm.PRIM) == await bench.read(rm.TEX_LOD) == 0 and await bench.read(rm.VTX_ADDR) == 0 and await bench.read(rm.PARAM) == 0
        before = len(bench.log)
        for addr, value in a_list:
            await bench.write(addr, value)
        await bench.wait()
        assert bench.log[before:] == its_writes, f"a list of three vertices after a reset {after} clocks in"
        for addr, value in ((rm.DST_BASE, 0x3000), (rm.DST_SIZE, 30 << 16 | 40), (rm.MODE, 0), (rm.COLOR, 0xDDDD)):
            assert await bench.write(addr, value) == 0
        before = len(bench.log)
        # (A strip was begun before the reset, with two indices still held: they are forgotten.)
        for number in (25, 26, 24):
            assert await bench.write(rm.INDEX, number) <= 2
        await bench.wait()
        assert [data for _addr, data in bench.log[before:]] == [0xDDDD] * 9 and not bench.errors


@cocotb.test()
@cocotb.parametrize(stall=[0.0, 0.3, 0.8])
async def blended(dut, stall):
    """Triangles blended with what is in the memory: a picture that is there
    beforehand, and the triangles drawn before. Over it and added to it,
    all of the pixel, none of it and shares in between; plain, shaded,
    textured (so that the cache's reads and the blending's meet), in fog,
    dithered, behind and in front of each other; with triangles that are
    not blended in between. Every read for the blending is the model's, in
    the pixels' order: a pixel that fails the depth test reads nothing."""
    def draw(r, rng):
        r.clear_depth()
        r.fog(False, rng.getrandbits(16), [4 * n for n in range(64)])
        r.texture(TEX_A, 16, filter=True, levels=True)
        textures = textures_for(r)
        for n in range(45):
            if n % 5 == 0:
                r.blend(rng.random() < 0.85, rng.choice([255, 0, 128, 127, 1, 254, rng.randrange(256)]),
                        mode=rng.choice(raster.BLEND_MODES) if rng.random() < 0.6 else "over")
            if rng.random() < 0.2:
                r.depth(test=rng.random() < 0.6, write=rng.random() < 0.5)
            if rng.random() < 0.2:
                r.dither(rng.random() < 0.5)
            if rng.random() < 0.15:
                r.fog(rng.random() < 0.5)
            if rng.random() < 0.15:
                at = rng.choice(textures)
                r.texture(at, rng.choice(TEXTURE_SIZES[at]), filter=rng.random() < 0.5, levels=rng.random() < 0.7,
                          format=rng.choice(raster.TEX_FORMATS))
            if rng.random() < 0.05:
                r.textures_changed()
            tri = random_triangle(rng, r.width, r.height)
            kind = rng.random()
            if kind < 0.3:
                r.triangle(*tri, color=rng.getrandbits(16))
            elif kind < 0.55:
                r.triangle(*tri, colors=random_colours(rng))
            else:
                spread = rng.choice([8, 60, 400])
                r.triangle(*tri, uvs=[(rng.uniform(-spread, spread), rng.uniform(-spread, spread)) for _ in range(3)],
                           colors=random_colours(rng), ws=[rng.uniform(1, 6) for _ in range(3)])

    bench = Bench(dut, stall=stall, seed=12)
    await bench.start()
    blended_pixels = 0
    for seed, (base, width, height) in enumerate(SURFACES):
        rng = random.Random(100 + seed)
        there = {base + n: rng.choice([0, 0xFFFF, rng.getrandbits(16)]) for n in range(width * height)}
        writes = await compare(bench, draw, base, width, height, seed=50 + seed,
                               textures=some_textures(random.Random(seed)), words=there)
        assert writes > 2000
        blended_pixels += bench.blended
    assert blended_pixels > 4000


@cocotb.test()
async def alpha_compare_functions(dut):
    """Each alpha compare function against the reference value 100:
    triangles whose pixels have alpha 99, 100 and 101 (the constant alpha:
    no texture). Which of the three are drawn is said here, not asked of
    the model."""
    passes = {"never": "", "less": "l", "equal": "e", "lequal": "le",
              "greater": "g", "notequal": "lg", "gequal": "eg", "always": "leg"}
    assert tuple(passes) == raster.DEPTH_FUNCS

    def draw(r, rng):
        r.depth(test=False, write=False)
        for n, func in enumerate(raster.DEPTH_FUNCS):
            r.alpha_test(func, 100)
            for k, alpha in enumerate((99, 100, 101)):
                r.blend(False, alpha)
                r.triangle((0, 0, 0), (12, 0, 0), (0, 12, 0), color=4 * n + k)

    bench = Bench(dut, stall=0.2, seed=6)
    await bench.start()
    expected = {4 * n + "leg".index(name) for n, drawn in enumerate(passes.values()) for name in drawn}
    assert await compare(bench, draw, 0x700, 16, 16) == 66 * len(expected)      # 66 pixels each
    assert collections.Counter(data for _addr, data in bench.log) == dict.fromkeys(expected, 66) and len(expected) == 12


@cocotb.test()
async def cut_out(dut):
    """A texture with alpha and the alpha test: an 8 x 8 texture whose left
    half is opaque red and whose right half is transparent green, in each
    of the two formats that have alpha. Where it is transparent nothing is
    written, no depth either: the blue triangle drawn behind it afterwards
    shows there and nowhere else. Said here, not asked of the model. Then
    blended by the texture's alpha, without the test: the opaque half
    replaces what is there and the transparent half is read, and written
    back as it was."""
    red, blue = 0xF800, 0x001F
    pictures = {name: [[getattr(raster, name)(255, 0, 0) if x < 4 else getattr(raster, name)(0, 255, 0, 0) for x in range(8)]
                       for _ in range(8)] for name in ("argb1555", "argb4444")}
    textures = {TEX_A: [pictures["argb1555"]], TEX_B: [pictures["argb4444"]]}
    row = lambda left, right: [left] * 4 + [right] * 4  # noqa: E731

    for name, at in (("argb1555", TEX_A), ("argb4444", TEX_B)):
        def draw(r, rng):
            r.clear_depth()
            r.texture(at, 8, filter=False, format=name)
            r.alpha_test()                                 # at least 128
            quad(r, 0, 0, 8, 8, 0, 0, 8, 8)                # (at depth 0)
            r.triangle((0, 0, 9), (8, 0, 9), (0, 8, 9), color=blue)         # behind it, the same square
            r.triangle((8, 0, 9), (8, 8, 9), (0, 8, 9), color=blue)
            r.depth(test=False, write=False)
            r.alpha_test(False)
            r.blend(True)
            quad(r, 0, 8, 8, 16, 0, 0, 8, 8)               # below it, blended: over white

        bench = Bench(dut, stall=0.25, seed=7)
        await bench.start()
        base = 0x700
        await compare(bench, draw, base, 8, 16, textures=textures, words={base + 64 + n: 0xFFFF for n in range(64)})
        assert [bench.mem[base + n] for n in range(64)] == row(red, blue) * 8, name
        assert [bench.mem[base + 64 + n] for n in range(64)] == row(red, 0xFFFF) * 8, name
        assert bench.model.counters[rm.PIXELS] == 3 * 64 and bench.model.counters[rm.WRITTEN] == 32 + 32 + 64
        assert sorted(bench.dst_reads) == list(range(base + 64, base + 128))


@cocotb.test()
async def colour_combine(dut):
    """Every colour combine mode with no, one and two textures, these in each
    of their six modes; texture parts from black to white against colours
    from black to white (the texture goes one way across a square, the
    colour the other), with every alpha a texel can have; and what is behind
    it, one after the other: fog, blending, the alpha test, trilinear filtering.
    The mode changes between triangles that follow each other at once."""
    greys = [[a << 12 | x << 8 | (15 - x) << 4 | (x ^ 5) for x in range(16)] for a in range(16)]
    seen = collections.Counter()

    def draw(r, rng):
        r.clear_depth()
        r.depth(test=False, write=False)
        r.dither(False)
        r.fog(False, 0x3A97, [4 * n for n in range(64)])
        ways = [(mode, combine, more) for mode in raster.COLOR_COMBINES for combine in (None, *raster.TEXTURE_COMBINES)
                for more in ("plain", "fog", "blend", "cut out", "trilinear")] + [(mode, "none", "plain") for mode in raster.COLOR_COMBINES]
        rng.shuffle(ways)
        for mode, combine, more in ways:
            r.color_combine(mode, rng.choice([None, True, False]), rng.random() < 0.7)
            if mode == "decal":        # 4 to 7 are all of them decal
                r._set(raster.RAST_COMBINE, r._combine | rng.randrange(4))
            r.fog(more == "fog")
            r.blend(more == "blend", 230)
            r.alpha_test("gequal" if more == "cut out" else "always", 120)
            r.trilinear(more == "trilinear")
            r.texture(TEX_A, 16, filter=more == "trilinear", levels=more == "trilinear", format=rng.choice(("argb4444", "argb4444", "rgb565")))
            r.texture2(None) if combine in (None, "none") else r.texture2(TEX_A, 16, filter=False, combine=combine, format="argb4444")
            low, high = rng.choice([(0, 255), (0, 255), (100, 160), (255, 255), (0, 0), (128, 128)])
            alphas = [rng.randrange(256) for _ in range(4)] if FPGA_SETUP and rng.random() < 0.5 else None
            corners = [(0, 0), (16, 0), (0, 16), (16, 16)]
            colours = [(low, high, low), (low, low, high), (high, low, low), (high, high, high)]
            if alphas:
                colours = [(*colour, alpha) for colour, alpha in zip(colours, alphas)]
            for three in ((0, 1, 2), (1, 3, 2)):
                r.triangle(*[(*corners[n], 30000) for n in three], colors=[colours[n] for n in three],
                           **({} if combine == "none" else {"uvs": [corners[n] for n in three], "uvs2": [corners[n][::-1] for n in three]}))
            seen[mode, combine] += 1

    bench = Bench(dut, seed=16)
    await bench.start()
    assert await compare(bench, draw, 0x1000, 16, 16, textures={TEX_A: [greys, *random_levels(random.Random(2), 16)[1:]]}) > 25000
    assert len(seen) == 40, seen


@cocotb.test(skip=not FPGA_SETUP)
@cocotb.parametrize(stall=[0.0, 0.4])
async def vertex_alpha(dut, stall):
    """An alpha at each vertex, with no, one and two textures in every combine
    mode, any constant alpha, the alpha test, blended in every mode or not;
    triangles without it in between, in every format: also edge parameters and gradients with the
    mode's bit on, which have none. The hardware does what the model does."""
    seen = collections.Counter()

    def draw(r, rng):
        model = r.link.model
        r.clear_depth()
        r.dither(False)
        textures = textures_for(r)
        ways = [(textured, combine) for textured, combine in ((0, None), (1, None), *((2, way) for way in raster.TEXTURE_COMBINES)) for _ in range(9)]
        rng.shuffle(ways)
        for n, (textured, combine) in enumerate(ways):
            at, at2 = rng.choice(textures), rng.choice(textures)
            r.texture(at, rng.choice(TEXTURE_SIZES[at]), filter=rng.random() < 0.5, levels=rng.random() < 0.7,
                      format=rng.choice(raster.TEX_FORMATS))
            if textured == 2:
                r.texture2(at2, rng.choice(TEXTURE_SIZES[at2]), combine=combine, format=rng.choice(raster.TEX_FORMATS),
                           levels=rng.random() < 0.7, trilinear=rng.random() < 0.3)
            else:
                r.texture2(None)
            r.trilinear(rng.random() < 0.3)
            r.depth(test=rng.random() < 0.5, write=rng.random() < 0.5)
            r.alpha_test(rng.choice(("always", "gequal", "less", "greater", "equal")), rng.choice([0, 1, 128, 254, 255, rng.randrange(256)]))
            r.blend(rng.random() < 0.6, rng.choice([255, 255, 254, 128, 1, 0, rng.randrange(256)]), mode=rng.choice(raster.BLEND_MODES))
            r.color_combine(rng.choice(raster.COLOR_COMBINES), rng.choice([None, True, False]), rng.random() < 0.7)
            kind = rng.choice(["alpha"] * 4 + ["none", "colour", "gradients"])
            tri, colours = random_triangle(rng, r.width, r.height), three_colours(rng)
            more = {}
            if textured:
                more["uvs"], more["uvs2"] = ([(rng.uniform(-60, 60), rng.uniform(-60, 60)) for _ in range(3)] for _ in range(2))
                if rng.random() < 0.5:
                    more["ws"] = [rng.uniform(1, 6) for _ in range(3)]
            if kind == "alpha":
                alphas = rng.choice([[255] * 3, [0] * 3, [rng.randrange(256)] * 3, *[[rng.choice([0, 255, rng.randrange(256)]) for _ in range(3)]] * 6])
                more["colors"] = [(*colour, alpha) for colour, alpha in zip(colours, alphas)]
            elif kind != "none":
                more["colors"] = colours
            if kind != "gradients":
                before = model.counters[rm.PIXELS]
                r.triangle(*tri, **more)
                seen[kind, textured] += model.counters[rm.PIXELS] - before
            else:
                words = raster.triangle_words(*[tuple(round(16 * part) if k < 2 else part for k, part in enumerate(vertex)) for vertex in tri],
                                              colors=colours, height=r.height)
                if words:
                    before = model.counters[rm.PIXELS]
                    r._set_mode((raster.MODE_TEXTURE, raster.MODE_TWO_TEXTURES, raster.MODE_SETUP, raster.MODE_SHADE, raster.MODE_VERTEX_ALPHA),
                                (False, False, False, True, True))
                    r.send(words)
                    r.send_as(FORMAT)
                    seen[kind, 0] += model.counters[rm.PIXELS] - before

    bench = Bench(dut, stall=stall, seed=14)
    await bench.start()
    pixels = written = blended_pixels = 0
    for seed, (base, width, height) in enumerate(SURFACES):
        rng = random.Random(300 + seed)
        there = {base + n: rng.choice([0, 0xFFFF, rng.getrandbits(16)]) for n in range(width * height)}
        await compare(bench, draw, base, width, height, seed=70 + seed, textures=some_textures(random.Random(seed)), words=there)
        pixels += bench.model.counters[rm.PIXELS]
        written += bench.model.counters[rm.WRITTEN]
        blended_pixels += bench.blended
    assert all(seen["alpha", textured] > 1000 for textured in range(3)) and seen["gradients", 0] > 300, seen
    assert written > 3000 and pixels - written > 3000 and blended_pixels > 1000, (pixels, written, blended_pixels)


@cocotb.test()
@cocotb.parametrize(stall=[0.0, 0.4])
async def colour_in_perspective(dut, stall):
    """Indexed triangles with their colours in perspective (docs/perspective-colour.md): without
    texture, with one and with two, with and without an alpha, in random states, near and far
    vertices, some so far that a colour is stopped at 255; between triangles with linear colour, in one
    colour, and sent on RAST_PARAM while the mode's bit is on, to which it does nothing. Two
    triangles of a floor too. The hardware does what the model does."""
    seen, stopped = collections.Counter(), []
    divided = rm.perspective_colour

    def watched(c, q):
        """The model's, and it notes where the colour is stopped at 255."""
        if (rm.perspective(c, 0, q)[0] + 128) >> 8 > 255:
            stopped.append(q)
        return divided(c, q)

    def draw(r, rng):
        model = r.link.model
        r.clear_depth()
        textures = textures_for(r)
        ways = [(textured, kind) for textured in (0, 1, 2) for kind in ("alpha", "colour", "linear", "far", "floor", "list", "none")] * 2
        rng.shuffle(ways)
        for textured, kind in ways:
            at, at2 = rng.choice(textures), rng.choice(textures)
            r.texture(at, rng.choice(TEXTURE_SIZES[at]), filter=rng.random() < 0.5, levels=rng.random() < 0.7, format=rng.choice(raster.TEX_FORMATS))
            r.texture2(at2, rng.choice(TEXTURE_SIZES[at2]), combine=rng.choice(raster.TEXTURE_COMBINES), format=rng.choice(raster.TEX_FORMATS),
                       levels=rng.random() < 0.7, trilinear=rng.random() < 0.3)
            r.trilinear(rng.random() < 0.3)
            r.dither(rng.random() < 0.3)
            r.depth(test=rng.random() < 0.3, write=rng.random() < 0.5)
            r.alpha_test(rng.choice(("always", "always", "gequal", "less")), rng.choice([1, 128, 254, rng.randrange(256)]))
            r.blend(rng.random() < 0.3, rng.choice([255, 255, 128, rng.randrange(256)]), mode=rng.choice(raster.BLEND_MODES))
            r.color_combine(rng.choice(raster.COLOR_COMBINES), rng.choice([None, True, False]), rng.random() < 0.7)
            assert r.perspective_color(kind != "linear") == (kind != "linear")
            far = 10 ** rng.uniform(3, 7.5) if kind == "far" else rng.choice([1.0, 2, 8, 300])
            points, colours = list(random_triangle(rng, r.width, r.height)), three_colours(rng)
            ws = [rng.choice([1.0, far, rng.uniform(1, far)]) for _ in range(3)]
            indices = [40, 41, 42]
            if kind == "floor":
                points = [(0, r.height, 99), (r.width, r.height, 99), (r.width * 0.4, 0, 99), (r.width * 0.6, 0, 99)]
                colours, ws, indices = [*colours, [0, 255, 0]], [1, 1, 5, 5], [40, 41, 42, 43]
            if kind == "far":
                colours = [[rng.choice([255, 255, 0]) for _ in range(3)] for _ in range(3)]
                if rng.random() < 0.7:       # an edge down pixel centres with hardly any Q at both ends: there a colour is stopped
                    x = rng.randrange(r.width // 2) + 0.5
                    points, ws = [(x, 0, 9), (x, r.height, 9), (r.width, rng.randrange(r.height), 9)], [far * 10, far * 10, 1.0]
                    colours[0] = colours[1] = [255, 255, 255]
            if kind != "colour" and rng.random() < 0.8:
                colours = [[*colour, rng.choice([0, 255, rng.randrange(256)])] for colour in colours]
            uvs, uvs2 = ([(rng.uniform(-60, 60), rng.uniform(-60, 60)) for _ in points] for _ in range(2))
            before = model.counters[rm.PIXELS]
            if kind == "list":
                words = raster.triangle_words(*[tuple(round(16 * part) if k < 2 else part for k, part in enumerate(vertex)) for vertex in points],
                                              colors=[colour[:3] for colour in colours], uvs=uvs if textured else None, height=r.height,
                                              ws=[1, 2, 3] if textured else None, fpga_setup=FPGA_SETUP)
                if not words:
                    continue
                r._set_mode((raster.MODE_TEXTURE, raster.MODE_TWO_TEXTURES, raster.MODE_SHADE, raster.MODE_VERTEX_ALPHA, raster.MODE_PERSP,
                             raster.MODE_MIP, raster.MODE_PERSP_COLOR), (textured, False, True, False, True, False, True))
                r.send(words)
                assert not model.persp_color
            else:
                r.load_vertices(40, points, colors=colours if kind != "none" else None, uvs=uvs if textured else None,
                                uvs2=uvs2 if textured == 2 else None, ws=ws)
                r.draw_indexed(indices, "strip", color=0x5A5A)
                assert model.persp_color == (kind not in ("linear", "none")) or model.counters[rm.PIXELS] == before
            seen[kind, textured] += model.counters[rm.PIXELS] - before

    bench = Bench(dut, stall=stall, seed=16)
    await bench.start()
    written = 0
    for seed, (base, width, height) in enumerate(SURFACES):
        rng = random.Random(400 + seed)
        there = {base + n: rng.getrandbits(16) for n in range(width * height)}
        rm.perspective_colour = watched
        try:
            written += await compare(bench, draw, base, width, height, seed=90 + seed, textures=some_textures(random.Random(seed)), words=there)
        finally:
            rm.perspective_colour = divided
    assert len(seen) == 21 and min(seen.values()) > 200 and written > 5000, (written, seen)
    dut._log.info(f"colours stopped at 255: {len(stopped)}")
    assert len(stopped) > 10, len(stopped)


@cocotb.test()
async def indexed_whatever_mode_bit_11_says(dut):
    """An indexed triangle goes through triangle setup also with mode bit 11
    off, as a program has it that sends its other triangles as gradients: the second texture is then
    drawn from its own mip level, not from level 0 (DEF-12), and the vertices' alpha counts."""
    levels_seen = set()

    def draw(r, rng):
        model = r.link.model
        points = model.texture_points
        model.texture_points = lambda here, second=False: [
            out := points(here, second), second and levels_seen.update(level for _u, _v, level in out[0])][0]
        r.clear_depth()
        r.depth(test=False, write=False)
        r.send_as("pc_setup")
        r.texture(TEX_A, 16)
        r.texture2(TEX_B, 128, levels=True)
        r.alpha_test("gequal", 90)
        for reach in (20, 100, 300, 700):
            corners = [(0, 0, 9), (r.width, 0, 9), (0, r.height, 9)]
            r.load_vertices(9, corners, colors=[(250, 255, 9, 255), (9, 80, 255, 0), (90, 255, 200, 255)],
                            uvs=[(0, 0), (16, 0), (0, 16)], uvs2=[(0, 0), (reach, 0), (0, reach)])
            assert r.draw_indexed([9, 10, 11]) and not model.mode & rm.MODE_SETUP and model.mode & rm.MODE_VERTEX_ALPHA
            r.triangle(*[(r.width - x, r.height - y, z) for x, y, z in corners], color=0x1234)       # and one as gradients behind it

    bench = Bench(dut, seed=15)
    await bench.start()
    assert await compare(bench, draw, 0x1000, 40, 30, textures=some_textures(random.Random(3))) > 1500
    assert len(levels_seen) >= 3, levels_seen


@cocotb.test()
@cocotb.parametrize(stall=[0.0, 0.4])
async def pixel_alpha(dut, stall):
    """Textures of the three texel formats, with any words in them, drawn
    with any alpha test and any constant alpha, with the depth buffer (a
    pixel that fails the alpha test leaves no depth: what comes later
    shows), filtered and not, from one mip level or two, blended by the
    pixel's alpha or not. The hardware does what the model does, and reads
    for blending what the model reads."""
    def draw(r, rng):
        r.clear_depth()
        r.fog(False, rng.getrandbits(16), [4 * n for n in range(64)])
        textures = textures_for(r)
        for n in range(45):
            if n % 3 == 0:
                at = rng.choice(textures)
                r.texture(at, rng.choice(TEXTURE_SIZES[at]), filter=rng.random() < 0.6, levels=rng.random() < 0.7,
                          format=rng.choice(raster.TEX_FORMATS[1:] * 3 + raster.TEX_FORMATS[:1]))
                r.trilinear(rng.random() < 0.3)
            if n % 4 == 0:
                r.alpha_test(rng.choice(raster.DEPTH_FUNCS + ("gequal", "gequal", "greater", "less")),
                             rng.choice([128, 128, 0, 255, 1, 254, rng.randrange(256)]))
            if n % 5 == 0:
                r.blend(rng.random() < 0.4, rng.choice([255, 255, 255, 128, 0, rng.randrange(256)]),
                        mode=rng.choice(raster.BLEND_MODES) if rng.random() < 0.5 else "over")
            if rng.random() < 0.15:
                r.depth(test=rng.random() < 0.8, write=rng.random() < 0.8)
            if rng.random() < 0.1:
                r.dither(rng.random() < 0.5)
            if rng.random() < 0.1:
                r.fog(rng.random() < 0.5)
            tri = random_triangle(rng, r.width, r.height)
            if rng.random() < 0.15:
                r.triangle(*tri, color=rng.getrandbits(16))        # no texture: the constant alpha alone
            else:
                spread = rng.choice([8, 60, 400])
                r.triangle(*tri, uvs=[(rng.uniform(-spread, spread), rng.uniform(-spread, spread)) for _ in range(3)],
                           colors=random_colours(rng) if rng.random() < 0.5 else None,
                           ws=[rng.uniform(1, 6) for _ in range(3)] if rng.random() < 0.6 else None)

    bench = Bench(dut, stall=stall, seed=13)
    await bench.start()
    pixels = written = blended_pixels = 0
    for seed, (base, width, height) in enumerate(SURFACES):
        rng = random.Random(200 + seed)
        there = {base + n: rng.choice([0, 0xFFFF, rng.getrandbits(16)]) for n in range(width * height)}
        await compare(bench, draw, base, width, height, seed=60 + seed, textures=some_textures(random.Random(seed)), words=there)
        pixels += bench.model.counters[rm.PIXELS]
        written += bench.model.counters[rm.WRITTEN]
        blended_pixels += bench.blended
    assert written > 3000 and pixels - written > 3000 and blended_pixels > 1000, (pixels, written, blended_pixels)


@cocotb.test()
async def depth_compare_functions(dut):
    """Each depth compare function against a depth buffer that holds 1000
    everywhere: a triangle nearer than that, one at that depth and one
    farther, with depth write off. Which of the three are drawn is said
    here, not asked of the model."""
    passes = {"never": "", "less": "n", "equal": "e", "lequal": "ne",
              "greater": "f", "notequal": "nf", "gequal": "ef", "always": "nef"}
    assert tuple(passes) == raster.DEPTH_FUNCS

    def draw(r, rng):
        r.clear_depth(1000)
        for n, func in enumerate(raster.DEPTH_FUNCS):
            r.depth(write=False, func=func)
            for k, z in enumerate((999, 1000, 1001)):
                r.triangle((0, 0, z), (12, 0, z), (0, 12, z), color=4 * n + k)

    bench = Bench(dut, stall=0.2, seed=3)
    await bench.start()
    expected = {4 * n + "nef".index(name) for n, drawn in enumerate(passes.values()) for name in drawn}
    assert await compare(bench, draw, 0x700, 16, 16) == 66 * len(expected)      # 66 pixels each
    assert {data for _addr, data in bench.log} == expected and len(expected) == 12
    assert collections.Counter(data for _addr, data in bench.log) == dict.fromkeys(expected, 66)


@cocotb.test()
async def depth_only_and_clear_value(dut):
    """A depth-only pass writes depths and no pixel; drawing with "equal"
    after it shows where they went. And the depth buffer the other way
    round: cleared to 0, the farther pixel wins."""
    def draw(r, rng):
        r.clear_depth()
        r.depth(only=True)
        r.triangle((0, 0, 500), (12, 0, 500), (0, 12, 500), color=1)       # 66 depths, no pixel
        r.depth(func="equal", only=False)
        r.triangle((0, 0, 500), (64, 0, 500), (0, 64, 500), color=2)       # the whole surface: 66 pixels
        r.depth(write=False, func="always", only=True)
        r.triangle((0, 0, 9), (64, 0, 9), (0, 64, 9), color=3)             # nothing at all
        r.clear_depth(0)
        r.depth(func="greater", only=False)
        r.triangle((0, 0, 300), (12, 0, 300), (0, 12, 300), color=4)       # 66: farther than 0
        r.triangle((0, 0, 200), (12, 0, 200), (0, 12, 200), color=5)       # nearer: none
        r.triangle((0, 0, 400), (12, 0, 400), (0, 12, 400), color=6)       # 66
        r.triangle((0, 0, 0), (12, 0, 0), (0, 12, 0), color=7)             # 0 is farther than nothing

    bench = Bench(dut, stall=0.3, seed=4)
    await bench.start()
    assert await compare(bench, draw, 0x700, 16, 16) == 3 * 66
    assert collections.Counter(data for _addr, data in bench.log) == {2: 66, 4: 66, 6: 66}


@cocotb.test()
@cocotb.parametrize(stall=[0.0, 0.4])
async def depth_state(dut, stall):
    """Triangles over each other with any depth state: the eight compare
    functions, the test and depth write on and off, depth only, and clears
    to any value; flat triangles at a few depths, so that "equal" comes up,
    and sloping ones; some of it in fog, which goes by the pixel's own depth
    whatever the depth buffer holds."""
    depths = [0, 1, 300, 301, 65534, 65535]

    def draw(r, rng):
        r.clear_depth(rng.choice(depths))
        r.fog(False, 0x1234, [4 * n for n in range(64)])
        for n in range(60):
            if rng.random() < 0.5:
                r.depth(test=rng.random() < 0.85, write=rng.random() < 0.7,
                        func=rng.choice(raster.DEPTH_FUNCS), only=rng.random() < 0.15)
            if rng.random() < 0.08:
                r.clear_depth(rng.choice(depths + [rng.randrange(65536)]))
            if rng.random() < 0.2:
                r.fog(rng.random() < 0.5)
            tri = random_triangle(rng, r.width, r.height)
            if rng.random() < 0.7:
                z = rng.choice(depths)
                tri = [(x, y, z) for x, y, _z in tri]
            if rng.random() < 0.5:
                r.triangle(*tri, color=rng.getrandbits(16))
            else:
                r.triangle(*tri, colors=random_colours(rng))

    bench = Bench(dut, stall=stall, seed=6)
    await bench.start()
    for seed, (base, width, height) in enumerate(SURFACES):
        writes = await compare(bench, draw, base, width, height, seed=70 + seed)
        assert writes > 300


@cocotb.test()
@cocotb.parametrize(stall=[0.0, 0.5])
async def hidden_pixels(dut, stall):
    """The depth test comes before the texture. What it stops costs the walk's
    one clock a pixel, however many visits to textures a visible pixel takes,
    and fetches nothing; also where hidden and visible pixels are mixed, and
    with the alpha test, which comes behind the texture and decides whether the depth is
    written. Said here, not asked of the model."""
    def textured(r, z, size=46, **more):
        r.texture(TEX_A, 16, filter=True, levels=True)
        r.trilinear(True)
        r.mip(True, level=0.5, level2=0.5)
        r.texture2(TEX_B, 32, levels=True, trilinear=True)
        for verts in ([(0, 0), (64, 0), (0, size)], [(64, 0), (64, size), (0, size)]):
            r.triangle(*[(*at, z) for at in verts], uvs=verts, uvs2=verts, colors=[(255, 0, 0), (0, 255, 0), (0, 0, 255)], **more)

    bench = Bench(dut, stall=stall, seed=8)
    await bench.start()
    pixels = 64 * 46         # (the depth buffer has 3000 places here)

    async def costs(func, z, before=None):
        """Clocks, pixels written and blocks fetched of the square at the depth z, before a buffer that holds 1000."""
        def draw(r, rng):
            r.clear_depth(1000)
            if before:
                before(r)
            r.depth(func=func)
            r.link.write(raster.RAST_CTRL, 0)
            textured(r, z)
        written = await compare(bench, draw, 0x800, 64, 46, textures=some_textures(random.Random(1)))
        return bench.busy_clocks - 1024, written, len(bench.fetched)

    seen, written, fetched = await costs("less", 999)
    assert written == pixels and fetched > 16
    hidden, written, none = await costs("less", 1001)
    dut._log.info(f"{pixels} pixels with four visits each: {seen} clocks seen, {hidden} hidden, {seen / pixels:.2f} and {hidden / pixels:.2f} a pixel")
    assert (written, none) == (0, 0)
    assert seen > 4 * pixels and hidden < pixels + 2 * (5 * 46 + SET_UP + 200)

    # Every other column hidden, by something nearer: the hidden ones are walked while the others are textured.
    def fence(r):
        for x in range(0, 64, 2):
            r.scissor(x, 0, x + 1, 46)
            r.triangle((0, 0, 10), (200, 0, 10), (0, 200, 10), color=7)
        r.scissor()

    def with_fence(square):
        def draw(r, rng):
            r.clear_depth(1000)
            fence(r)
            r.link.write(raster.RAST_CTRL, 0)
            if square:
                textured(r, 999)
        return draw

    assert await compare(bench, with_fence(False), 0x800, 64, 46) == pixels // 2
    alone = bench.busy_clocks
    assert await compare(bench, with_fence(True), 0x800, 64, 46, textures=some_textures(random.Random(1))) == pixels
    half = bench.busy_clocks - alone
    dut._log.info(f"every other column hidden: {half} clocks, {half / pixels:.2f} a pixel")
    if stall == 0.0:
        assert half < seen - 2 * pixels + 300

    # What the alpha test stops has fetched its texels and leaves the depth as it was: the square behind it is drawn.
    def cut_out(r, rng):
        r.clear_depth(1000)
        r.alpha_test("never")
        textured(r, 500)
        r.alpha_test("always")
        textured(r, 700)
        textured(r, 800)

    assert await compare(bench, cut_out, 0x800, 64, 46, textures=some_textures(random.Random(1))) == pixels
    assert len(bench.fetched) > 16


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
@cocotb.parametrize(stall=[0.0, 0.5], gaps=[0.0, 0.2])
async def overlapped(dut, stall, gaps):
    """Triangles set up while the one before is drawn: large ones and ones of
    a few pixels in any order, so that now the drawing ends first and now the
    setup, over each other; indexed ones and lists, mixed, with no state written in
    between; culled and rejected ones among them. The indexed ones use the
    same few vertices, which are written again as soon as the bus lets them be. What a
    triangle has beside the list (the second texture's triangle LOD, whether there is vertex alpha,
    colour in perspective) is another for the one drawn and the one set up."""
    def draw(r, rng):
        r.clear_depth()
        r.texture(TEX_A, 16, filter=True, levels=True)
        for _ in range(8):
            r.send_as(rng.choice(["pc_setup", "unindexed"]))           # what a list is, that is not indexed
            textured, two, shade = rng.random() < 0.7, rng.random() < 0.5, rng.random() < 0.7
            r.texture2(*((TEX_B, 32) if two else (None,)), **({"levels": True} if two else {}))
            r.perspective_color(rng.random() < 0.5)
            colour, persp, alpha = rng.getrandbits(16), textured and rng.random() < 0.6, rng.random() < 0.5
            mode_is_set = False
            r.alpha_test(*rng.choice([("always", 0), ("gequal", 128)]))        # (what alpha a pixel has shows in this only)
            for _ in range(9):
                reach = rng.choice([1, 2, 5, 60])
                x, y = rng.randrange(-4, r.width), rng.randrange(-4, r.height)
                corners = [(x + rng.uniform(-reach, reach), y + rng.uniform(-reach, reach), rng.randrange(65536)) for _ in range(3)]
                more = {}
                if shade:
                    more["colors"] = [[rng.randrange(256) for _ in range(3)] for _ in range(3)]
                if textured:
                    scale = rng.choice([1, 8, 60])
                    more["uvs"] = [(rng.uniform(0, 16) * scale, rng.uniform(0, 16) * scale) for _ in range(3)]
                if textured and two:
                    more["uvs2"] = [(rng.uniform(0, 32) * scale, rng.uniform(0, 32) * scale) for _ in range(3)]
                if persp:
                    more["ws"] = [rng.uniform(1, 20) for _ in range(3)]
                if rng.random() < 0.65:
                    first = rng.randrange(3)
                    if shade and alpha:
                        more["colors"] = [[*three, rng.randrange(256)] for three in more["colors"]]
                    r.load_vertices(first, corners, **more)
                    r.draw_indexed([first + n for n in rng.sample(range(3), 3)], cull=rng.choice([None, None, "cw", "ccw"]), color=colour)
                    mode_is_set = True
                else:
                    # In the mode that the indexed ones have, with its bits for vertex alpha and colour in perspective, which
                    # do not count for a list (and the library would take them away: a write that waits).
                    set_mode = r._set_mode
                    if mode_is_set:
                        r._set_mode = lambda *_bits: None
                    r.triangle(*corners, color=colour, **more)
                    r._set_mode = set_mode
        # A large list of gradients, which has no alpha, between two indexed triangles that have one, of 0, with the alpha test on: all
        # of the large one is drawn, also while the next one is set up.
        r.send_as("pc_setup")
        r.texture2(None)
        r.depth(test=False)
        r.alpha_test("gequal", 128)
        r.load_vertices(0, [(0, 0, 9), (3, 0, 9), (0, 3, 9)], colors=[(255, 0, 0, 0)] * 3)
        r.draw_indexed([0, 1, 2])
        set_mode, r._set_mode = r._set_mode, lambda *_bits: None
        r.triangle((0, 0, 5), (r.width, 0, 5), (0, r.height, 5), colors=[(1, 2, 250)] * 3)
        r._set_mode = set_mode
        r.draw_indexed([0, 1, 2])

    bench = Bench(dut, stall, seed=61)
    await bench.start()
    overlap = queued = 0
    for seed in range(8):
        await compare(bench, draw, *SURFACES[seed % len(SURFACES)], seed=seed, textures=some_textures(random.Random(seed)), gaps=gaps)
        overlap, queued = overlap + bench.overlap, queued + bench.queued
    dut._log.info(f"a triangle was set up for {overlap} clocks while another was drawn, and was ready and waited for {queued}")
    assert overlap > 5000 and queued > 1000


@cocotb.test()
async def the_next_triangle_is_taken_early(dut):
    """Which writes wait, and for what, while a large triangle is drawn: the
    next one's vertices and indices do not wait for the drawing, a third one's last index
    does, and the state waits for all of them. And a clear is not overtaken."""
    bench = Bench(dut, seed=62)
    await bench.start()
    await bench.write(rm.DST_BASE, 0)
    await bench.write(rm.DST_SIZE, 48 << 16 | 60)
    await bench.write(rm.MODE, rm.MODE_DEPTH_TEST | rm.MODE_DEPTH_WRITE)
    await bench.write(rm.COLOR, 0x1111)

    async def verts(first, depth, *xys):
        waited = await bench.write(rm.VTX_ADDR, first)
        for x, y in xys:
            for word in (16 * x, 16 * y, depth):
                waited += await bench.write(rm.VTX_DATA, word)
        return waited

    async def draw(*numbers):
        return [await bench.write(rm.INDEX, number) for number in numbers]

    large, small = ((0, 0), (60, 0), (0, 48)), ((2, 2), (6, 2), (2, 6))     # 1440 pixels, and 6
    # Clear, and at once a triangle: it is set up meanwhile, and drawn after. (It is as far as what the buffer is
    # cleared to is not: drawn any earlier it would fail or be cleared away, and the small one behind it would show.)
    assert await verts(0, 100, *large) == 0
    assert await bench.write(rm.DEPTH, 1 << 16 | 0x8000) == 0
    assert await bench.write(rm.CTRL, rm.CTRL_CLEAR_DEPTH) == 0
    assert max(await draw(0, 1, 2)) <= 2
    waited = await verts(0, 200, *small)                                    # behind the large one, in its vertices' places
    assert 15 <= waited <= 27, waited                                       # primitive assembly had to read them first
    assert not bench.log and int(dut.clearing.value)
    first = await draw(0, 1, 2)                                             # waits for the setup and then for the clear
    assert 700 < first[0] < 1024 and max(first[1:]) <= 2, first
    assert int(dut.u_engine.working.value) or int(dut.u_regs.start.value) or int(dut.u_regs.start_next.value)
    waited = await verts(3, 50, *small)                                     # before the large one
    assert waited <= 27 and int(dut.u_engine.working.value), waited
    third = await draw(3, 4, 5)
    assert 1000 < third[0] < 2500 and max(third[1:]) <= 2, third            # until the large one is drawn, and the second begun
    assert await bench.read(rm.CTRL) == 1
    waited = await bench.write(rm.COLOR, 0x2222)
    assert waited > 200, waited                                             # the third one's setup and drawing
    assert await bench.read(rm.CTRL) == 0 and await bench.read(rm.TRIANGLES) == 3
    assert len(bench.log) == 1440 + 0 + 6 and {word for _addr, word in bench.log} == {0x1111}, len(bench.log)
    assert not bench.errors, bench.errors[:3]

    # Behind a flush of the texture cache.
    before = len(bench.log)
    assert await verts(0, 10, *small) == 0
    assert await bench.write(rm.CTRL, rm.CTRL_FLUSH_TEX) == 0
    assert max(await draw(0, 1, 2)) <= 2
    await bench.wait()
    assert bench.log[before:] == [(y * 60 + x, 0x2222) for y in range(2, 5) for x in range(2, 7 - y)] and not bench.errors

    # A reset while one triangle is drawn, and a second is ready and waits: neither is there afterwards.
    await verts(0, 5, *large)
    await draw(0, 1, 2)
    await verts(0, 4, *large)
    await draw(0, 1, 2)
    for _ in range(3000):
        await FallingEdge(dut.clk)
        if int(dut.u_regs.waiting.value) and int(dut.u_engine.working.value):
            break
    else:
        raise AssertionError("the second triangle never waited for the first")
    await bench.reset()
    await ClockCycles(dut.clk, 400)
    assert await bench.read(rm.CTRL) == 0 and await bench.read(rm.TRIANGLES) == 0 and not bench.log and not bench.errors


@cocotb.test()
async def speed(dut):
    """With a memory that keeps up: a pixel a clock along a row, drawn or
    not, and a few clocks per row."""
    def clear(r):
        r.clear_depth()
        r.link.write(raster.RAST_CTRL, 0)       # (waits for the clear: it would hide the first triangle's setup)

    def draw(r, rng):
        clear(r)
        r.triangle((0, 0, 500), (64, 0, 500), (0, 46, 500), color=1)
        r.triangle((64, 0, 500), (64, 46, 500), (0, 46, 500), color=1)

    bench = Bench(dut)
    await bench.start()
    pixels = 64 * 46
    assert await compare(bench, draw, 0, 64, 48) == pixels
    clocks = bench.busy_clocks - 1024
    dut._log.info(f"two triangles, {pixels} pixels: {clocks} clocks, {clocks / pixels:.3f} per pixel")
    assert clocks < pixels + 4 * 46 * 6 + SET_UP

    def set_up_of(colours, numbers):
        """The clocks that the first of two triangles' attribute setup takes for
        attributes on top of the depth, where the FPGA works them out: 6
        for each (rtl/rast/rast_attr_setup.sv). The second one's costs
        nothing: it is done while the first is drawn."""
        clocks = 6 * (colours + numbers) if FPGA_SETUP else 0
        if INDEXED:     # and primitive assembly: 6 for the colours, 13 for u and v, 46 for S, T and Q
            clocks += 6 * (colours > 0) + 13 * (numbers > 0) + 46 * (numbers == 3)
        return clocks

    # The same with a colour per vertex and dithering: not a clock more
    # for the drawing.
    def shaded(r, rng):
        clear(r)
        r.dither()
        r.triangle((0, 0, 500), (64, 0, 500), (0, 46, 500), colors=[(255, 0, 0), (0, 255, 0), (0, 0, 255)])
        r.triangle((64, 0, 500), (64, 46, 500), (0, 46, 500), colors=[(0, 255, 0), (255, 255, 0), (0, 0, 255)])

    assert await compare(bench, shaded, 0, 64, 48) == pixels
    assert bench.busy_clocks - 1024 == clocks + set_up_of(3, 0)

    # And with a filtered texture on top: the same, but for fetching the
    # texture's four blocks, each 64 reads and what the memory takes to
    # answer them (2 to 6 clocks here).
    def textured(r, rng, uv=1, levels=False, **more):
        clear(r)
        r.texture(TEX_A, 16, filter=True, levels=levels)
        r.triangle((0, 0, 500), (64, 0, 500), (0, 46, 500), uvs=[(0, 0), (40 * uv, 0), (0, 30 * uv)],
                   colors=[(255, 0, 0), (0, 255, 0), (0, 0, 255)], **({"ws": [9, 9, 2]} if more else {}))
        r.triangle((64, 0, 500), (64, 46, 500), (0, 46, 500), uvs=[(40 * uv, 0), (40 * uv, 30 * uv), (0, 30 * uv)],
                   colors=[(0, 255, 0), (255, 255, 0), (0, 0, 255)], **({"ws": [9, 2, 2]} if more else {}))

    async def fetching(draw, what, twice=False, numbers=2):
        """The clocks that the texture costs, and the blocks fetched.
        `numbers`: S and T, or three with Q."""
        assert await compare(bench, draw, 0, 64, 48, textures=some_textures(random.Random(1))) == pixels * (2 if twice else 1)
        cost = bench.busy_clocks - (1024 + clocks + set_up_of(3, numbers)) * (2 if twice else 1)
        blocks = len(bench.fetched)
        dut._log.info(f"the same {what}: {cost} clocks more, for fetching {blocks} blocks: {cost / blocks:.1f} each")
        # (It can be less than the 64 reads: the walk goes on meanwhile, and
        # what it loses at each row's end anyhow is then not lost again.)
        assert BLOCK // 2 * blocks < cost < (BLOCK + 20) * blocks
        return blocks

    assert await fetching(textured, "textured and filtered") == 4

    # In every colour combine mode: not a clock a pixel more.
    for mode in raster.COLOR_COMBINES[1:]:
        def combined(r, rng, mode=mode):
            r.color_combine(mode)
            textured(r, rng)

        assert await fetching(combined, f"combined as {mode}") == 4

    # Nor has a mix of two textures a clock that their product has not.
    async def two(combine):
        def both(r, rng):
            clear(r)
            r.texture(TEX_A, 16)
            r.texture2(TEX_A, 16, combine=combine)
            for three in (((0, 0), (64, 0), (0, 46)), ((64, 0), (64, 46), (0, 46))):
                r.triangle(*[(*at, 500) for at in three], uvs=three, uvs2=three, colors=[(255, 0, 0), (0, 255, 0), (0, 0, 255)])
        assert await compare(bench, both, 0, 64, 48, textures=some_textures(random.Random(1))) == pixels
        return bench.busy_clocks

    product = await two("modulate")
    for combine in raster.TEXTURE_COMBINES[1:]:
        assert abs(await two(combine) - product) < pixels / 8, combine        # (the memory's answers take 2 to 6 clocks)

    # Drawn twice: the second time costs nothing.
    def twice(r, rng):
        textured(r, rng)
        textured(r, rng)

    assert await fetching(twice, "drawn twice", twice=True) == 4

    # In perspective: the same again. The division is in every pixel's way anyhow.
    assert await fetching(lambda r, rng: textured(r, rng, persp=True), "in perspective", numbers=3) == 4

    # Nor does colour in perspective cost a clock a pixel. A triangle's setup (the first one's here) takes 12 clocks more
    # (18 with alpha), all of them primitive assembly's; without texture 29 or 35 and one for each bit
    # that 1/w is moved (here 0 or 1), and 6 for Q in attribute setup.
    async def coloured(on, alpha, texture):
        def draw(r, rng):
            clear(r)
            r.texture(TEX_A, 16, filter=True)
            colours = [(255, 0, 0, 9), (0, 255, 0, 255), (0, 0, 255, 0)]
            r.perspective_color(on)
            for three, ws in ((((0, 0), (64, 0), (0, 46)), [9, 9, 2]), (((64, 0), (64, 46), (0, 46)), [9, 2, 2])):
                r.load_vertices(0, [(*at, 500) for at in three], colors=[colour if alpha else colour[:3] for colour in colours],
                                ws=ws, uvs=three if texture else None)
                r.draw_indexed([0, 1, 2])
        r_pixels = await compare(bench, draw, 0, 64, 48, textures=some_textures(random.Random(1)))
        assert r_pixels == pixels
        return bench.busy_clocks

    for alpha in (False, True):
        more = await coloured(True, alpha, False) - await coloured(False, alpha, False)
        dut._log.info(f"colour in perspective without texture{', with alpha' if alpha else ''}: {more} clocks more for two triangles")
        assert 35 + 6 * alpha <= more <= 35 + 6 * alpha + 6
        more = await coloured(True, alpha, True) - await coloured(False, alpha, True)
        dut._log.info(f"  and with: {more} clocks more")
        assert abs(more - (12 + 6 * alpha)) <= 24                           # (the memory's answers take 2 to 6 clocks)

    # And drawn from the texture's mip levels, which are in two blocks more.
    assert await fetching(lambda r, rng: textured(r, rng, uv=10, levels=True, persp=True), "with mip levels", numbers=3) in (2, 3, 4, 5, 6)

    # Trilinear filtering: a clock more for each pixel, which goes through
    # twice. And only where there are two mip levels to filter between: not
    # for a texture that was set without its mip levels, not when the mip
    # levels are not in use, not without a texture. (All drawn twice, at
    # level 0 and a half: the same texels of the texture itself each time,
    # and with trilinear filtering one block more, of mip level 1.)
    def at_a_level(trilinear, levels=True, says_levels=True, mip=True, texture=True, second=False, trilinear2=False,
                   levels2=True):
        def draw(r, rng):
            for _ in range(2):
                clear(r)
                r.texture(TEX_A, 16, filter=True, levels=levels)
                r.trilinear(trilinear)
                r.mip(mip, level=0.5, level2=0.5)
                if second:
                    r.texture2(TEX_B, 32, levels=trilinear2 and levels2, trilinear=trilinear2)
                    if trilinear2:       # (the library leaves the bit away where there are no mip levels)
                        r._set(raster.RAST_TEX2_SIZE, r._sent[raster.RAST_TEX2_SIZE] | raster.TEX2_TRILINEAR)
                r._tex_levels = says_levels          # what the library believes: so it sends the mode
                colors = [(255, 0, 0), (0, 255, 0), (0, 0, 255)]
                for verts in ([(0, 0, 500), (64, 0, 500), (0, 46, 500)], [(64, 0, 500), (64, 46, 500), (0, 46, 500)]):
                    if texture:
                        uvs = [(x, y) for x, y, _z in verts]
                        r.triangle(*verts, uvs=uvs, colors=colors, **({"uvs2": uvs} if second else {}))
                    else:   # no texture, and the mode's bit for the mip levels set all the same
                        words = raster.triangle_words(*[(16 * x, 16 * y, z) for x, y, z in verts], colors, None, r.height,
                                                      fpga_setup=FPGA_SETUP)
                        r._set_mode((raster.MODE_SHADE, raster.MODE_TEXTURE, raster.MODE_PERSP, raster.MODE_MIP,
                                     raster.MODE_TWO_TEXTURES), (True, False, False, True, second))
                        r.send(words)
                r._tex_levels = levels
        return draw

    async def clocks_for(**how):
        assert await compare(bench, at_a_level(**how), 0, 64, 48, textures=some_textures(random.Random(1))) == 2 * pixels
        return bench.busy_clocks

    one = await clocks_for(trilinear=False)
    one_fetched = len(bench.fetched)
    two = await clocks_for(trilinear=True)
    two_fetched = len(bench.fetched)
    dut._log.info(f"trilinear filtering: {two - one} clocks more for {2 * pixels} pixels")
    # (Or less: while pixels take their second clock the walk goes on to the next row, whose four or
    # five clocks then cost nothing: four triangles of 46 rows.)
    rows = 5 * 46 * 4
    assert one + 2 * pixels - rows <= two <= one + 2 * pixels + BLOCK + 40
    assert await clocks_for(trilinear=True, levels=False) == one
    # (Nor does the triangle LOD, which triangle setup makes meanwhile.)
    assert await clocks_for(trilinear=True, mip=False) == one
    # A second texture: a clock more for each pixel too, and on top of
    # trilinear filtering's. (What it costs besides: the setup of S2 and T2,
    # up to 24 clocks a triangle, and the blocks of the second texture.)
    for trilinear, before, fetched in ((False, one, one_fetched), (True, two, two_fetched)):
        both = await clocks_for(trilinear=trilinear, second=True)
        blocks = len(bench.fetched) - fetched
        dut._log.info(f"a second texture{' with trilinear filtering' if trilinear else ''}: {both - before} clocks more "
                      f"for {2 * pixels} pixels and {blocks} blocks")
        assert blocks == 32 * 32 // BLOCK
        assert before + 2 * pixels - rows <= both <= before + 2 * pixels + 4 * 24 + blocks * (BLOCK + 20)
        # And trilinear filtering of that one: a clock more again (and the blocks of its mip level 1), if it has mip levels.
        more = await clocks_for(trilinear=trilinear, second=True, trilinear2=True)
        level_1 = len(bench.fetched) - fetched - blocks
        dut._log.info(f"  and trilinear filtering of that: {more - both} clocks more, and {level_1} blocks")
        assert level_1 == 16 * 16 // BLOCK
        assert both + 2 * pixels - rows <= more <= both + 2 * pixels + level_1 * (BLOCK + 20)
        assert await clocks_for(trilinear=trilinear, second=True, trilinear2=True, levels2=False) == both
    assert (await clocks_for(trilinear=False, second=True, trilinear2=True, mip=False)
            == await clocks_for(trilinear=False, second=True, mip=False))
    # Without texture neither costs a clock, whatever the mode's bits say.
    plain = await clocks_for(trilinear=False, texture=False)
    assert await clocks_for(trilinear=True, texture=False) == plain < one
    assert await clocks_for(trilinear=False, texture=False, second=True) == plain
    assert await clocks_for(trilinear=True, texture=False, second=True) == plain


def run(tex_bits, cache_sets, only=None, way="pc_setup", blend_fifo=64):
    name = f"rasteriser_tex{tex_bits}_cache{cache_sets}{'' if way == 'pc_setup' else '_' + way}"
    build_dir = ROOT / "build" / "cocotb" / name
    rtl = ROOT / "rtl"
    runner = get_runner("verilator")
    runner.build(
        sources=[
            rtl / "rast" / "rasteriser.sv",
            rtl / "rast" / "rast_regs.sv",
            rtl / "rast" / "rast_write_kind.sv",
            rtl / "rast" / "rast_edge_setup.sv",
            rtl / "rast" / "rast_attr_setup.sv",
            rtl / "rast" / "rast_attr_recip.sv",
            rtl / "rast" / "rast_triangle_lod.sv",
            rtl / "rast" / "rast_prim_assembly.sv",
            rtl / "common" / "div_serial.sv",
            rtl / "rast" / "rast_engine.sv",
            rtl / "rast" / "rast_edge.sv",
            rtl / "rast" / "rast_attr.sv",
            rtl / "rast" / "rast_persp.sv",
            rtl / "rast" / "rast_persp_color.sv",
            rtl / "rast" / "rast_fog.sv",
            rtl / "rast" / "rast_blend.sv",
            rtl / "rast" / "rast_recip.sv",
            rtl / "rast" / "rast_cache.sv",
            rtl / "rast" / "rast_queue.sv",
            rtl / "rast" / "rast_texram.sv",
            rtl / "rast" / "rast_depth.sv",
            rtl / "common" / "ram_dual_clock.sv",
            rtl / "common" / "fifo_sync.sv",
            rtl / "common" / "pipe_reg.sv",
            rtl / "common" / "promise.sv",
            rtl / "common" / "delay_line.sv",
        ],
        hdl_toplevel="rasteriser",
        parameters={"DEPTH_WORDS": DEPTH_WORDS, "TEX_BITS": tex_bits, "CACHE_SETS": cache_sets, "BLEND_FIFO": blend_fifo},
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
        extra_env={"RAST_TEX_BITS": str(tex_bits), "RAST_CACHE_SETS": str(cache_sets), "RAST_FORMAT": way},
        test_filter=only,
    )


def test_rasteriser():
    run(7, 6)


def test_rasteriser_unindexed():
    """All of it again with every triangle sent as its three vertices."""
    run(7, 6, way="unindexed")


def test_rasteriser_indexed():
    """And with every triangle as three vertices in the FPGA's vertex buffer
    and their three indices."""
    run(7, 6, way="indexed")


def test_rasteriser_smallest_cache():
    """Also with the smallest FIFOs in rast_blend: blended pixels are then
    read and written in batches of 8, and the unit is full most of the time."""
    run(5, 3, blend_fifo=16, only="textured_triangles|clamped_textures|texture_sizes|texture_levels|any_parameters|what_is_cached|flushing|drawn_textures|fog|two_levels|[.]two_textures|combined|mixed|colour_combine|colour_in_perspective|not_square|blended|pixel_alpha|cut_out")


def test_rasteriser_as_on_the_board():
    """The sizes that rtl/vgafpga_core.sv builds: textures up to 256 a side,
    1024 blocks kept (the cache's memories are then 16 block RAMs each, and
    which one a word is in is a choice that the smaller builds do not have)."""
    run(8, 10, only="textured_triangles|clamped_textures|scissored|texture_sizes|texture_levels|two_levels|[.]two_textures|combined|mixed|colour_combine|colour_in_perspective|drawn_textures|not_square|what_is_cached")
