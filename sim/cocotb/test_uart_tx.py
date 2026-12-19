"""cocotb test for rtl/uart/uart_tx.sv.

A Python UART receiver decodes the txd line by time alone (it knows the baud
rate, not the clock), while the test feeds bytes through the valid/ready
handshake as fast as the transmitter takes them.
"""

import random
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, Timer, ValueChange
from cocotb.utils import get_sim_time
from cocotb_tools.runner import get_runner

ROOT = Path(__file__).resolve().parents[2]

CLK_HZ = 25_000_000
BAUD = 1_000_000
CLK_NS = 40
BIT_NS = 1000  # 25 clocks


async def reset(dut):
    cocotb.start_soon(Clock(dut.clk, CLK_NS, unit="ns").start())
    dut.rst.value = 1
    dut.valid.value = 0
    dut.data.value = 0
    await ClockCycles(dut.clk, 3)
    await FallingEdge(dut.clk)
    dut.rst.value = 0


async def send(dut, byte):
    """Offer one byte and return once the transmitter has taken it."""
    dut.data.value = byte
    dut.valid.value = 1
    while not int(dut.ready.value):
        await FallingEdge(dut.clk)
    await FallingEdge(dut.clk)  # the rising edge in between did the transfer
    dut.valid.value = 0


async def receive(dut, received, start_times):
    """UART receiver model: sample txd in the middle of each bit."""
    while True:
        await FallingEdge(dut.txd)
        start_times.append(round(get_sim_time("ns")))
        await Timer(BIT_NS // 2, unit="ns")
        assert int(dut.txd.value) == 0, "start bit"
        byte = 0
        for i in range(8):
            await Timer(BIT_NS, unit="ns")
            byte |= int(dut.txd.value) << i
        await Timer(BIT_NS, unit="ns")
        assert int(dut.txd.value) == 1, "stop bit"
        received.append(byte)


@cocotb.test()
async def bytes_back_to_back(dut):
    await reset(dut)
    assert int(dut.txd.value) == 1, "line idles high"

    received, start_times = [], []
    cocotb.start_soon(receive(dut, received, start_times))

    rng = random.Random(3)
    data = [0x00, 0xFF, 0x55, 0xAA, 0x01, 0x80] + [rng.randrange(256) for _ in range(40)]
    for byte in data:
        await send(dut, byte)
    await Timer(11 * BIT_NS, unit="ns")  # let the last byte finish

    assert received == data
    # With a byte always waiting, each frame starts exactly 10 bit times after
    # the previous one: no gap and no overlap.
    gaps = {b - a for a, b in zip(start_times, start_times[1:])}
    assert gaps == {10 * BIT_NS}, f"frame spacing {gaps}"


@cocotb.test()
async def bit_timing(dut):
    """0x55 toggles the line on every bit, so every bit's length can be measured."""
    await reset(dut)

    edges = []

    async def record():
        while True:
            await ValueChange(dut.txd)
            edges.append(round(get_sim_time("ns")))

    cocotb.start_soon(record())
    await send(dut, 0x55)
    await Timer(11 * BIT_NS, unit="ns")

    assert len(edges) == 10  # start, eight alternating data bits, stop
    assert {b - a for a, b in zip(edges, edges[1:])} == {BIT_NS}


@cocotb.test()
async def ready_low_while_sending(dut):
    await reset(dut)
    assert int(dut.ready.value) == 1
    await send(dut, 0xA5)
    busy_clocks = 0
    while not int(dut.ready.value):
        busy_clocks += 1
        await FallingEdge(dut.clk)
    # ready returns for the last clock of the stop bit, so a waiting byte can
    # follow without a gap.
    assert busy_clocks == 10 * BIT_NS // CLK_NS - 1
    assert int(dut.txd.value) == 1


def test_uart_tx():
    build_dir = ROOT / "build" / "cocotb" / "uart_tx"
    runner = get_runner("verilator")
    runner.build(
        sources=[ROOT / "rtl" / "uart" / "uart_tx.sv"],
        hdl_toplevel="uart_tx",
        parameters={"CLK_HZ": CLK_HZ, "BAUD": BAUD},
        build_args=["-Wall"],
        build_dir=build_dir,
        always=True,
    )
    runner.test(
        hdl_toplevel="uart_tx",
        test_module="test_uart_tx",
        build_dir=build_dir,
        test_dir=build_dir,
    )
