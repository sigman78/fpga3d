"""cocotb test for rtl/rast/rast_fog.sv, the amount of fog at a depth.

The module is a pipeline: a depth in, a weight out five clocks later, a new
depth in every clock. There are only 65,536 depths, so for each table the
test goes through all of them and compares every weight with `fog_weight`
in the reference model (sim/models/raster_model.py): for a given table the
test is a proof. The tables: none, all, a ramp up, a ramp down, steps, and
random ones.
"""

import random
import sys
from collections import deque
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge
from cocotb_tools.runner import get_runner

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "sim" / "models"))

import raster_model as rm  # noqa: E402

LATENCY = 5


async def write_table(dut, table):
    for at, value in enumerate(table):
        await FallingEdge(dut.clk)
        dut.we.value = 1
        dut.at.value = at
        dut.value.value = value
    await FallingEdge(dut.clk)
    dut.we.value = 0


async def all_depths(dut, table, depths=None, on=1):
    """Every depth, one per clock, in an order that jumps about; each
    weight is the model's. Returns the weights seen."""
    depths = list(range(65536)) if depths is None else depths
    dut.on.value = on
    on_the_way = deque()
    seen = set()
    for depth in depths + [0] * LATENCY:
        await FallingEdge(dut.clk)
        if len(on_the_way) == LATENCY:
            was = on_the_way.popleft()
            got = int(dut.weight.value)
            assert int(dut.rest.value) == 256 - got
            assert got == (rm.fog_weight(table, was) if on else 0), f"depth {was}: weight {got}"
            seen.add(got)
        dut.depth.value = depth
        on_the_way.append(depth)
    return seen


@cocotb.test()
async def every_depth(dut):
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    dut.we.value = 0
    rng = random.Random(1)
    tables = [
        [0] * 64,
        [255] * 64,
        [min(255, 4 * i + i // 16) for i in range(64)],          # up, evenly
        [255 - 4 * i for i in range(64)],                         # down
        [0] * 20 + [255] * 20 + [0] * 23 + [255],                 # the largest steps, both ways
        [rng.getrandbits(8) for _ in range(64)],
        [rng.choice([0, 1, 127, 128, 254, 255]) for _ in range(64)],
    ]
    for table in tables:
        await write_table(dut, table)
        order = list(range(65536))
        rng.shuffle(order)
        seen = await all_depths(dut, table, order)
        assert min(seen) >= 0 and max(seen) <= 256
        # Exactly the table's amounts at its own depths, and its last entry from there on.
        assert all(rm.fog_weight(table, i * 1024) == table[i] + (table[i] >> 7) for i in range(64))
        assert rm.fog_weight(table, 65535) == table[63] + (table[63] >> 7)
    assert await all_depths(dut, tables[-1], list(range(0, 65536, 7)), on=0) == {0}
    # No fog and nothing but fog, exactly.
    assert rm.fog_weight([0] * 64, 12345) == 0 and rm.fog_weight([255] * 64, 12345) == 256


@cocotb.test()
async def an_entry_at_a_time(dut):
    """Writing one entry changes that entry: the depths around it change,
    the others keep their weights."""
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    dut.we.value = 0
    rng = random.Random(2)
    table = [rng.getrandbits(8) for _ in range(64)]
    await write_table(dut, table)
    for at in (0, 1, 31, 62, 63):
        table[at] ^= 0xA5
        await FallingEdge(dut.clk)
        dut.we.value = 1
        dut.at.value = at
        dut.value.value = table[at]
        await FallingEdge(dut.clk)
        dut.we.value = 0
        await all_depths(dut, table, list(range(0, 65536, 3)))


def test_rast_fog():
    sim = get_runner("verilator")
    build_dir = ROOT / "build" / "cocotb" / "rast_fog"
    sim.build(
        sources=[ROOT / "rtl" / "rast" / "rast_fog.sv"],
        hdl_toplevel="rast_fog",
        build_dir=build_dir,
        build_args=["--timing", "-Wall", "-Wno-fatal"],
        always=True,
    )
    sim.test(hdl_toplevel="rast_fog", test_module="test_rast_fog", build_dir=build_dir, test_dir=build_dir)
