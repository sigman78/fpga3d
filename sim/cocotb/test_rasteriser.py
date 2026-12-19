"""cocotb test for the rasteriser, rtl/rast/rasteriser.sv.

The test plays the host bridge on the register bus and the memory behind the
request port. Every test draws with the PC-side library (sw/host/raster.py)
on top of the reference model (sim/models/raster_model.py), which gives the
list of register writes and the list of memory writes the model makes for
them. The same register writes then go to the hardware, and the hardware must
make the same memory writes, in the same order.

The depth buffer cannot be looked into from here, but every wrong value in it
shows in what is drawn over it later, so the tests draw many triangles over
each other. It is built small here (3000 words, not a whole number of block
RAMs), so that surfaces of a few thousand pixels reach past its end.
"""

import random
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, Timer
from cocotb_tools.runner import get_runner

from test_raster_model import random_triangle, setup  # also puts the model and the library on the path
import raster
import raster_model as rm

ROOT = Path(__file__).resolve().parents[2]
DEPTH_WORDS = 3000


class Bench:
    def __init__(self, dut, stall=0.0, seed=0):
        """`stall`: how often the memory is not ready for a request."""
        self.dut = dut
        self.stall = stall
        self.rng = random.Random(seed)
        self.log = []          # memory writes in the order taken: (address, data)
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
        cocotb.start_soon(self._memory())
        await self.reset()

    async def reset(self):
        dut = self.dut
        dut.rst.value = 1
        await ClockCycles(dut.clk, 3)
        await FallingEdge(dut.clk)
        dut.rst.value = 0
        self.log = []
        self.busy_clocks = 0

    async def _memory(self):
        """The memory as the rasteriser sees it: a write is taken in a clock
        in which it is offered and the memory is ready. Inputs are set at
        falling edges for the rising edge that follows."""
        dut = self.dut
        waiting = None     # the request that was offered and not taken
        while True:
            await FallingEdge(dut.clk)
            self.clock += 1
            self.busy_clocks += int(dut.busy.value)

            valid = int(dut.req_valid.value)
            request = (int(dut.req_addr.value), int(dut.req_wdata.value)) if valid else None
            if waiting is not None and request != waiting:
                self.errors.append(f"clock {self.clock}: request {waiting} changed to {request} before it was taken")
            if valid and not int(dut.busy.value):
                self.errors.append(f"clock {self.clock}: a request while not busy")

            ready = self.rng.random() >= self.stall
            dut.req_ready.value = int(ready)
            waiting = None
            if valid and ready:
                self.log.append(request)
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


async def compare(bench, draw, base=0, width=40, height=30, seed=0):
    """Run the same drawing on the model and, after a reset, on the hardware.
    The depth buffer survives a reset, in the hardware: `draw` starts by
    clearing it. Returns the number of memory writes."""
    mem, _model, link, r = setup(width, height, base, depth_words=DEPTH_WORDS)
    draw(r, random.Random(seed))
    await bench.reset()
    for addr, value in link.sent:
        await bench.write(addr, value)
    await bench.wait()
    assert not bench.errors, bench.errors[:3]
    assert (difference := first_difference(bench.log, mem.log)) is None, difference
    return len(mem.log)


MEMORIES = [0.0, 0.3, 0.9]   # how often the memory is not ready

# The last one reaches past the end of the depth buffer, and the one before
# runs over the end of the memory and on at address 0.
SURFACES = [(0x1000, 40, 30), (0xFFFE00, 33, 21), (0x20000, 64, 48)]


@cocotb.test()
async def registers(dut):
    bench = Bench(dut)
    await bench.start()
    model = rm.RasterModel({}, DEPTH_WORDS)
    for addr in range(0, 0x18, 4):
        assert await bench.read(addr) == model.read(addr), f"register {addr:#x} after reset"

    rng = random.Random(5)
    values = [0, 0xFFFFFFFF, 0x04000400, 0x04010401, 0x03FF03FF, 2, 1] + [rng.getrandbits(32) for _ in range(6)]
    for value in values:
        for addr in (rm.DST_BASE, rm.DST_SIZE, rm.MODE):
            await bench.write(addr, value)
            model.write(addr, value)
        for addr in range(0, 0x18, 4):
            assert await bench.read(addr) == model.read(addr), f"register {addr:#x} after writing {value:#x}"

    # The parameter list counts up, and a write to CTRL starts it afresh.
    await bench.write(rm.MODE, 0)
    for n in range(1, 8):
        await bench.write(rm.PARAM, 0)      # zeros: a trapezoid of no rows, if it came to that
        assert await bench.read(rm.PARAM) == n
    await bench.write(rm.CTRL, 0)
    assert await bench.read(rm.PARAM) == 0
    for n in range(1, rm.PARAMS):
        await bench.write(rm.PARAM, 0)
        assert await bench.read(rm.PARAM) == n
    await bench.write(rm.PARAM, 0)          # the last word
    assert await bench.read(rm.PARAM) == 0
    await bench.wait()
    assert not bench.log and not bench.errors


