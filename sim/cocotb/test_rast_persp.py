"""cocotb test for rtl/rast/rast_persp.sv, the division for perspective.

The module is a pipeline: three numbers in, two out 19 clocks later, a new
set in every clock. The test feeds it a new set every clock and compares what
comes out with `perspective` in the reference model
(sim/models/raster_model.py), which sim/cocotb/test_raster_model.py in turn
compares with exact fractions.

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

LATENCY = 19
M32 = 0xFFFFFFFF


async def run(dut, inputs):
    """Give the module one (s, t, q) per clock and check every result.
    Returns the number of results checked."""
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    on_the_way = deque()
    checked = 0
    for s, t, q in list(inputs) + [(0, 0, 0)] * LATENCY:
        await FallingEdge(dut.clk)
        # What is at the output now went in LATENCY rising edges ago.
        if len(on_the_way) == LATENCY:
            was = on_the_way.popleft()
            got = [int(dut.u.value), int(dut.v.value)]
            assert got == rm.perspective(*was), f"s {was[0]:#x}, t {was[1]:#x}, q {was[2]:#x}"
            checked += 1
        dut.s.value = s & M32
        dut.t.value = t & M32
        dut.q.value = q & M32
        on_the_way.append((s, t, q))
    return checked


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

    assert await run(dut, inputs()) == 1 << 15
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

    assert await run(dut, inputs()) > 30000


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
