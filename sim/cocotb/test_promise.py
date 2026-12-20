"""cocotb test for rtl/common/promise.sv: a rule for a module's user, which is
an assumption in a proof and a check in simulation.

The check is only worth something if a broken rule stops a simulation. That
depends on the simulator's settings (Verilator checks assertions unless told
`--no-assert`) and so could be lost without anything failing. Here a rule is
broken on purpose, and the simulation must stop in that clock and name the
rule; and it must not stop for a rule that is kept, one that is broken
during reset, or one whose check a test has switched off.
"""

from pathlib import Path

import cocotb
import pytest
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge
from cocotb_tools.runner import get_runner

ROOT = Path(__file__).resolve().parents[2]

WENT_ON = "the simulation went on after the rule was broken"


async def start(dut):
    cocotb.start_soon(Clock(dut.clk, 40, unit="ns").start())
    dut.rst.value = 1
    dut.kept.value = 1
    dut.off.value = 0
    await ClockCycles(dut.clk, 3)
    await FallingEdge(dut.clk)
    dut.rst.value = 0


@cocotb.test()
async def nothing_to_stop_for(dut):
    await start(dut)
    await ClockCycles(dut.clk, 20)                # kept

    await FallingEdge(dut.clk)
    dut.rst.value = 1                             # broken during reset: no rule holds then
    dut.kept.value = 0
    await ClockCycles(dut.clk, 5)
    await FallingEdge(dut.clk)
    dut.kept.value = 1
    dut.rst.value = 0
    await ClockCycles(dut.clk, 5)

    await FallingEdge(dut.clk)
    dut.off.value = 1                             # broken with its check switched off by the test
    dut.kept.value = 0
    await ClockCycles(dut.clk, 5)
    await FallingEdge(dut.clk)
    dut.kept.value = 1
    dut.off.value = 0
    await ClockCycles(dut.clk, 5)


@cocotb.test()
async def a_broken_rule(dut):
    """Never finishes: the simulation is stopped at the first clock edge
    after the rule is broken."""
    await start(dut)
    await ClockCycles(dut.clk, 10)
    await FallingEdge(dut.clk)
    dut.kept.value = 0
    await ClockCycles(dut.clk, 3)
    assert False, WENT_ON


def test_promise():
    build_dir = ROOT / "build" / "cocotb" / "promise"
    runner = get_runner("verilator")
    runner.build(
        sources=[ROOT / "rtl" / "common" / "promise.sv"],
        hdl_toplevel="promise",
        build_args=["-Wall"],
        build_dir=build_dir,
        always=True,
    )
    common = dict(hdl_toplevel="promise", test_module="test_promise", build_dir=build_dir, test_dir=build_dir)
    runner.test(test_filter="nothing_to_stop_for", **common)

    log = build_dir / "a_broken_rule.log"
    with pytest.raises((RuntimeError, SystemExit)):
        runner.test(test_filter="a_broken_rule", log_file=log, **common)
    said = log.read_text()
    assert "Assertion failed in promise" in said, said[-2000:]
    assert WENT_ON not in said
    # Stopped at the first rising edge after the rule was broken. Rising
    # edges are at multiples of 40 ns; the reset's three end at 80, ten more
    # at 480, the rule is broken at the falling edge at 500.
    assert "[520000] %Error: promise.sv" in said, said[-2000:]
