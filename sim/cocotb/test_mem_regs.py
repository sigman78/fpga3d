"""cocotb test for rtl/mem/mem_regs.sv, with the SDRAM controller and model behind it.

Top level is sim/cocotb/tb_mem.sv. The test plays the host bridge: it puts a
request on the register bus and holds it until bus_ready, as the bridge does.
"""

import random
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, Timer
from cocotb_tools.runner import get_runner

ROOT = Path(__file__).resolve().parents[2]

MEM_ADDR, MEM_DATA, MEM_STATUS = 0x00, 0x04, 0x08


class Bus:
    def __init__(self, dut):
        self.dut = dut

    async def start(self):
        dut = self.dut
        cocotb.start_soon(Clock(dut.clk, 40, unit="ns").start())
        dut.rst.value = 1
        dut.bus_valid.value = 0
        dut.bus_write.value = 0
        dut.bus_addr.value = 0
        dut.bus_wdata.value = 0
        await ClockCycles(dut.clk, 3)
        await FallingEdge(dut.clk)
        dut.rst.value = 0

    async def _access(self, write, addr, data=0):
        dut = self.dut
        dut.bus_valid.value = 1
        dut.bus_write.value = int(write)
        dut.bus_addr.value = addr
        dut.bus_wdata.value = data
        clocks = 0
        while True:
            # bus_ready depends on the request itself, not only on registers,
            # so give the simulator a moment to work it out before looking.
            await Timer(1, unit="ns")
            if int(dut.bus_ready.value):
                break
            await FallingEdge(dut.clk)
            clocks += 1
            assert clocks < 10_000, "bus access never completed"
        value = int(dut.bus_rdata.value)
        await FallingEdge(dut.clk)  # the rising edge in between completed the access
        dut.bus_valid.value = 0
        return value

    async def write(self, addr, data):
        await self._access(True, addr, data)

    async def read(self, addr):
        return await self._access(False, addr)


@cocotb.test()
async def waits_for_start_up(dut):
    """An access made straight after reset is held until the SDRAM is ready."""
    bus = Bus(dut)
    await bus.start()
    assert await bus.read(MEM_STATUS) == 0
    await bus.write(MEM_ADDR, 0x000010)
    await bus.write(MEM_DATA, 0xBEEF)      # takes about 200 us
    assert await bus.read(MEM_STATUS) == 1
    await bus.write(MEM_ADDR, 0x000010)
    assert await bus.read(MEM_DATA) == 0xBEEF
    assert int(dut.model_errors.value) == 0


@cocotb.test()
async def sequential_and_scattered(dut):
    bus = Bus(dut)
    await bus.start()
    rng = random.Random(2)

    # A run of words: set the address once, it steps by itself.
    base = 0x3FFFF8  # crosses from bank 0 into bank 1
    words = [rng.getrandbits(16) for _ in range(24)]
    await bus.write(MEM_ADDR, base)
    for word in words:
        await bus.write(MEM_DATA, 0xABCD0000 | word)  # upper half is ignored
    assert await bus.read(MEM_ADDR) == base + len(words)

    await bus.write(MEM_ADDR, base)
    back = [await bus.read(MEM_DATA) for _ in words]
    assert back == words
    assert await bus.read(MEM_ADDR) == base + len(words)

    # Single words at scattered addresses, reads and writes mixed.
    stored = {}
    for _ in range(60):
        addr = rng.choice([0x000000, 0xFFFFFF, 0x123456, 0x800000, 0x0001FF, 0x000200])
        await bus.write(MEM_ADDR, addr)
        if addr in stored and rng.random() < 0.5:
            assert await bus.read(MEM_DATA) == stored[addr]
        else:
            stored[addr] = rng.getrandbits(16)
            await bus.write(MEM_DATA, stored[addr])

    # The address wraps at the end of memory.
    await bus.write(MEM_ADDR, 0xFFFFFF)
    assert await bus.read(MEM_DATA) == stored[0xFFFFFF]
    assert await bus.read(MEM_ADDR) == 0
    assert int(dut.model_errors.value) == 0


def test_mem_regs():
    build_dir = ROOT / "build" / "cocotb" / "mem_regs"
    runner = get_runner("verilator")
    runner.build(
        sources=[
            ROOT / "sim" / "cocotb" / "tb_mem.sv",
            ROOT / "rtl" / "mem" / "mem_regs.sv",
            ROOT / "rtl" / "mem" / "sdram_ctrl.sv",
            ROOT / "rtl" / "mem" / "mem_same_row.sv",
            ROOT / "rtl" / "common" / "promise.sv",
            ROOT / "sim" / "models" / "sdram_model.sv",
        ],
        hdl_toplevel="tb_mem",
        build_args=["-Wall"],
        timescale=("1ns", "1ps"),
        build_dir=build_dir,
        always=True,
    )
    runner.test(
        hdl_toplevel="tb_mem",
        test_module="test_mem_regs",
        build_dir=build_dir,
        test_dir=build_dir,
    )
