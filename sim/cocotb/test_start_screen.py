"""cocotb test for rtl/video/start_screen.sv, which writes a picture into the memory after a reset.

What it writes is compared with sim/models/start_screen.py, all 76,800 words. The test
plays the memory, which takes a word in some clocks and not in others.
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

import start_screen as model  # noqa: E402


async def reset(dut):
    dut.rst.value = 1
    dut.out_ready.value = 0
    await FallingEdge(dut.clk)
    dut.rst.value = 0


async def picture(dut, ready, most=None):
    """Take words until it says that it is done (or `most` of them). `ready` says for each clock whether the memory takes one.
    A word that is not taken must stay, and from the first word on there is one in every clock."""
    got, waiting = [], None
    for _ in range(400_000):
        take = ready()
        dut.out_ready.value = int(take)
        assert int(dut.busy.value) == 1 and int(dut.done.value) == 0
        if int(dut.out_valid.value):
            word = int(dut.out_addr.value), int(dut.out_data.value)
            assert waiting in (None, word), "a word changed while it waited"
            waiting = word
            if take:
                got.append(word)
                waiting = None
        else:
            assert not got and waiting is None, "a gap"
        await FallingEdge(dut.clk)
        if int(dut.done.value):
            break
        if most and len(got) == most:
            return got
    assert int(dut.busy.value) == 0 and int(dut.out_valid.value) == 0
    for _ in range(20):
        await FallingEdge(dut.clk)
        assert not (int(dut.busy.value) or int(dut.done.value) or int(dut.out_valid.value))
    return got


@cocotb.test()
async def the_whole_picture(dut):
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    rng = random.Random(1)
    want = list(enumerate(model.words()))
    assert len(want) == 320 * 240
    await reset(dut)
    assert await picture(dut, lambda: True) == want
    await reset(dut)
    assert await picture(dut, lambda: rng.random() < 0.6) == want
    # A reset in the middle, and it begins anew.
    await reset(dut)
    assert await picture(dut, lambda: rng.random() < 0.6, most=31_000) == want[:31_000]
    await reset(dut)
    assert await picture(dut, lambda: True) == want


def test_the_picture():
    """What it should look like, said another way: the same from all four corners, the name in the middle."""
    rows = [model.words()[320 * y:320 * (y + 1)] for y in range(240)]
    dot = 15 << 11 | 31 << 5 | 15
    for line in (rows[0], rows[-1], [row[0] for row in rows], [row[-1] for row in rows]):
        half = len(line) // 2
        assert line == line[::-1] and line[:half] == [dot, 0] * (half // 2)
    drawn = [(x, y) for y in range(1, 239) for x in range(1, 319) if rows[y][x]]
    left, right, top, bottom = min(x for x, _y in drawn), max(x for x, _y in drawn), min(y for _x, y in drawn), max(y for _x, y in drawn)
    assert (left, right, top, bottom) == (44, 274, 100, 143)        # (the bar's slant is of 7 pixels: 4 to the left, 3 to the right)
    name = [x for x, y in drawn if y < 128]
    assert min(name) + max(name) == 319
    assert rows[112][48 + 4] == (31 - 8) << 11 | (63 - 8) << 5 | 31                 # the v, in the middle of its height
    # The bar: seven colours, and in each four steps up.
    bar = rows[139][48:272]
    steps = [bar[k] for k in range(4, 224, 8)]
    assert len(set(steps)) == 28 and steps[3] == 0xF800 and steps[27] == 0xFFFF and steps[11] == 0x07E0 and steps[19] == 0x001F


def test_start_screen():
    build_dir = ROOT / "build" / "cocotb" / "start_screen"
    runner = get_runner("verilator")
    runner.build(
        sources=[ROOT / "rtl" / "video" / "start_screen.sv"],
        hdl_toplevel="start_screen",
        build_args=["-Wall"],
        timescale=("1ns", "1ps"),
        build_dir=build_dir,
        always=True,
    )
    runner.test(hdl_toplevel="start_screen", test_module="test_start_screen", build_dir=build_dir, test_dir=build_dir)
