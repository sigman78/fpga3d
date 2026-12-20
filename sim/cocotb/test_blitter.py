"""cocotb test for the 2D accelerator, rtl/blit/blitter.sv.

The test plays the host bridge on the register bus and the memory behind the
request port. Every test draws with the PC-side library (sw/host/gfx.py) on
top of the reference model (sim/models/blit_model.py), which gives the list of
register writes and the list of memory accesses the model makes for them. The
same register writes then go to the hardware, and the hardware must make the
same memory accesses, in the same order, with the same data.
"""

import random
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, Timer
from cocotb_tools.runner import get_runner

from test_blit_model import Memory, ModelLink, random_rect  # also puts the model and gfx on the path
import blit_model as bm
import gfx

ROOT = Path(__file__).resolve().parents[2]


class LoggingMemory(Memory):
    """The model's memory, keeping a list of the accesses made."""

    def __init__(self):
        super().__init__()
        self.log = []

    def __getitem__(self, addr):
        self.log.append(("r", addr))
        return super().__getitem__(addr)

    def __setitem__(self, addr, value):
        self.log.append(("w", addr, value))
        super().__setitem__(addr, value)


class RecordingLink(ModelLink):
    """Passes register writes to the model and keeps them for the hardware."""

    def __init__(self, model):
        super().__init__(model)
        self.sent = []

    def write(self, addr, value):
        self.sent.append((addr - gfx.BLT, value))
        super().write(addr, value)


class Bench:
    def __init__(self, dut, stall=0.0, latency=(1, 1), seed=0):
        """`stall`: how often the memory is not ready for a request.
        `latency`: clocks from a read request to its answer, lowest and highest."""
        self.dut = dut
        self.stall = stall
        self.latency = latency
        self.rng = random.Random(seed)
        self.mem = Memory()
        self.log = []          # memory accesses in the order taken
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
        """Reset the accelerator and start with a fresh memory."""
        dut = self.dut
        dut.rst.value = 1
        await ClockCycles(dut.clk, 3)
        await FallingEdge(dut.clk)
        dut.rst.value = 0
        self.mem = Memory()
        self.log = []
        self.busy_clocks = 0

    async def _memory(self):
        """The memory as the accelerator sees it: requests are taken one per
        clock when it is ready, a read is answered some clocks later, answers
        come in the order of the requests, and a read sees every write taken
        before it.

        Inputs are set at falling edges for the rising edge that follows:
        req_valid seen here together with the req_ready set here means that
        edge takes the request."""
        dut = self.dut
        answers = []       # (clock it is due, data), oldest first
        waiting = None     # the request that was offered and not taken
        while True:
            await FallingEdge(dut.clk)
            self.clock += 1
            self.busy_clocks += int(dut.busy.value)

            dut.rsp_valid.value = 0
            dut.rsp_rdata.value = self.rng.getrandbits(16)
            if answers and answers[0][0] <= self.clock:
                dut.rsp_valid.value = 1
                dut.rsp_rdata.value = answers.pop(0)[1]

            valid = int(dut.req_valid.value)
            request = (int(dut.req_write.value), int(dut.req_addr.value), int(dut.req_wdata.value)) if valid else None
            if waiting is not None and request != waiting:
                self.errors.append(f"clock {self.clock}: request {waiting} changed to {request} before it was taken")
            if valid and not int(dut.busy.value):
                self.errors.append(f"clock {self.clock}: a request while not busy")

            ready = self.rng.random() >= self.stall
            dut.req_ready.value = int(ready)
            waiting = None
            if valid and ready:
                write, addr, data = request
                if write:
                    self.log.append(("w", addr, data))
                    self.mem[addr] = data
                else:
                    self.log.append(("r", addr))
                    due = self.clock + self.rng.randint(*self.latency)
                    answers.append((due, self.mem[addr]))
            elif valid:
                waiting = request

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
            assert waited < 500_000, "the bus access never finished"
        dut.bus_valid.value = 0
        return value, waited

    async def write(self, addr, data):
        return (await self.access(True, addr, data))[1]

    async def read(self, addr):
        return (await self.access(False, addr))[0]

    async def wait(self):
        """Until everything drawn is in the memory: as the library does it."""
        await self.write(bm.CTRL, 0)
        assert await self.read(bm.CTRL) == 0
        assert int(self.dut.req_valid.value) == 0


