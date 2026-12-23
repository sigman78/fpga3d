"""cocotb test for rtl/rast/rast_persp_color.sv, the division for perspective of
a pixel's own colour.

Top level is sim/cocotb/tb_persp_color.sv: the module beside rtl/rast/rast_persp.sv,
which gives it the reciprocal of Q. A new pixel goes in every clock, and what
comes out 22 clocks later must be what the reference model has
(`perspective_colour` in sim/models/raster_model.py, which test_raster_model.py
compares with exact fractions), or for a linear part its bits 23 to 16:

  - every mantissa of Q, for every one of the 256 colours at some of them;
  - any 32 bits of C and Q: results far below 0 and far above 255 are stopped;
  - linear parts of any 32 bits, beside parts in perspective, in all 16 ways.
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

LATENCY = 22
M32 = 0xFFFFFFFF


def wanted(on, parts, q):
    return [rm.perspective_colour(part, q) if on >> k & 1 else part >> 16 & 255 for k, part in enumerate(parts)]


async def run(dut, on, pixels):
    """Give the module one (parts, q) a clock, with `on` as it is for all of
    them; every result against the model. Returns the results seen for parts in perspective."""
    dut.on.value = on
    dut.c.value = dut.q.value = 0
    for _ in range(3):
        await FallingEdge(dut.clk)
    on_the_way, seen = deque(), set()
    for parts, q in list(pixels) + [([0] * 4, 1)] * LATENCY:
        if len(on_the_way) == LATENCY:
            was = on_the_way.popleft()
            got, want = int(dut.color.value), wanted(on, *was)
            assert [got >> 8 * k & 255 for k in range(4)] == want, f"on {on:04b}, C {[hex(part) for part in was[0]]}, Q {was[1]:#x}: {got:#x}, not {want}"
            seen.update(value for k, value in enumerate(want) if on >> k & 1)
        dut.c.value = sum(part << 32 * k for k, part in enumerate(parts))
        dut.q.value = q
        on_the_way.append((parts, q))
        await FallingEdge(dut.clk)
    return seen


def c_of(colour, q):
    return ((colour << rm.COLOR_UP) * q + (1 << 27)) >> 28 & M32


@cocotb.test()
async def every_reciprocal(dut):
    """All 32768 mantissas of Q at some size, four colours each, a little beside what a vertex has."""
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    rng = random.Random(1)
    pixels = []
    for mantissa in range(1 << 15):
        q = ((0x8000 | mantissa) << 16 | rng.getrandbits(16)) >> rng.randrange(17)
        pixels.append(([c_of((mantissa + 64 * k + rng.randrange(8)) % 256, q) + rng.randint(-2, 2) & M32 for k in range(4)], q))
    assert await run(dut, 0b1111, pixels) == set(range(256))


@cocotb.test()
async def any_numbers(dut):
    """Anything, in all sixteen ways of on and off; the special numbers; and the model's own corners."""
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    rng = random.Random(2)
    ends = [0, 1, M32, 1 << 31, (1 << 31) - 1, 0x7FFF, 0x8000, 0xFFFF, 0x10000, 0xFF8000, 0xFFFFFF, 0x1000000, 0xFFFF0000, 0xFF000000]
    for on in range(16):
        pixels = [([rng.choice(ends) for _ in range(4)], rng.choice(ends + [1 << 28, 100])) for _ in range(300)]
        for _ in range(1500):
            q = rng.getrandbits(rng.randint(1, 32))
            pixels.append(([rng.choice([rng.getrandbits(32), rng.getrandbits(32) >> rng.randrange(32), c_of(rng.randrange(256), q)])
                            for _ in range(4)], q))
        pixels.append(([c_of(255, 100)] * 4, 100))                  # comes out as 256 before it is stopped
        seen = await run(dut, on, pixels)
        assert not on or seen >= {0, 1, 128, 254, 255}


def test_rast_persp_color():
    build_dir = ROOT / "build" / "cocotb" / "rast_persp_color"
    runner = get_runner("verilator")
    runner.build(
        sources=[ROOT / "sim" / "cocotb" / "tb_persp_color.sv",
                 *(ROOT / "rtl" / "rast" / f"{name}.sv" for name in ("rast_persp_color", "rast_persp", "rast_recip")),
                 *(ROOT / "rtl" / "common" / f"{name}.sv" for name in ("delay_line", "ram_dual_clock"))],
        hdl_toplevel="tb_persp_color",
        build_args=["-Wall"],
        timescale=("1ns", "1ps"),
        build_dir=build_dir,
        always=True,
    )
    runner.test(hdl_toplevel="tb_persp_color", test_module="test_rast_persp_color", build_dir=build_dir, test_dir=build_dir)
