"""cocotb test for rtl/common/fifo_async.sv: two clocks, each side at its own pace.

formal/fifo_async.sby proves the FIFO at 4 words. Here it runs at a real size
with real clock ratios, and the things the proof leaves out are looked at: how
fast it goes, how full the writer finds it, and a reset while one clock
stands still.
"""

import random
from collections import deque
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, RisingEdge, Timer
from cocotb_tools.runner import get_runner

ROOT = Path(__file__).resolve().parents[2]
WIDTH, DEPTH = 8, 64


class Bench:
    def __init__(self, dut, wr_ps, rd_ps, seed=1):
        self.dut, self.rng = dut, random.Random(seed)
        self.sent, self.got = deque(), 0
        self.in_rate = self.out_rate = 1.0
        self.wr_clock = Clock(dut.wr_clk, wr_ps, unit="ps")
        self.rd_clock = Clock(dut.rd_clk, rd_ps, unit="ps")

    async def start(self):
        dut = self.dut
        dut.arst.value = 1
        dut.in_valid.value = dut.in_data.value = dut.out_ready.value = 0
        self.wr_clock.start()
        self.rd_clock.start()
        await Timer(100, unit="ns")
        dut.arst.value = 0
        await Timer(200, unit="ns")
        cocotb.start_soon(self.writer())
        cocotb.start_soon(self.reader())

    async def writer(self):
        dut = self.dut
        while True:
            await FallingEdge(dut.wr_clk)
            valid, data = self.rng.random() < self.in_rate, self.rng.randrange(1 << WIDTH)
            dut.in_valid.value, dut.in_data.value = int(valid), data
            room = int(dut.in_room.value)
            assert room <= DEPTH - len(self.sent), "the writer thinks there is more room than there is"
            assert int(dut.in_ready.value) == (room != 0)
            if valid and room:
                await RisingEdge(dut.wr_clk)
                self.sent.append(data)

    async def reader(self):
        dut = self.dut
        while True:
            await FallingEdge(dut.rd_clk)
            ready = self.rng.random() < self.out_rate
            dut.out_ready.value = int(ready)
            if int(dut.out_valid.value) and ready:
                data = int(dut.out_data.value)
                await RisingEdge(dut.rd_clk)
                assert self.sent, "a word out of an empty FIFO"
                assert data == self.sent.popleft(), "wrong word or wrong order"
                self.got += 1


# The link's two clocks both ways, nearly equal ones (which slide past each other), and extremes.
@cocotb.test()
@cocotb.parametrize(clocks=[(16666, 12000), (12000, 16666), (10000, 10006), (3000, 40000), (40000, 3000)])
async def traffic(dut, clocks):
    wr_ps, rd_ps = clocks
    bench = Bench(dut, wr_ps, rd_ps)
    await bench.start()
    for in_rate, out_rate in [(1.0, 1.0), (1.0, 0.2), (0.2, 1.0), (0.5, 0.5)]:
        bench.in_rate, bench.out_rate = in_rate, out_rate
        before = bench.got
        await Timer(1500 * max(clocks), unit="ps")
        moved = bench.got - before
        if in_rate == out_rate == 1.0:
            assert moved >= 1500 - DEPTH, f"{moved} words in 1500 clocks of the slower side"
    bench.in_rate, bench.out_rate = 0.0, 1.0
    await Timer(3 * DEPTH * max(clocks), unit="ps")
    assert not bench.sent, "words left inside"
    assert int(dut.in_room.value) == DEPTH


@cocotb.test()
@cocotb.parametrize(stopped=["wr", "rd"])
async def reset_with_one_clock_standing_still(dut, stopped):
    """The words inside are gone at once, and nothing old comes out when the
    clock starts again."""
    bench = Bench(dut, 16666, 12000)
    await bench.start()
    bench.out_rate = 0.3
    await Timer(3, unit="us")
    clock = bench.wr_clock if stopped == "wr" else bench.rd_clock
    clock.stop()
    dut.in_valid.value = 0
    await Timer(500, unit="ns")
    bench.in_rate = bench.out_rate = 0.0
    await Timer(50, unit="ns")
    dut.arst.value = 1
    await Timer(5, unit="ns")
    dut.arst.value = 0
    bench.sent.clear()
    assert int(dut.out_valid.value) == 0
    await Timer(500, unit="ns")
    bench.sent.clear()
    assert int(dut.in_room.value) == DEPTH and int(dut.out_valid.value) == 0
    clock.start()
    await Timer(500, unit="ns")
    assert int(dut.in_room.value) == DEPTH and int(dut.out_valid.value) == 0
    bench.in_rate = bench.out_rate = 0.8
    before = bench.got
    await Timer(5, unit="us")
    assert bench.got > before + 100


def test_fifo_async():
    build_dir = ROOT / "build" / "cocotb" / "fifo_async"
    rtl = ROOT / "rtl" / "common"
    runner = get_runner("verilator")
    runner.build(
        sources=[ROOT / "formal" / "fifo_async_tb.sv", rtl / "fifo_async.sv", rtl / "ram_dual_clock.sv",
                 rtl / "reset_sync.sv"],
        hdl_toplevel="fifo_async_tb",
        parameters={"WIDTH": WIDTH, "DEPTH": DEPTH},
        build_args=["-Wall"],
        build_dir=build_dir,
        timescale=("1ns", "1ps"),
        always=True,
    )
    runner.test(hdl_toplevel="fifo_async_tb", test_module="test_fifo_async", build_dir=build_dir, test_dir=build_dir)
