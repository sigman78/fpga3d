"""cocotb test for rtl/rast/rast_persp.sv, the division for perspective.

The module is a pipeline: three numbers in, three out 20 clocks later, a new
set in every clock. The test feeds it a new set every clock and compares what
comes out with `perspective` and `mip_level` in the reference model
(sim/models/raster_model.py), which sim/cocotb/test_raster_model.py in turn
compares with exact fractions. The triangle's two numbers for the MIP level
(`base` and `last`) change with every set here, which they never do in the
rasteriser: each pixel must come out with those it went in with.

The reciprocal inside has only 32768 different inputs, so one test goes
through all of them: for that part, the test is a proof.
"""

import random
import sys
from collections import deque
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge
from cocotb_tools.runner import get_runner

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "sim" / "models"))

import raster_model as rm  # noqa: E402

LATENCY = 20
M32 = 0xFFFFFFFF


def expected(s, t, q, base, last):
    """u, v and the level, as the model has them."""
    level = rm.mip_level(q, base, last)
    return [part >> level for part in rm.perspective(s, t, q)] + [level]


async def run(dut, inputs, levels=None):
    """Give the module one (s, t, q) per clock and check every result.
    `levels` gives (base, last) for a q; without it there are no smaller
    copies. Returns the number of results checked, and the levels seen."""
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    on_the_way = deque()
    checked, seen = 0, set()
    for s, t, q in list(inputs) + [(0, 0, 0)] * LATENCY:
        await FallingEdge(dut.clk)
        # What is at the output now went in LATENCY rising edges ago.
        if len(on_the_way) == LATENCY:
            was = on_the_way.popleft()
            got = [int(dut.u.value), int(dut.v.value), int(dut.level.value)]
            assert got == expected(*was), f"s {was[0]:#x}, t {was[1]:#x}, q {was[2]:#x}, base {was[3]:#x}, last {was[4]}"
            seen.add(got[2])
            checked += 1
        base, last = levels(q) if levels else (0, 0)
        dut.s.value = s & M32
        dut.t.value = t & M32
        dut.q.value = q & M32
        dut.base.value = base
        dut.last.value = last
        on_the_way.append((s, t, q, base, last))
    return checked, seen


@cocotb.test()
async def every_reciprocal(dut):
    """All 32768 mantissas of Q, each with some number of zero bits above it
    (up to 16: with more, the mantissa's lower bits would be shifted out),
    with the largest S that fits and with any."""
    rng = random.Random(1)
    seen = set()

    def inputs():
        for mantissa in range(1 << 15):
            n = mantissa % 17
            q = ((0x8000 | mantissa) << 16 | rng.getrandbits(16)) >> n
            seen.add(rm.reciprocal(((q << n) >> 16) & 0x7FFF))
            limit = min(q, (1 << 31) - 1)        # u just below 4096 texels
            yield rng.choice([limit, -limit, rng.randint(-limit, limit)]), rng.getrandbits(32), q

    assert await run(dut, inputs()) == (1 << 15, {0})
    assert min(seen) == 32768 and max(seen) == 65536 and len(seen) > 23000


@cocotb.test()
async def any_numbers(dut):
    """Any S, T and Q, fitting or not, and the special ones: Q of 0, 1, a
    power of two (where the result is exact), all ones; S at its ends."""
    rng = random.Random(2)
    special_q = [0, 1, 2, 3, M32, 1 << 31, (1 << 31) - 1, (1 << 31) + 1, rm.Q_ONE, 0x8000FFFF, 0xFFFF0000, 0x00010000]
    special_s = [0, 1, -1, (1 << 31) - 1, -(1 << 31), 0x00FFF000, 0x12345678]

    def inputs():
        for q in special_q:
            for s in special_s:
                yield s, -s, q
        for _ in range(30000):
            q = rng.getrandbits(rng.randint(1, 32))
            if rng.random() < 0.2:
                q = 1 << rng.randrange(32)
            yield rng.getrandbits(32), rng.getrandbits(32) >> rng.randrange(32), q

    assert (await run(dut, inputs()))[0] > 30000


@cocotb.test()
async def levels(dut):
    """The MIP level: any Q with any number for the triangle, and numbers
    that put the pixel just at the border between two levels, where one
    sixteenth more or less decides; levels below 0 and above the last."""
    rng = random.Random(4)

    def near_a_border(q):
        last = rng.choice([0, 1, 3, 8, 8, 8, 15])
        if rng.random() < 0.1:
            return rng.getrandbits(16), last
        # A base that brings this q to a whole level, or just beside it.
        level = rng.randint(-2, 10)
        return (16 * level - rm.mip_lod(q, 0) + rng.choice([-1, 0, 0, 1, rng.randint(-20, 20)])) & 0xFFFF, last

    def inputs():
        for q in [0, 1, 2, 3, M32, 1 << 31, (1 << 31) - 1, rm.Q_ONE, 0xFC000000, 0x83FFFFFF, 0x84000000] * 30:
            yield rng.getrandbits(32), rng.getrandbits(32), q
        for _ in range(30000):
            q = rng.getrandbits(rng.randint(1, 32))
            yield rng.getrandbits(32), rng.getrandbits(32) >> rng.randrange(32), q

    checked, seen = await run(dut, inputs(), near_a_border)
    assert checked > 30000 and seen >= set(range(11)) | {15}


@cocotb.test()
async def no_perspective(dut):
    """Q = 2**28, as the rasteriser sets it for a triangle without
    perspective: u is S's bits 23..12."""
    rng = random.Random(3)
    values = [(rng.getrandbits(32), rng.getrandbits(32), rm.Q_ONE) for _ in range(2000)]
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    for i in range(len(values) + LATENCY):
        await FallingEdge(dut.clk)
        if i >= LATENCY:
            s, t, _ = values[i - LATENCY]
            assert int(dut.u.value) == (s >> 12) & 0xFFF and int(dut.v.value) == (t >> 12) & 0xFFF
        if i < len(values):
            dut.s.value, dut.t.value, dut.q.value = values[i]
            dut.base.value, dut.last.value = 0xFFFF, 0


def test_rast_persp():
    build_dir = ROOT / "build" / "cocotb" / "rast_persp"
    runner = get_runner("verilator")
    runner.build(
        sources=[ROOT / "rtl" / "rast" / "rast_persp.sv", ROOT / "rtl" / "rast" / "rast_recip.sv"],
        hdl_toplevel="rast_persp",
        build_args=["-Wall"],
        timescale=("1ns", "1ps"),
        build_dir=build_dir,
        always=True,
    )
    runner.test(hdl_toplevel="rast_persp", test_module="test_rast_persp", build_dir=build_dir, test_dir=build_dir)