def model_run(draw, base=0, width=320, height=240, rng=None):
    """Draw with the library on the model. Returns the register writes sent,
    the model's memory accesses and its memory afterwards."""
    mem = LoggingMemory()
    link = RecordingLink(bm.BlitModel(mem))
    g = gfx.Gfx(link, base, width, height)
    draw(g, rng)
    return link.sent, list(mem.log), dict(mem.items())


def first_difference(got, expected):
    for i, (a, b) in enumerate(zip(got, expected)):
        if a != b:
            return f"access {i}: hardware {a}, model {b}"
    if len(got) != len(expected):
        return f"hardware made {len(got)} accesses, the model {len(expected)}"
    return None


async def compare(bench, draw, base=0, width=320, height=240, seed=0):
    """Run the same drawing on the model and, after a reset, on the hardware."""
    sent, model_log, model_mem = model_run(draw, base, width, height, random.Random(seed))
    await bench.reset()
    for addr, value in sent:
        await bench.write(addr, value)
    await bench.wait()
    assert not bench.errors, bench.errors[:3]
    assert (difference := first_difference(bench.log, model_log)) is None, difference
    assert dict(bench.mem.items()) == model_mem


MEMORIES = [
    dict(stall=0.0, latency=(1, 1)),    # as fast as can be
    dict(stall=0.3, latency=(2, 9)),
    dict(stall=0.9, latency=(1, 30)),   # mostly not ready
]


@cocotb.test()
async def registers(dut):
    bench = Bench(dut)
    await bench.start()
    assert await bench.read(bm.CTRL) == 0
    assert await bench.read(bm.DST_SIZE) == (240 << 16) | 320
    assert await bench.read(bm.SRC_STRIDE) == 320

    model = bm.BlitModel(Memory())
    rng = random.Random(5)
    values = [0, 0xFFFFFFFF, 0x04000400, 0x04010401, 0x03FF03FF, 0x8000FFFB] + [rng.getrandbits(32) for _ in range(6)]
    for value in values:
        for addr in range(bm.DST_BASE, bm.KEY + 4, 4):
            await bench.write(addr, value)
            model.write(addr, value)
        for addr in range(bm.DST_BASE, bm.KEY + 8, 4):
            assert await bench.read(addr) == model.read(addr), f"register {addr:#x} after writing {value:#x}"
    assert not bench.log


@cocotb.test()
@cocotb.parametrize(memory=MEMORIES)
async def fill_and_box(dut, memory):
    def draw(g, rng):
        for _ in range(14):
            x, y, w, h = random_rect(rng, g.width, g.height)
            (g.fill if rng.random() < 0.5 else g.box)(x, y, w, h, rng.getrandbits(16))

    bench = Bench(dut, **memory)
    await bench.start()
    # The last surface runs over the end of the memory and on at address 0.
    for seed, (base, width, height) in enumerate([(0x1000, 23, 17), (0x7FFFF0, 5, 30), (0xFFFF00, 40, 9)]):
        await compare(bench, draw, base, width, height, seed=seed)


@cocotb.test()
@cocotb.parametrize(memory=MEMORIES)
async def copy_within_a_surface(dut, memory):
    """Source and destination overlap in every direction, and the destination
    often hangs over an edge of the surface."""
    def draw(g, rng):
        for _ in range(10):
            w, h = rng.randint(1, g.width), rng.randint(1, g.height)
            src_x, src_y = rng.randint(0, g.width - w), rng.randint(0, g.height - h)
            x, y = src_x + rng.randint(-w, w), src_y + rng.randint(-h, h)
            key = rng.choice([None, rng.getrandbits(16), "a pixel of the source"])
            if key == "a pixel of the source":
                mem, addr = g.link.model.mem, g.base + src_y * g.width + src_x
                key = mem.get(addr, mem.__missing__(addr))   # looked at without logging a read
            g.copy(src_x, src_y, w, h, x, y, key)

    bench = Bench(dut, **memory)
    await bench.start()
    for seed, (base, width, height) in enumerate([(0x2000, 19, 13), (0x300000, 33, 7)]):
        await compare(bench, draw, base, width, height, seed=seed + 10)


