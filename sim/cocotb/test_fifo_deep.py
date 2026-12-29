"""cocotb test for rtl/common/fifo_deep.sv.

formal/fifo_deep.sby proves it at 4 words. Here it runs at 64 words and at the
size the design has, 32768, checked clock by clock against a Python deque:
filled to the last place and drained, the pointers around their end more than
once, and random traffic at several paces.
"""

import os
import random
from collections import deque
from pathlib import Path

import cocotb
import pytest
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge
from cocotb_tools.runner import get_runner

ROOT = Path(__file__).resolve().parents[2]

DEPTH = int(os.environ.get("FIFO_DEEP_DEPTH", 64))
HOLDS = DEPTH + 8               # the RAMs, and what is read ahead


class Bench:
    def __init__(self, dut, seed):
        self.dut, self.rng = dut, random.Random(seed)
        self.inside, self.pushed, self.popped, self.most = deque(), 0, 0, 0

    async def start(self):
        dut = self.dut
        cocotb.start_soon(Clock(dut.clk, 12, unit="ns").start())
        dut.rst.value = 1
        dut.in_valid.value = dut.in_data.value = dut.out_ready.value = 0
        await ClockCycles(dut.clk, 3)
        await FallingEdge(dut.clk)
        dut.rst.value = 0

    async def run(self, clocks, in_rate, out_rate):
        """So many clocks with a word offered, and one taken, at these rates."""
        dut, rng, inside = self.dut, self.rng, self.inside
        for _ in range(clocks):
            valid, ready, data = rng.random() < in_rate, rng.random() < out_rate, rng.randrange(256)
            dut.in_valid.value, dut.in_data.value, dut.out_ready.value = int(valid), data, int(ready)
            # Both come from flip-flops: read now, they are what the edge will see.
            if ready and int(dut.out_valid.value):
                assert inside, "a word is offered when there is none"
                assert int(dut.out_data.value) == inside.popleft(), "the wrong word"
                self.popped += 1
            if valid and int(dut.in_ready.value):
                inside.append(data)
                self.pushed += 1
            self.most = max(self.most, len(inside))
            await FallingEdge(dut.clk)


@cocotb.test()
async def fills_and_drains(dut):
    """Nobody takes anything: it takes HOLDS words and no more. Then all of them come out, one a clock. Twice, so that the addresses go around."""
    bench = Bench(dut, 1)
    await bench.start()
    for _ in range(2):
        await bench.run(HOLDS + 20, 1, 0)
        assert len(bench.inside) == HOLDS and not int(dut.in_ready.value)
        before = bench.popped
        await bench.run(HOLDS, 0, 1)
        assert bench.popped - before == HOLDS and not bench.inside
        await bench.run(10, 0, 1)
        assert not int(dut.out_valid.value) and int(dut.in_ready.value)


@cocotb.test()
async def one_word_a_clock(dut):
    bench = Bench(dut, 2)
    await bench.start()
    await bench.run(3000, 1, 1)
    assert bench.pushed >= 2999 and bench.popped >= 2992


@cocotb.test()
async def one_word_comes_out_soon(dut):
    """A single word does not wait for a second one, and takes 6 clocks."""
    bench = Bench(dut, 3)
    await bench.start()
    await bench.run(5, 0, 1)
    for _ in range(20):
        await bench.run(1, 1, 1)
        await bench.run(5, 0, 1)
        assert bench.inside
        await bench.run(1, 0, 1)
        assert not bench.inside


@cocotb.test()
async def random_traffic(dut):
    bench = Bench(dut, 4)
    await bench.start()
    for in_rate, out_rate in [(0.9, 0.3), (0.3, 0.9), (0.5, 0.5), (1, 0.8), (0.8, 1), (0.05, 1), (1, 0.05)] * 3:
        await bench.run(700, in_rate, out_rate)
    await bench.run(HOLDS + 20, 0, 1)
    assert not bench.inside and bench.pushed == bench.popped > 5000
    assert DEPTH > 64 or bench.most in (HOLDS - 1, HOLDS)


@pytest.mark.parametrize("depth", [64, 32768])
def test_fifo_deep(depth):
    build_dir = ROOT / "build" / "cocotb" / f"fifo_deep_{depth}"
    common = ROOT / "rtl" / "common"
    runner = get_runner("verilator")
    runner.build(
        sources=[common / f"{name}.sv" for name in ("fifo_deep", "fifo_sync", "ram_dual_clock", "promise")],
        hdl_toplevel="fifo_deep",
        parameters={"WIDTH": 8, "DEPTH": depth},
        build_args=["-Wall", "--assert"],
        build_dir=build_dir,
        always=True,
    )
    runner.test(hdl_toplevel="fifo_deep", test_module="test_fifo_deep", build_dir=build_dir, test_dir=build_dir, extra_env={"FIFO_DEEP_DEPTH": str(depth)})
