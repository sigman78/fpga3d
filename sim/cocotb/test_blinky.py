"""cocotb test for rtl/blinky.sv.

`pytest` calls test_blinky(), which builds the design with Verilator and starts
the simulator; the simulator then imports this same module and runs every
@cocotb.test() coroutine in it.
"""

from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge
from cocotb_tools.runner import get_runner

ROOT = Path(__file__).resolve().parents[2]
WIDTH = 12


@cocotb.test()
async def counts_up(dut):
    cocotb.start_soon(Clock(dut.clk, 40, unit="ns").start())  # 25 MHz

    dut.rst.value = 1
    await ClockCycles(dut.clk, 3)
    # Drive and sample on the falling edge, well away from the active edge.
    await FallingEdge(dut.clk)
    dut.rst.value = 0

    for n in range(1, 3 * (1 << WIDTH)):
        await FallingEdge(dut.clk)
        assert dut.led.value == (n >> (WIDTH - 8)) & 0xFF, f"cycle {n}"


def test_blinky():
    build_dir = ROOT / "build" / "cocotb" / "blinky"
    runner = get_runner("verilator")
    runner.build(
        sources=[ROOT / "rtl" / "blinky.sv"],
        hdl_toplevel="blinky",
        parameters={"WIDTH": WIDTH},
        build_args=["-Wall"],
        build_dir=build_dir,
        always=True,
    )
    runner.test(
        hdl_toplevel="blinky",
        test_module="test_blinky",
        build_dir=build_dir,
        test_dir=build_dir,
    )