@cocotb.test()
@cocotb.parametrize(stall=MEMORIES)
async def triangles(dut, stall):
    """Triangles over each other, with the depth test and without."""
    def draw(r, rng):
        r.clear_depth()
        for n in range(30):
            if rng.random() < 0.2:
                r.depth(test=rng.random() < 0.7, write=rng.random() < 0.7)
            tri = random_triangle(rng, r.width, r.height)
            r.triangle(*tri, color=rng.getrandbits(16))
            if rng.random() < 0.15:
                r.triangle(*tri, color=rng.getrandbits(16))   # the same again: nowhere nearer
            if rng.random() < 0.05:
                r.clear_depth()

    bench = Bench(dut, stall=stall, seed=1)
    await bench.start()
    for seed, (base, width, height) in enumerate(SURFACES):
        writes = await compare(bench, draw, base, width, height, seed=seed)
        assert writes > 500


@cocotb.test()
@cocotb.parametrize(stall=[0.0, 0.5])
async def any_parameters(dut, stall):
    """Numbers no triangle gives: remainders and fractions at or above d,
    rows above and below the surface, a right edge left of the left one,
    steps and depths of any size. The hardware does what the model does."""
    def draw(r, rng):
        r.clear_depth()
        word = lambda: rng.getrandbits(16)  # noqa: E731
        near = lambda limit: rng.randint(-8, limit + 8) & 0xFFFF  # noqa: E731
        for n in range(60):
            if rng.random() < 0.1:
                r.depth(test=rng.random() < 0.5, write=rng.random() < 0.5)

            def edge():
                d = rng.choice([0, 1, 7, 100, word()])
                return [near(r.width), rng.randint(-3, 3) & 0xFFFF,
                        rng.choice([0, d, word()]), rng.choice([0, d, word(), max(d - 1, 0)]), d]

            y = rng.choice([near(r.height), near(r.height), 0xFFFF, 0x8000, 1023, 1024])
            rows = rng.choice([0, 1, rng.randint(0, r.height + 4)])
            depth = [word() for _ in range(6)]
            if rng.random() < 0.5:
                depth[5] = rng.choice([0, 0xFFFF])     # a step per pixel that is not wild
            r.trapezoid([word(), y, rows] + edge() + edge() + depth)

    bench = Bench(dut, stall=stall, seed=2)
    await bench.start()
    for seed, (base, width, height) in enumerate(SURFACES):
        await compare(bench, draw, base, width, height, seed=seed + 10)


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

    # Two trapezoids one behind the other: 8 x 4 pixels, then the same place
    # in another colour and further away, which must find the first one's
    # depths there and draw nothing.
    def square(color, z):
        return [color, 1, 4, 2, 0, 0, 0, 1, 10, 0, 0, 0, 1, 0, z, 0, 0, 0, 0]

    for word in square(0xAAAA, 100):
        assert await bench.write(rm.PARAM, word) == 0
    assert await bench.read(rm.CTRL) == 1
    waited = 0
    for word in square(0x5555, 200):
        waited += await bench.write(rm.PARAM, word)
    assert waited > 30                                     # the first word waited for the drawing
    await bench.wait()
    assert not bench.errors, bench.errors[:3]
    assert bench.log == [(0x100 + y * 16 + x, 0xAAAA) for y in range(1, 5) for x in range(2, 10)]

    # A mode written behind a trapezoid does not change that trapezoid.
    for word in square(0x7777, 300):                       # further away still: nothing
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

    def hidden(r, rng):
        draw(r, rng)
        r.sync()
        r.triangle((0, 0, 900), (64, 0, 900), (0, 46, 900), color=3)   # behind what is there
        r.triangle((64, 0, 900), (64, 46, 900), (0, 46, 900), color=3)

    assert await compare(bench, hidden, 0, 64, 48) == pixels
    dut._log.info(f"the same again behind it: {bench.busy_clocks - 1024 - clocks} clocks more")
    assert bench.busy_clocks - 1024 < 2 * (pixels + 4 * 46 * 6)


def test_rasteriser():
    build_dir = ROOT / "build" / "cocotb" / "rasteriser"
    rtl = ROOT / "rtl"
    runner = get_runner("verilator")
    runner.build(
        sources=[
            rtl / "rast" / "rasteriser.sv",
            rtl / "rast" / "rast_regs.sv",
            rtl / "rast" / "rast_engine.sv",
            rtl / "rast" / "rast_edge.sv",
            rtl / "rast" / "rast_depth.sv",
            rtl / "common" / "ram_dual_clock.sv",
            rtl / "common" / "fifo_sync.sv",
            rtl / "common" / "pipe_reg.sv",
        ],
        hdl_toplevel="rasteriser",
        parameters={"DEPTH_WORDS": DEPTH_WORDS},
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
    )
