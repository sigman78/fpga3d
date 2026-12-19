"""cocotb test for rtl/video/dvi_out.sv: encoders plus serialiser, two clocks.

A Python model of a DVI receiver watches the serial output. Like a real one it
knows nothing about the transmitter's internals: it collects the bits, finds
the symbol boundary by looking for control symbols, decodes, and the test then
checks that every pixel and every blanking symbol arrived once and in order.

The test is repeated with different phases between the pixel clock and the
serialiser clock, because the hand-over between the two clock domains must not
depend on it.
"""

import random
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, RisingEdge, Timer
from cocotb.utils import get_sim_time
from cocotb_tools.runner import get_runner

import tmds_model

ROOT = Path(__file__).resolve().parents[2]

T_SHIFT_NS = 8
T_PIX_NS = 5 * T_SHIFT_NS
CLOCK_WORD = 0b0000011111


def stimulus():
    """Per pixel clock: (de, r, g, b, hsync, vsync)."""
    rng = random.Random(2)
    for burst in range(24):
        for _ in range(rng.randint(6, 16)):  # blanking with changing sync levels
            yield (0, 0, 0, 0, rng.randrange(2), rng.randrange(2))
        for _ in range(rng.randint(1, 40)):
            yield (1, rng.randrange(256), rng.randrange(256), rng.randrange(256), 0, 0)
    for _ in range(8):
        yield (0, 0, 0, 0, 1, 1)


async def capture_bits(dut, lanes):
    """Append the two bits each lane sends per clk_shift cycle, in wire order."""
    while True:
        await FallingEdge(dut.clk_shift)  # mid-cycle, away from the changing edge
        value = int(dut.ddr.value)
        for lane in range(4):
            pair = (value >> (2 * lane)) & 3
            lanes[lane] += [pair & 1, pair >> 1]


async def check_load_timing(dut, first_pix_edge_ns):
    """Every shift-register load must sample the symbols in mid-pixel."""
    while True:
        await RisingEdge(dut.u_ser.load)
        # load is seen by the flops at the next clk_shift edge, one period on.
        sample_time = round(get_sim_time("ns")) + T_SHIFT_NS
        since_symbol_changed = (sample_time - first_pix_edge_ns) % T_PIX_NS
        assert 2 * T_SHIFT_NS <= since_symbol_changed <= 3 * T_SHIFT_NS, (
            f"load samples {since_symbol_changed} ns after the symbols changed"
        )


def symbols(bits, offset):
    return [
        sum(bit << i for i, bit in enumerate(bits[n : n + 10]))
        for n in range(offset, len(bits) - 9, 10)
    ]


@cocotb.test()
@cocotb.parametrize(phase_ns=[0, 1, 3, 4, 5, 7])
async def stream_survives(dut, phase_ns):
    # clk_shift edges at 8k ns; clk_pix edges at phase_ns + 40k ns.
    cocotb.start_soon(Clock(dut.clk_shift, T_SHIFT_NS, unit="ns").start())
    dut.rst_pix.value = 1
    dut.rst_shift.value = 1
    dut.de.value = 0
    dut.r.value = 0
    dut.g.value = 0
    dut.b.value = 0
    dut.hsync.value = 0
    dut.vsync.value = 0
    if phase_ns:
        await Timer(phase_ns, unit="ns")
    first_pix_edge_ns = round(get_sim_time("ns"))
    cocotb.start_soon(Clock(dut.clk_pix, T_PIX_NS, unit="ns").start())

    await ClockCycles(dut.clk_pix, 4)
    await FallingEdge(dut.clk_shift)
    dut.rst_shift.value = 0
    await FallingEdge(dut.clk_pix)
    dut.rst_pix.value = 0

    lanes = [[], [], [], []]
    cocotb.start_soon(capture_bits(dut, lanes))
    cocotb.start_soon(check_load_timing(dut, first_pix_edge_ns))

    # What each lane should deliver, in order.
    sent = [[], [], []]
    for de, r, g, b, hsync, vsync in stimulus():
        dut.de.value = de
        dut.r.value = r
        dut.g.value = g
        dut.b.value = b
        dut.hsync.value = hsync
        dut.vsync.value = vsync
        await FallingEdge(dut.clk_pix)
        if de:
            for lane, value in enumerate((b, g, r)):
                sent[lane].append(("data", value))
        else:
            sent[0].append(("ctrl", (vsync << 1) | hsync))
            sent[1].append(("ctrl", 0))
            sent[2].append(("ctrl", 0))
    await ClockCycles(dut.clk_pix, 4)  # let the last symbols drain

    # Find the symbol boundary the way a receiver does: the bit offset at which
    # the blue lane shows the most control symbols.
    def control_count(offset):
        return sum(s in tmds_model.CTRL_VALUE for s in symbols(lanes[0], offset))

    offset = max(range(10), key=control_count)
    assert control_count(offset) > 100, "no symbol alignment found"

    # The clock lane is a steady 0000011111 on the same boundary.
    clock_symbols = symbols(lanes[3], offset)
    start = clock_symbols.index(CLOCK_WORD)
    assert start < 4, "serialiser took too long to align"
    assert all(s == CLOCK_WORD for s in clock_symbols[start:]), "clock lane"

    # Each data lane: skip the few symbols lost while the serialiser was
    # aligning, then everything sent must appear once, in order.
    skip = 8
    for lane in range(3):
        received = [tmds_model.decode(s) for s in symbols(lanes[lane], offset)[start:]]
        expected = sent[lane][skip:]
        head = expected[:40]
        matches = [i for i in range(len(received) - len(head)) if received[i : i + 40] == head]
        assert matches, f"lane {lane}: sent stream not found in received stream"
        got = received[matches[0] : matches[0] + len(expected)]
        assert got == expected, f"lane {lane}: stream differs"


def test_dvi_out():
    build_dir = ROOT / "build" / "cocotb" / "dvi_out"
    runner = get_runner("verilator")
    runner.build(
        sources=[
            ROOT / "rtl" / "video" / "tmds_encoder.sv",
            ROOT / "rtl" / "video" / "tmds_serializer.sv",
            ROOT / "rtl" / "video" / "dvi_out.sv",
        ],
        hdl_toplevel="dvi_out",
        build_args=["-Wall"],
        build_dir=build_dir,
        always=True,
    )
    runner.test(
        hdl_toplevel="dvi_out",
        test_module="test_dvi_out",
        build_dir=build_dir,
        test_dir=build_dir,
    )