@cocotb.test()
@cocotb.parametrize(memory=MEMORIES)
async def copy_between_surfaces(dut, memory):
    """A sprite sheet with its own width; the key colour is made common by
    filling parts of the sheet with it first."""
    KEY = 0xF81F

    def draw(g, rng):
        sheet_base, stride, sheet_h = 0x40000, rng.randint(8, 50), 20
        g.target(sheet_base, stride, sheet_h)
        for _ in range(6):
            g.fill(*random_rect(rng, stride, sheet_h), KEY)
        g.target(0x10000, 31, 22)
        g.source(sheet_base, stride)
        for _ in range(10):
            w, h = rng.randint(1, stride), rng.randint(1, sheet_h)
            src_x, src_y = rng.randint(0, stride - w), rng.randint(0, sheet_h - h)
            x, y = rng.randint(-w, g.width), rng.randint(-h, g.height)
            g.copy(src_x, src_y, w, h, x, y, rng.choice([None, KEY]))

    bench = Bench(dut, **memory)
    await bench.start()
    for seed in range(2):
        await compare(bench, draw, seed=seed + 20)


@cocotb.test()
async def fill_after_a_keyed_copy(dut):
    """After a copy the line buffer still holds its pixels, and which of them
    were left out. A fill or a box must not look at that."""
    def draw(g, rng):
        g.fill(0, 0, 12, 1, 0x00AA)
        g.copy(0, 0, 12, 1, 0, 1, key=0x00AA)   # every pixel has the key colour: nothing written
        g.fill(0, 2, 12, 1, 0x1111)
        g.box(0, 0, 12, 4, 0x2222)

    bench = Bench(dut)
    await bench.start()
    await compare(bench, draw, 0x900, 12, 4)


@cocotb.test()
async def source_outside_its_surface(dut):
    """The source rectangle is not clipped: coordinates past the stride or
    past 16 bits simply give other memory addresses, the same ones in the
    hardware as in the model."""
    def draw(g, rng):
        g.source(0xFF0000, 300)
        for _ in range(12):
            g.copy(rng.getrandbits(16), rng.getrandbits(16), rng.randint(1, 30), rng.randint(1, 20),
                   rng.randint(-10, 20), rng.randint(-10, 15))

    bench = Bench(dut, stall=0.2, latency=(1, 5))
    await bench.start()
    await compare(bench, draw, 0x800, 24, 18, seed=30)


@cocotb.test()
async def widest_rows(dut):
    """1024 pixels in a row fill the line buffer exactly."""
    def draw(g, rng):
        g.fill(-3, 1, 2000, 2, 0x1234)
        g.box(0, 0, 1024, 4, 0x4321)
        g.source(0x100000, 1024)
        g.copy(0, 0, 1024, 3, 0, 1)
        g.copy(5, 1, 1024, 2, 5, 0, key=0x1234)
        g.source(g.base, 1024)
        g.copy(0, 0, 1024, 3, 1, 1)

    bench = Bench(dut, stall=0.1, latency=(1, 3))
    await bench.start()
    await compare(bench, draw, 0x200000, 1024, 4)
    # Sizes above 1024 are taken as 1024.
    await compare(bench, draw, 0x200000, 1500, 4)


@cocotb.test()
async def nothing_to_draw(dut):
    """Empty and wholly outside rectangles and command 0 touch no memory and
    take a few clocks at most."""
    def draw(g, rng):
        for x, y, w, h in [(0, 0, 0, 5), (0, 0, 5, 0), (-5, 0, 5, 5), (0, -5, 5, 5), (20, 0, 5, 5), (0, 15, 5, 5),
                           (-32768, -32768, 65535, 32768), (32767, 32767, 65535, 65535)]:
            g.fill(x, y, w, h, 1)
            g.box(x, y, w, h, 2)
            g.copy(1, 1, w, h, x, y)

    bench = Bench(dut)
    await bench.start()
    await compare(bench, draw, 0x500, 20, 15)
    assert not bench.log
    assert bench.busy_clocks < 24 * 30


