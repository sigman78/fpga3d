"""cocotb test for rtl/video/video_timing.sv.

Records every edge of de, hsync and vsync over one full 640x480 frame and
checks the measured pulse widths and spacings against the timing numbers.
The test never looks at x or y, so it checks the module from the outside,
the way a monitor sees it.
"""

from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, RisingEdge, ValueChange
from cocotb.utils import get_sim_time
from cocotb_tools.runner import get_runner

ROOT = Path(__file__).resolve().parents[2]

T_NS = 40  # pixel clock period
H_ACTIVE, H_FP, H_SYNC, H_BP = 640, 16, 96, 48
V_ACTIVE, V_FP, V_SYNC, V_BP = 480, 10, 2, 33
H_TOTAL = H_ACTIVE + H_FP + H_SYNC + H_BP
V_TOTAL = V_ACTIVE + V_FP + V_SYNC + V_BP


async def record_edges(sig, log):
    """Append (time in pixel clocks, new value) for every change of sig."""
    while True:
        await ValueChange(sig)
        log.append((round(get_sim_time("ns") / T_NS), int(sig.value)))


def pulses(log, t0, t1):
    """(start, end) of every high pulse that starts in [t0, t1)."""
    return [(ta, tb) for (ta, va), (tb, _) in zip(log, log[1:]) if va == 1 and t0 <= ta < t1]


@cocotb.test()
async def frame_timing(dut):
    cocotb.start_soon(Clock(dut.clk, T_NS, unit="ns").start())

    dut.rst.value = 1
    await ClockCycles(dut.clk, 3)
    await FallingEdge(dut.clk)
    dut.rst.value = 0

    de, hs, vs = [], [], []
    cocotb.start_soon(record_edges(dut.de, de))
    cocotb.start_soon(record_edges(dut.hsync, hs))
    cocotb.start_soon(record_edges(dut.vsync, vs))

    # Two vsync rising edges bracket one frame; run on past the next falling
    # edge so every pulse that started inside the frame has also ended. The
    # extra clocks let the recorders log that last edge before the test ends.
    await RisingEdge(dut.vsync)
    await RisingEdge(dut.vsync)
    await FallingEdge(dut.vsync)
    await ClockCycles(dut.clk, 2)

    (t0, vs_end), (t1, _) = pulses(vs, 0, float("inf"))[:2]
    assert t1 - t0 == H_TOTAL * V_TOTAL, "frame length"
    assert vs_end - t0 == V_SYNC * H_TOTAL, "vsync width"

    hs_pulses = pulses(hs, t0, t1)
    assert len(hs_pulses) == V_TOTAL, "one hsync per line"
    assert all(end - start == H_SYNC for start, end in hs_pulses), "hsync width"
    assert all(b[0] - a[0] == H_TOTAL for a, b in zip(hs_pulses, hs_pulses[1:])), "line length"

    de_pulses = pulses(de, t0, t1)
    assert len(de_pulses) == V_ACTIVE, "active lines per frame"
    assert all(end - start == H_ACTIVE for start, end in de_pulses), "active pixels per line"

    # Horizontal porches: each de pulse sits between two hsync pulses.
    hs_starts = {start for start, _ in hs_pulses}
    hs_ends = {end for _, end in hs_pulses}
    assert all(end + H_FP in hs_starts for _, end in de_pulses), "front porch"
    assert all(start - H_BP in hs_ends for start, _ in de_pulses), "back porch"

    # Vertical porches, measured between line starts.
    assert de_pulses[0][0] - vs_end == V_BP * H_TOTAL, "vertical back porch"
    assert t1 - de_pulses[-1][0] == (1 + V_FP) * H_TOTAL, "vertical front porch"


def test_video_timing():
    build_dir = ROOT / "build" / "cocotb" / "video_timing"
    runner = get_runner("verilator")
    runner.build(
        sources=[ROOT / "rtl" / "video" / "video_timing.sv"],
        hdl_toplevel="video_timing",
        build_args=["-Wall"],
        build_dir=build_dir,
        always=True,
    )
    runner.test(
        hdl_toplevel="video_timing",
        test_module="test_video_timing",
        build_dir=build_dir,
        test_dir=build_dir,
    )
