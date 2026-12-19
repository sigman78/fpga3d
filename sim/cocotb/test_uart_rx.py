"""cocotb test for rtl/uart/uart_rx.sv.

A Python UART transmitter drives rxd by time alone, unrelated to the clock, at
the nominal baud rate and at 3 % either side of it. Further tests check that a
noise pulse and a frame with a bad stop bit are both ignored.

The tests run twice: at 25 MHz and 1 Mbaud, where a bit is exactly 25 clocks,
and with the board's numbers, 83.33 MHz and 3 Mbaud. There a bit is 27.8
clocks, the receiver counts 28, and so it is 0.8 % slow before the other end
is off at all. `how_far_off` finds the baud rates that still work.
"""

import os

import random
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, Timer
from cocotb_tools.runner import get_runner

ROOT = Path(__file__).resolve().parents[2]

CLK_NS = int(os.environ.get("UART_CLK_NS", "40"))
BAUD = int(os.environ.get("UART_BAUD", "1000000"))
CLK_HZ = round(1e9 / CLK_NS)
BIT_PS = round(1e12 / BAUD)  # nominal bit time: what the other end sends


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
async def how_far_off(dut):
    """The other end's baud rate from 8 % low to 8 % high, in steps of half a
    per cent: for each, bytes back to back, starting anywhere in a clock.
    Everything from 3 % low to 3 % high must work; the test's log says what
    does."""
    await reset(dut)
    received = []
    cocotb.start_soon(collect(dut, received))
    rng = random.Random(5)
    works = []
    for step in range(-16, 17):
        error = step / 200
        bit_ps = round(BIT_PS / (1 + error))
        data = [0x00, 0xFF, 0x55, 0xAA] + [rng.randrange(256) for _ in range(40)]
        del received[:]
        await Timer(rng.randrange(1000 * CLK_NS), unit="ps")      # anywhere in a clock
        for byte in data:
            await transmit(dut, byte, bit_ps)
        await Timer(12 * BIT_PS, unit="ps")                        # the line is quiet: back in step
        if received == data:
            works.append(error)
    dut._log.info(f"{CLK_HZ / 1e6:.2f} MHz, {BAUD} baud: works from {min(works):+.1%} to {max(works):+.1%}")
    assert works == [step / 200 for step in range(round(min(works) * 200), round(max(works) * 200) + 1)], "with a gap"
    assert min(works) <= -0.03 and max(works) >= 0.03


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


def run(clk_ns, baud):
    build_dir = ROOT / "build" / "cocotb" / f"uart_rx_{baud}"
    runner = get_runner("verilator")
    runner.build(
        sources=[ROOT / "rtl" / "uart" / "uart_rx.sv"],
        hdl_toplevel="uart_rx",
        parameters={"CLK_HZ": round(1e9 / clk_ns), "BAUD": baud},
        build_args=["-Wall"],
        build_dir=build_dir,
        always=True,
    )
    runner.test(
        hdl_toplevel="uart_rx",
        test_module="test_uart_rx",
        build_dir=build_dir,
        test_dir=build_dir,
        extra_env={"UART_CLK_NS": str(clk_ns), "UART_BAUD": str(baud)},
    )


def test_uart_rx():
    run(40, 1_000_000)


def test_uart_rx_as_on_the_board():
    run(12, 3_000_000)