@cocotb.test()
async def commands_wait_for_each_other(dut):
    """A register write during a command waits until the command is done;
    reads go through and show `busy`."""
    bench = Bench(dut, stall=0.5, latency=(3, 3), seed=50)
    await bench.start()
    for addr, value in [(bm.DST_BASE, 0x100), (bm.DST_SIZE, (10 << 16) | 16), (bm.SRC_BASE, 0x100),
                        (bm.SRC_STRIDE, 16), (bm.XY, gfx.xy(2, 1)), (bm.SIZE, (4 << 16) | 8), (bm.COLOR, 0xAAAA)]:
        assert await bench.write(addr, value) == 0
    assert await bench.read(bm.CTRL) == 0

    assert await bench.write(bm.CTRL, bm.OP_FILL) == 0
    assert await bench.read(bm.CTRL) == 1               # busy from the very next clock
    assert await bench.read(bm.COLOR) == 0xAAAA
    assert len(bench.log) < 32

    # This write would change the colour under the fill if it went through.
    waited = await bench.write(bm.COLOR, 0x5555)
    assert waited > 20
    assert bench.log == [("w", 0x100 + y * 16 + x, 0xAAAA) for y in range(1, 5) for x in range(2, 10)]
    assert await bench.read(bm.COLOR) == 0x5555

    # A copy right behind a fill reads what the fill wrote.
    await bench.write(bm.CTRL, bm.OP_FILL)
    await bench.write(bm.SRC_XY, gfx.xy(2, 1))
    await bench.write(bm.XY, gfx.xy(3, 2))
    await bench.write(bm.CTRL, bm.OP_COPY)
    await bench.wait()
    assert not bench.errors, bench.errors[:3]
    filled = {(x, y) for y in range(1, 5) for x in range(2, 10)}
    copied = {(x + 1, y + 1) for x, y in filled}
    assert dict(bench.mem.items()) == {0x100 + y * 16 + x: 0x5555 for x, y in filled | copied}


@cocotb.test()
async def speed(dut):
    """With a memory that keeps up: a word per clock within a row for a fill,
    a read and a write per pixel for a copy, and a few clocks per row."""
    def clear(g, rng):
        g.clear(0x0841)

    bench = Bench(dut)
    await bench.start()
    await compare(bench, clear, 0, 320, 240)
    dut._log.info(f"clear 320x240: {bench.busy_clocks} clocks, {bench.busy_clocks / 76800:.3f} per pixel")
    assert bench.busy_clocks < 76800 + 240 * 3 + 20

    def scroll(g, rng):
        g.copy(0, 8, 320, 40, 0, 0)

    bench.latency = (4, 4)
    await compare(bench, scroll, 0, 320, 240)
    dut._log.info(f"copy 320x40: {bench.busy_clocks} clocks, {bench.busy_clocks / 12800:.3f} per pixel")
    assert bench.busy_clocks < 2 * 12800 + 40 * 12 + 20


def test_blitter():
    build_dir = ROOT / "build" / "cocotb" / "blitter"
    rtl = ROOT / "rtl"
    runner = get_runner("verilator")
    runner.build(
        sources=[
            rtl / "blit" / "blitter.sv",
            rtl / "blit" / "blit_regs.sv",
            rtl / "blit" / "blit_engine.sv",
            rtl / "blit" / "blit_clip.sv",
            rtl / "common" / "ram_dual_clock.sv",
            rtl / "common" / "pipe_reg.sv",
            rtl / "common" / "promise.sv",
        ],
        hdl_toplevel="blitter",
        build_args=["-Wall"],
        timescale=("1ns", "1ps"),
        build_dir=build_dir,
        always=True,
    )
    runner.test(
        hdl_toplevel="blitter",
        test_module="test_blitter",
        build_dir=build_dir,
        test_dir=build_dir,
    )
