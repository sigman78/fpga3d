"""cocotb test for rtl/video/test_pattern.sv.

The module is combinational, so there is no clock: set x, y and de, let the
simulator settle, and compare the colour with a Python description of the same
picture. Full rows and columns are sampled around every boundary in the pattern.
"""

from pathlib import Path

import cocotb
from cocotb.triggers import Timer
from cocotb_tools.runner import get_runner

ROOT = Path(__file__).resolve().parents[2]

W, H = 640, 480
RAMP_Y = H * 2 // 3
RAMP_H = (H - RAMP_Y) // 4


def reference(x, y):
    """Expected (r, g, b) at visible pixel (x, y)."""
    if x in (0, W - 1) or y in (0, H - 1):
        return (255, 255, 255)
    if y < RAMP_Y:
        bar = x // (W // 8)  # white, yellow, cyan, green, magenta, red, blue, black
        return (0 if bar & 2 else 255, 0 if bar & 4 else 255, 0 if bar & 1 else 255)
    ramp = x & 0xFF
    strip = (y - RAMP_Y) // RAMP_H
    return [(ramp, 0, 0), (0, ramp, 0), (0, 0, ramp), (ramp, ramp, ramp)][strip]


async def colour_at(dut, x, y, de):
    dut.x.value = x
    dut.y.value = y
    dut.de.value = de
    await Timer(1, unit="ns")
    return (int(dut.r.value), int(dut.g.value), int(dut.b.value))


@cocotb.test()
async def matches_reference(dut):
    rows = [0, 1, 2, 160, 318, 319, 320, 321, 359, 360, 399, 400, 439, 440, 478, 479]
    cols = [0, 1, 79, 80, 159, 160, 255, 256, 319, 320, 559, 560, 638, 639]
    points = {(x, y) for y in rows for x in range(W)} | {(x, y) for x in cols for y in range(H)}
    for x, y in sorted(points):
        assert await colour_at(dut, x, y, de=1) == reference(x, y), f"pixel ({x}, {y})"


@cocotb.test()
async def black_when_blanked(dut):
    for x, y in [(0, 0), (100, 100), (300, 400), (639, 479), (700, 500)]:
        assert await colour_at(dut, x, y, de=0) == (0, 0, 0), f"pixel ({x}, {y})"


def test_test_pattern():
    build_dir = ROOT / "build" / "cocotb" / "test_pattern"
    runner = get_runner("verilator")
    runner.build(
        sources=[ROOT / "rtl" / "video" / "test_pattern.sv"],
        hdl_toplevel="test_pattern",
        build_args=["-Wall"],
        build_dir=build_dir,
        always=True,
    )
    runner.test(
        hdl_toplevel="test_pattern",
        test_module="test_test_pattern",
        build_dir=build_dir,
        test_dir=build_dir,
    )
