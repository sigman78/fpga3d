"""cocotb test for rtl/video/fb_regs.sv.

The test plays the host bridge on the register bus and the scan-out on the
`overrun` input.
"""

from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, Timer
from cocotb_tools.runner import get_runner

ROOT = Path(__file__).resolve().parents[2]

FB_CTRL, FB_BASE, FB_STATUS, FB_SIZE = 0x00, 0x04, 0x08, 0x0C


async def start(dut):
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    dut.rst.value = 1
    dut.bus_valid.value = 0
    dut.bus_write.value = 0
    dut.bus_addr.value = 0
    dut.bus_wdata.value = 0
    dut.overrun.value = 0
    dut.start_there.value = 0
    await ClockCycles(dut.clk, 3)
    await FallingEdge(dut.clk)
    dut.rst.value = 0


async def access(dut, write, addr, data=0, overrun=0):
    """One bus access, set up at a falling edge and done by the next one.
    `overrun` is given in the same clock."""
    dut.bus_valid.value = 1
    dut.bus_write.value = int(write)
    dut.bus_addr.value = addr
    dut.bus_wdata.value = data
    dut.overrun.value = overrun
    await Timer(1, unit="ns")
    assert int(dut.bus_ready.value) == 1
    value = int(dut.bus_rdata.value)
    await FallingEdge(dut.clk)
    dut.bus_valid.value = 0
    dut.overrun.value = 0
    return value


async def write(dut, addr, data, overrun=0):
    await access(dut, True, addr, data, overrun)


async def read(dut, addr):
    return await access(dut, False, addr)


@cocotb.test()
async def after_reset(dut):
    await start(dut)
    assert await read(dut, FB_CTRL) == 0
    assert await read(dut, FB_BASE) == 0
    assert await read(dut, FB_STATUS) == 0
    assert await read(dut, FB_SIZE) == (240 << 16) | 320
    assert await read(dut, 0x10) == 0
    assert int(dut.show.value) == 0


@cocotb.test()
async def control_and_base(dut):
    await start(dut)
    await write(dut, FB_BASE, 0xFFABCDEF)
    assert await read(dut, FB_BASE) == 0xABCDEF, "24 bits kept"
    assert int(dut.base.value) == 0xABCDEF
    assert int(dut.show.value) == 0

    await write(dut, FB_CTRL, 0xFFFFFFFF)
    assert await read(dut, FB_CTRL) == 1
    assert int(dut.show.value) == 1
    assert await read(dut, FB_BASE) == 0xABCDEF, "other registers untouched"

    await write(dut, FB_CTRL, 0xFFFFFFFE)
    assert int(dut.show.value) == 0

    # Read-only and unused addresses change nothing.
    await write(dut, FB_SIZE, 0x12345678)
    await write(dut, 0x10, 0xFFFFFFFF)
    assert await read(dut, FB_SIZE) == (240 << 16) | 320
    assert await read(dut, FB_CTRL) == 0
    assert await read(dut, FB_BASE) == 0xABCDEF
    assert await read(dut, FB_STATUS) == 0

    # A read is not a write, and nothing happens without bus_valid.
    dut.bus_write.value = 1
    dut.bus_addr.value = FB_BASE
    dut.bus_wdata.value = 0x111111
    await ClockCycles(dut.clk, 2)
    await FallingEdge(dut.clk)
    assert await read(dut, FB_BASE) == 0xABCDEF


@cocotb.test()
async def the_start_screen_comes_on(dut):
    """The framebuffer is shown when the start screen is in it, unless the PC has said before what to show."""
    async def there():
        dut.start_there.value = 1
        await FallingEdge(dut.clk)
        dut.start_there.value = 0

    await start(dut)
    await write(dut, FB_BASE, 0x1234)       # another register does not count
    assert await read(dut, FB_CTRL) == 0
    await there()
    assert await read(dut, FB_CTRL) == 1 and int(dut.show.value) == 1
    await write(dut, FB_CTRL, 0)
    assert await read(dut, FB_CTRL) == 0

    for value in (0, 1):
        dut.rst.value = 1
        await FallingEdge(dut.clk)
        dut.rst.value = 0
        assert await read(dut, FB_CTRL) == 0
        await write(dut, FB_CTRL, value)
        await there()
        assert await read(dut, FB_CTRL) == value

    # In the very clock in which the PC writes: the PC's.
    dut.rst.value = 1
    await FallingEdge(dut.clk)
    dut.rst.value = 0
    dut.start_there.value = 1
    await write(dut, FB_CTRL, 0)
    dut.start_there.value = 0
    assert await read(dut, FB_CTRL) == 0


@cocotb.test()
async def late_flag(dut):
    await start(dut)

    # One clock of `overrun` sets the flag, and it stays.
    dut.overrun.value = 1
    await FallingEdge(dut.clk)
    dut.overrun.value = 0
    await ClockCycles(dut.clk, 5)
    await FallingEdge(dut.clk)
    assert await read(dut, FB_STATUS) == 1
    assert await read(dut, FB_STATUS) == 1, "reading does not clear it"

    # Writing 0 does not clear it; writing 1 does; other registers don't.
    await write(dut, FB_STATUS, 0xFFFFFFFE)
    assert await read(dut, FB_STATUS) == 1
    await write(dut, FB_CTRL, 1)
    await write(dut, FB_BASE, 1)
    assert await read(dut, FB_STATUS) == 1
    await write(dut, FB_STATUS, 1)
    assert await read(dut, FB_STATUS) == 0

    # A late line in the very clock of the clear is not lost.
    dut.overrun.value = 1
    await FallingEdge(dut.clk)
    dut.overrun.value = 0
    await write(dut, FB_STATUS, 1, overrun=1)
    assert await read(dut, FB_STATUS) == 1
    await write(dut, FB_STATUS, 1)
    assert await read(dut, FB_STATUS) == 0


def test_fb_regs():
    build_dir = ROOT / "build" / "cocotb" / "fb_regs"
    runner = get_runner("verilator")
    runner.build(
        sources=[ROOT / "rtl" / "video" / "fb_regs.sv"],
        hdl_toplevel="fb_regs",
        build_args=["-Wall"],
        timescale=("1ns", "1ps"),
        build_dir=build_dir,
        always=True,
    )
    runner.test(
        hdl_toplevel="fb_regs",
        test_module="test_fb_regs",
        build_dir=build_dir,
        test_dir=build_dir,
    )
