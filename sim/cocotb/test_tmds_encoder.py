"""cocotb test for rtl/video/tmds_encoder.sv.

Feeds a mix of directed and random pixels and blanking, and checks each output
symbol three ways: bit for bit against the reference encoder, by decoding it
back to the input, and by tracking the running disparity of the actual bits.
"""

import random
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge
from cocotb_tools.runner import get_runner

import tmds_model

ROOT = Path(__file__).resolve().parents[2]


def stimulus():
    """Yields (de, d, c) per clock."""
    rng = random.Random(1)
    # Every byte value as the first pixel after blanking (disparity starts at 0).
    for d in range(256):
        yield (0, 0, d & 3)
        yield (1, d, 0)
    # Long runs of one value, which is where the disparity drifts furthest.
    for d in (0x00, 0xFF, 0x01, 0x80, 0x55, 0xAA, 0x0F, 0x10):
        yield (0, 0, 0)
        for _ in range(64):
            yield (1, d, 0)
    # Random pixels in bursts, separated by random-length blanking.
    for _ in range(200):
        for _ in range(rng.randint(1, 4)):
            yield (0, rng.randrange(256), rng.randrange(4))
        for _ in range(rng.randint(1, 40)):
            yield (1, rng.randrange(256), rng.randrange(4))


@cocotb.test()
async def matches_reference(dut):
    cocotb.start_soon(Clock(dut.clk, 40, unit="ns").start())

    dut.rst.value = 1
    dut.de.value = 0
    dut.d.value = 0
    dut.c.value = 0
    await ClockCycles(dut.clk, 3)
    await FallingEdge(dut.clk)
    dut.rst.value = 0

    cnt = 0           # reference encoder's disparity counter
    sent_disparity = 0  # measured from the symbols themselves
    worst = 0
    for n, (de, d, c) in enumerate(stimulus()):
        dut.de.value = de
        dut.d.value = d
        dut.c.value = c
        await FallingEdge(dut.clk)  # one rising edge later, q holds this input's symbol
        q = int(dut.q.value)

        if de:
            expected, cnt = tmds_model.encode(d, cnt)
            assert q == expected, f"step {n}: d={d:#04x} q={q:010b} expected {expected:010b}"
            assert tmds_model.decode(q) == ("data", d), f"step {n}: round trip"
            sent_disparity += tmds_model.disparity(q)
            worst = max(worst, abs(sent_disparity))
        else:
            cnt = 0
            sent_disparity = 0
            assert q == tmds_model.CTRL_SYMBOL[c], f"step {n}: control symbol"
            assert tmds_model.decode(q) == ("ctrl", c), f"step {n}: round trip"

    assert worst <= 10, f"running disparity reached {worst}"
    dut._log.info("worst running disparity: %d", worst)


def test_tmds_encoder():
    build_dir = ROOT / "build" / "cocotb" / "tmds_encoder"
    runner = get_runner("verilator")
    runner.build(
        sources=[ROOT / "rtl" / "video" / "tmds_encoder.sv"],
        hdl_toplevel="tmds_encoder",
        build_args=["-Wall"],
        build_dir=build_dir,
        always=True,
    )
    runner.test(
        hdl_toplevel="tmds_encoder",
        test_module="test_tmds_encoder",
        build_dir=build_dir,
        test_dir=build_dir,
    )
