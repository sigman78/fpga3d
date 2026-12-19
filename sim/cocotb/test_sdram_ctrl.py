"""cocotb test for rtl/mem/sdram_ctrl.sv against sim/models/sdram_model.sv.

Top level is sim/cocotb/tb_sdram.sv. The model checks every command against
the datasheet times in nanoseconds and counts violations; each test here ends
by requiring that count to be zero, on top of checking the data.

The whole set runs twice: at 25 MHz with CAS latency 2 (the board today, where
nearly every wait is a single clock) and at 100 MHz with CAS latency 3 (where
the waits are several clocks each).
"""

import os
import random
from pathlib import Path

import cocotb
import pytest
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge
from cocotb.utils import get_sim_time
from cocotb_tools.runner import get_runner

ROOT = Path(__file__).resolve().parents[2]

CLK_HZ = int(os.environ.get("SDRAM_CLK_HZ", "25000000"))
CLK_PS = round(1e12 / CLK_HZ)

# Clocks from one accepted request to the next when requests never pause,
# (read, write), worked out by hand from the datasheet times.
CLOCKS_PER_ACCESS = {25_000_000: (3, 4), 100_000_000: (8, 8)}


class Bench:
    def __init__(self, dut):
        self.dut = dut
        self.answers = []  # read data, in the order it came back

    async def start(self):
        dut = self.dut
        cocotb.start_soon(Clock(dut.clk, CLK_PS, unit="ps").start())
        dut.rst.value = 1
        dut.req_valid.value = 0
        dut.req_write.value = 0
        dut.req_addr.value = 0
        dut.req_wdata.value = 0
        await ClockCycles(dut.clk, 3)
        await FallingEdge(dut.clk)
        dut.rst.value = 0

    async def wait_init(self):
        while not int(self.dut.init_done.value):
            await ClockCycles(self.dut.clk, 100)
        await FallingEdge(self.dut.clk)

    async def step(self, request=None):
        """One clock. `request` is None, ("W", addr, data) or ("R", addr).
        Returns True if the request was taken."""
        dut = self.dut
        dut.req_valid.value = int(request is not None)
        if request is not None:
            dut.req_write.value = int(request[0] == "W")
            dut.req_addr.value = request[1]
            dut.req_wdata.value = request[2] if request[0] == "W" else 0
        taken = request is not None and bool(int(dut.req_ready.value))
        if int(dut.rsp_valid.value):
            self.answers.append(int(dut.rsp_rdata.value))
        await FallingEdge(dut.clk)
        return taken

    async def do(self, request):
        """Offer a request until it is taken; returns the clocks that took."""
        clocks = 1
        while not await self.step(request):
            clocks += 1
        return clocks

    async def drain(self):
        for _ in range(12):
            await self.step()

    def check_model(self):
        assert int(self.dut.model_errors.value) == 0, "the SDRAM model reported timing or protocol errors"


@cocotb.test()
async def start_up(dut):
    bench = Bench(dut)
    await bench.start()
    released = get_sim_time("ns")
    while not int(dut.init_done.value):
        await ClockCycles(dut.clk, 1)
    took_us = (get_sim_time("ns") - released) / 1000
    dut._log.info("start-up sequence took %.1f us", took_us)
    assert 200 <= took_us < 215
    await ClockCycles(dut.clk, 50)
    bench.check_model()


@cocotb.test()
async def address_corners(dut):
    """One value per address at the corners of the address space and at each
    single address bit: bank, row and column bits must all reach the chip."""
    bench = Bench(dut)
    await bench.start()
    await bench.wait_init()

    addrs = [0x000000, 0x000001, 0x0001FF, 0x000200, 0x3FFFFF, 0x400000, 0xBFFFFF, 0xC00000, 0xFFFFFF]
    addrs += [1 << bit for bit in range(1, 24) if (1 << bit) not in addrs]
    rng = random.Random(5)
    values = {addr: rng.getrandbits(16) for addr in addrs}

    for addr in addrs:
        await bench.do(("W", addr, values[addr]))
    for addr in addrs:
        await bench.do(("R", addr))
    await bench.drain()

    assert bench.answers == [values[addr] for addr in addrs]
    bench.check_model()


@cocotb.test()
@cocotb.parametrize(rate=[1.0, 0.5, 0.05])
async def random_traffic(dut, rate):
    """Random reads and writes for 0.6 ms, long enough for many refreshes."""
    bench = Bench(dut)
    await bench.start()
    await bench.wait_init()

    rng = random.Random(9)
    pool = [rng.getrandbits(24) for _ in range(40)] + [0x000000, 0xFFFFFF]
    stored, expect = {}, []
    reads = writes = 0
    request = None
    for _ in range(600_000_000 // CLK_PS):
        if request is None and rng.random() < rate:
            addr = rng.choice(pool)
            if addr in stored and rng.random() < 0.5:
                request = ("R", addr)
            else:
                request = ("W", addr, rng.getrandbits(16))
        if await bench.step(request):
            if request[0] == "W":
                stored[request[1]] = request[2]
                writes += 1
            else:
                expect.append(stored[request[1]])
                reads += 1
            request = None
    await bench.drain()

    dut._log.info("%d writes, %d reads", writes, reads)
    assert reads > 50 and writes > 50
    assert bench.answers == expect
    bench.check_model()


@cocotb.test()
async def throughput(dut):
    bench = Bench(dut)
    await bench.start()
    await bench.wait_init()
    read_clocks, write_clocks = CLOCKS_PER_ACCESS[CLK_HZ]

    count = 400
    clocks = 0
    for n in range(count):
        clocks += await bench.do(("W", 0x123400 + n, n ^ 0x5A5A))
    per_write = clocks / count
    clocks = 0
    for n in range(count):
        clocks += await bench.do(("R", 0x123400 + n))
    per_read = clocks / count
    await bench.drain()

    dut._log.info("%.2f clocks per write, %.2f clocks per read (refreshes included)", per_write, per_read)
    assert bench.answers == [n ^ 0x5A5A for n in range(count)]
    # A few percent on top for the refreshes that slip in between.
    assert write_clocks <= per_write < write_clocks * 1.06
    assert read_clocks <= per_read < read_clocks * 1.06
    bench.check_model()


@pytest.mark.parametrize("clk_hz,cas_latency", [(25_000_000, 2), (100_000_000, 3)])
def test_sdram_ctrl(clk_hz, cas_latency):
    build_dir = ROOT / "build" / "cocotb" / f"sdram_ctrl_{clk_hz // 1_000_000}mhz"
    runner = get_runner("verilator")
    runner.build(
        sources=[
            ROOT / "sim" / "cocotb" / "tb_sdram.sv",
            ROOT / "rtl" / "mem" / "sdram_ctrl.sv",
            ROOT / "sim" / "models" / "sdram_model.sv",
        ],
        hdl_toplevel="tb_sdram",
        parameters={"CLK_HZ": clk_hz, "CAS_LATENCY": cas_latency},
        build_args=["-Wall"],
        timescale=("1ns", "1ps"),
        build_dir=build_dir,
        always=True,
    )
    runner.test(
        hdl_toplevel="tb_sdram",
        test_module="test_sdram_ctrl",
        build_dir=build_dir,
        test_dir=build_dir,
        extra_env={"SDRAM_CLK_HZ": str(clk_hz)},
    )
