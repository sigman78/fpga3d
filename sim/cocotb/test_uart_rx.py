"""cocotb test for rtl/uart/uart_rx.sv.

A Python UART transmitter drives rxd by time alone, unrelated to the clock, at
the nominal baud rate and at 3 % either side of it. Further tests check that a
noise pulse and a frame with a bad stop bit are both ignored.
"""

import random
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, Timer
from cocotb_tools.runner import get_runner

ROOT = Path(__file__).resolve().parents[2]

CLK_HZ = 25_000_000
BAUD = 1_000_000
CLK_NS = 40
BIT_PS = 1_000_000  # nominal bit time, 25 clocks


async def reset(dut):
    cocotb.start_soon(Clock(dut.clk, CLK_NS, unit="ns").start())
    dut.rst.value = 1
    dut.rxd.value = 1
    await ClockCycles(dut.clk, 3)
    await FallingEdge(dut.clk)
    dut.rst.value = 0
    await Timer(7, unit="ns")  # start driving at an odd phase to the clock


async def transmit(dut, byte, bit_ps=BIT_PS, stop_bit=1):
    for level in [0] + [(byte >> i) & 1 for i in range(8)] + [stop_bit]:
        dut.rxd.value = level
        await Timer(bit_ps, unit="ps")
    dut.rxd.value = 1


async def collect(dut, received):
    while True:
        await FallingEdge(dut.clk)
        if int(dut.valid.value):
            received.append(int(dut.data.value))


@cocotb.test()
@cocotb.parametrize(baud_error=[-0.03, 0.0, 0.03])
async def bytes_back_to_back(dut, baud_error):
    await reset(dut)
    received = []
    cocotb.start_soon(collect(dut, received))

    rng = random.Random(4)
    data = [0x00, 0xFF, 0x55, 0xAA, 0x01, 0x80] + [rng.randrange(256) for _ in range(60)]
    bit_ps = round(BIT_PS / (1 + baud_error))
    for byte in data:
        await transmit(dut, byte, bit_ps)
    await Timer(2 * BIT_PS, unit="ps")

    assert received == data


@cocotb.test()
async def noise_pulse_ignored(dut):
    await reset(dut)
    received = []
    cocotb.start_soon(collect(dut, received))

    dut.rxd.value = 0  # low for a third of a bit: too short to be a start bit
    await Timer(BIT_PS // 3, unit="ps")
    dut.rxd.value = 1
    await Timer(12 * BIT_PS, unit="ps")
    assert received == []

    await transmit(dut, 0x3C)
    await Timer(2 * BIT_PS, unit="ps")
    assert received == [0x3C]


@cocotb.test()
async def bad_stop_bit_dropped(dut):
    await reset(dut)
    received = []
    cocotb.start_soon(collect(dut, received))

    await transmit(dut, 0x77, stop_bit=0)
    await Timer(12 * BIT_PS, unit="ps")
    assert received == []

    await transmit(dut, 0x99)
    await Timer(2 * BIT_PS, unit="ps")
    assert received == [0x99]


def test_uart_rx():
    build_dir = ROOT / "build" / "cocotb" / "uart_rx"
    runner = get_runner("verilator")
    runner.build(
        sources=[ROOT / "rtl" / "uart" / "uart_rx.sv"],
        hdl_toplevel="uart_rx",
        parameters={"CLK_HZ": CLK_HZ, "BAUD": BAUD},
        build_args=["-Wall"],
        build_dir=build_dir,
        always=True,
    )
    runner.test(
        hdl_toplevel="uart_rx",
        test_module="test_uart_rx",
        build_dir=build_dir,
        test_dir=build_dir,
    )
