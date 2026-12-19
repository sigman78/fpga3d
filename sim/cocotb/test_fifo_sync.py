"""cocotb test for rtl/common/fifo_sync.sv.

Random traffic on both sides, checked clock by clock against a Python deque:
every word that goes in must come out once, in order. Run at several mixes of
how often the writer has data and how often the reader is ready, so the FIFO
spends time empty, full and in between.
"""

import random
from collections import deque
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge
from cocotb_tools.runner import get_runner

ROOT = Path(__file__).resolve().parents[2]

WIDTH = 8
DEPTH = 16


async def reset(dut):
    cocotb.start_soon(Clock(dut.clk, 40, unit="ns").start())
    dut.rst.value = 1
    dut.in_valid.value = 0
    dut.in_data.value = 0
    dut.out_ready.value = 0
    await ClockCycles(dut.clk, 3)
    await FallingEdge(dut.clk)
    dut.rst.value = 0


@cocotb.test()
@cocotb.parametrize(rates=[(1.0, 1.0), (1.0, 0.3), (0.3, 1.0), (0.5, 0.5), (0.9, 0.9)])
async def random_traffic(dut, rates):
    in_rate, out_rate = rates
    await reset(dut)
    rng = random.Random(6)
    model = deque()
    pushed = popped = 0
    was_full = was_empty = False

    for _ in range(4000):
        # Inputs for the coming rising edge, set at the falling edge before it.
        in_valid = rng.random() < in_rate
        in_data = rng.randrange(1 << WIDTH)
        out_ready = rng.random() < out_rate
        dut.in_valid.value = int(in_valid)
        dut.in_data.value = in_data
        dut.out_ready.value = int(out_ready)

        # in_ready and out_valid depend only on the FIFO's state, so they can
        # be read now to predict what the rising edge will do.
        in_ready = bool(int(dut.in_ready.value))
        out_valid = bool(int(dut.out_valid.value))
        was_full |= not in_ready
        was_empty |= not out_valid

        if out_valid and out_ready:
            assert model, "FIFO offered a word when it should be empty"
            assert int(dut.out_data.value) == model.popleft(), "wrong word or wrong order"
            popped += 1
        if in_valid and in_ready:
            model.append(in_data)
            pushed += 1
        assert len(model) <= DEPTH

        await FallingEdge(dut.clk)

    dut._log.info("pushed %d, popped %d, saw full: %s, saw empty: %s", pushed, popped, was_full, was_empty)
    assert popped > 500
    if in_rate == 1.0 and out_rate == 1.0:
        assert popped >= 4000 - 4, "a free-flowing FIFO should pass one word per clock"
    if in_rate > out_rate:
        assert was_full
    if out_rate > in_rate:
        assert was_empty


@cocotb.test()
async def fills_to_depth_and_drains(dut):
    await reset(dut)

    # Reader stalled: exactly DEPTH words are accepted, then in_ready drops.
    dut.in_valid.value = 1
    accepted = 0
    for n in range(DEPTH + 8):
        dut.in_data.value = n
        if int(dut.in_ready.value):
            accepted += 1
        await FallingEdge(dut.clk)
    dut.in_valid.value = 0
    assert accepted == DEPTH
    assert int(dut.in_ready.value) == 0

    # A stalled output holds its word still.
    assert int(dut.out_valid.value) == 1
    for _ in range(5):
        assert int(dut.out_data.value) == 0
        await FallingEdge(dut.clk)

    # Drain: the words come out in order, then out_valid drops.
    dut.out_ready.value = 1
    seen = []
    for _ in range(DEPTH + 8):
        if int(dut.out_valid.value):
            seen.append(int(dut.out_data.value))
        await FallingEdge(dut.clk)
    assert seen == list(range(DEPTH))
    assert int(dut.out_valid.value) == 0
    assert int(dut.in_ready.value) == 1


def test_fifo_sync():
    build_dir = ROOT / "build" / "cocotb" / "fifo_sync"
    runner = get_runner("verilator")
    runner.build(
        sources=[ROOT / "rtl" / "common" / "fifo_sync.sv"],
        hdl_toplevel="fifo_sync",
        parameters={"WIDTH": WIDTH, "DEPTH": DEPTH},
        build_args=["-Wall"],
        build_dir=build_dir,
        always=True,
    )
    runner.test(
        hdl_toplevel="fifo_sync",
        test_module="test_fifo_sync",
        build_dir=build_dir,
        test_dir=build_dir,
    )
