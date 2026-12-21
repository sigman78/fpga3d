"""cocotb test for rtl/rast/rast_attr_recip.sv: the reciprocal of a triangle's
area, which attribute setup multiplies with in place of dividing.

What must come out is the reference model's `attr_reciprocal`
(sim/models/raster_model.py): how far the area is moved left for its bit 31
to be set, and 2**65 - 1 divided by the moved area. For every power of two,
the numbers beside them, the ends, and areas of every length; one started
in the clock the one before is ready; a reset in the middle. And how long
it takes: 38 clocks and one more for every place the area is moved.
"""

import random
import sys
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge
from cocotb_tools.runner import get_runner

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "sim" / "models"))

import raster_model as rm  # noqa: E402

M32 = 0xFFFFFFFF


async def reset(dut):
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    dut.go.value = 0
    dut.area.value = 0
    dut.rst.value = 1
    for _ in range(3):
        await FallingEdge(dut.clk)
    dut.rst.value = 0
    await FallingEdge(dut.clk)
    assert not int(dut.ready.value)


async def reciprocal(dut, rng, area):
    """One area, from `go` to `ready`, against the model. `go` may be given
    in the first clock of the `ready` before. Returns the clocks."""
    dut.go.value = 1
    dut.area.value = area
    await FallingEdge(dut.clk)
    dut.go.value = 0
    dut.area.value = rng.getrandbits(32)               # it has been taken: this must not matter
    clocks = 1
    while not int(dut.ready.value):
        assert clocks < 80, f"area {area}: not ready after {clocks} clocks"
        await FallingEdge(dut.clk)
        clocks += 1
    inverse, n = rm.attr_reciprocal(area)
    assert (int(dut.inverse.value), int(dut.shift.value)) == (inverse, n), f"area {area}"
    assert clocks == 38 + n, f"area {area}: {clocks} clocks"
    return clocks


@cocotb.test()
async def the_model_s_reciprocal(dut):
    await reset(dut)
    rng = random.Random(61)
    areas = [1, 2, 3, M32, M32 - 1, 0x80000000, 0x80000001, 0x7FFFFFFF, 65535 * 65535]
    areas += [1 << k for k in range(32)] + [(1 << k) - 1 for k in range(2, 32)] + [(1 << k) + 1 for k in range(1, 32)]
    areas += [rng.getrandbits(rng.randint(1, 32)) | 1 for _ in range(3000)]
    rng.shuffle(areas)
    least, most = 100, 0
    for area in areas:
        clocks = await reciprocal(dut, rng, area)
        least, most = min(least, clocks), max(most, clocks)
        # It stays, ready, until the next `go`.
        for _ in range(rng.choice([0, 0, 1, 5])):
            await FallingEdge(dut.clk)
            assert int(dut.ready.value) and (int(dut.inverse.value), int(dut.shift.value)) == rm.attr_reciprocal(area)
    assert (least, most) == (38, 69), (least, most)
    dut._log.info(f"{len(areas)} areas; ready {least} to {most} clocks after `go`")


@cocotb.test()
async def reset_in_the_middle(dut):
    """A reset at any clock: not ready after it, and the next one is right."""
    await reset(dut)
    rng = random.Random(62)
    for at in range(0, 75):
        dut.go.value = 1
        dut.area.value = 5
        await FallingEdge(dut.clk)
        dut.go.value = 0
        for _ in range(at):
            await FallingEdge(dut.clk)
        dut.rst.value = 1
        await FallingEdge(dut.clk)
        dut.rst.value = 0
        for _ in range(2):
            assert not int(dut.ready.value), f"reset after {at} clocks"
            await FallingEdge(dut.clk)
        await reciprocal(dut, rng, rng.getrandbits(rng.randint(1, 32)) | 1)


def test_rast_attr_recip():
    sim = get_runner("verilator")
    build_dir = ROOT / "build" / "cocotb" / "rast_attr_recip"
    sim.build(
        sources=[
            ROOT / "rtl" / "rast" / "rast_attr_recip.sv",
            ROOT / "rtl" / "common" / "div_serial.sv",
            ROOT / "rtl" / "common" / "promise.sv",
        ],
        hdl_toplevel="rast_attr_recip",
        build_dir=build_dir,
        build_args=["--timing", "-Wall", "-Wno-fatal"],
        always=True,
    )
    sim.test(hdl_toplevel="rast_attr_recip", test_module="test_rast_attr_recip", build_dir=build_dir, test_dir=build_dir)
