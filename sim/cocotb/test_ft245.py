"""cocotb tests for the FT232H link, against the model of the FT232H's bus
(sim/models/ft232h_model.sv), with the delays of pads and wires in between
(sim/models/ft_wires.sv). The model checks the bus rules and the set-up times
at every clock edge; its `errors` must be 0 at the end of every test.

Two builds of sim/cocotb/tb_ft245.sv: the link alone (rtl/host/ft245_sync.sv),
its two streams free to go at any pace (in four runs side by side), and the loopback test design whole
(rtl/host/ft245_loop.sv), driven as sw/host/ft245_test.py drives it on the
board: its registers over the UART, the bytes over the FT232H.

All of it twice: with a byte from the PC in every clock, and in one clock of
four, as on the board (READ_CLOCKS).
"""

import os
import random
import sys
import zlib
from pathlib import Path

import cocotb
import pytest
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, RisingEdge, Timer
from cocotb.utils import get_sim_time
from cocotb_tools.runner import get_runner

from serial_pc import SerialPc

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "sw" / "host"))
import ft245_test  # noqa: E402

GROUP = os.environ.get("FT245_GROUP", "link")    # which of the runs side by side this is
READ_CLOCKS = int(os.environ.get("FT245_READ_CLOCKS", "4"))
LOOP = GROUP == "loop"
FIFO_DEPTH = 64
CLK_PS = 12_000
UART_BIT_NS = 336    # 28 clocks


class Bench:
    def __init__(self, dut, seed=1):
        self.dut, self.rng = dut, random.Random(seed)
        self.pc_out, self.pc_in = bytearray(), bytearray()     # what the PC has still to send; what it got
        self.to_send, self.received = bytearray(), bytearray()  # the same for the system side
        self.pc_out_rate = self.pc_in_rate = self.rx_rate = self.tx_rate = 1.0

    async def start(self, run=True):
        dut = self.dut
        for pin in (dut.rx_ready, dut.tx_valid, dut.tx_data, dut.pc_out_valid, dut.pc_out_data, dut.pc_in_ready,
                    dut.gap_rx, dut.gap_tx, dut.run):
            pin.value = 0
        dut.uart_rxd.value = 1
        dut.arst.value = 1
        Clock(dut.clk, CLK_PS, unit="ps").start()
        await Timer(100, unit="ns")
        await FallingEdge(dut.clk)
        dut.arst.value = 0
        dut.run.value = int(run)
        # The model counts from the start of the simulation, not of the test.
        self.before = {name: int(getattr(dut, name).value) for name in ("reads", "writes", "refused")}
        cocotb.start_soon(self.pc_side())
        if not LOOP:
            cocotb.start_soon(self.system_side())

    async def pc_side(self):
        """The PC, as the FT232H shows it to the bus: bytes offered and taken
        at the clock's rising edge."""
        dut, offered = self.dut, False
        while True:
            await FallingEdge(dut.clkout)
            offered = bool(self.pc_out) and self.rng.random() < self.pc_out_rate
            dut.pc_out_valid.value = int(offered)
            if offered:
                dut.pc_out_data.value = self.pc_out[0]
                if int(dut.pc_out_ready.value):
                    del self.pc_out[0]
            ready = self.rng.random() < self.pc_in_rate
            dut.pc_in_ready.value = int(ready)
            if ready and int(dut.pc_in_valid.value):
                self.pc_in.append(int(dut.pc_in_data.value))

    async def system_side(self):
        dut, held = self.dut, False
        while True:
            await FallingEdge(dut.clk)
            ready = self.rng.random() < self.rx_rate
            dut.rx_ready.value = int(ready)
            if ready and int(dut.rx_valid.value):
                self.received.append(int(dut.rx_data.value))
            held = bool(self.to_send) and (held or self.rng.random() < self.tx_rate)
            dut.tx_valid.value = int(held)
            if held:
                dut.tx_data.value = self.to_send[0]
                if int(dut.tx_ready.value):
                    del self.to_send[0]
                    held = False

    async def until(self, done, limit_us, what):
        for _ in range(limit_us):
            if done():
                return
            await Timer(1, unit="us")
        raise AssertionError(f"{what}: not done after {limit_us} us: PC got {len(self.pc_in)}, still to send {len(self.pc_out)}; "
                             f"system got {len(self.received)}, still to send {len(self.to_send)}")

    def count(self, name):
        return int(getattr(self.dut, name).value) - self.before[name]

    def check_model(self):
        assert int(self.dut.errors.value) == 0, "the FT232H model saw the bus rules or its set-up times broken"

    def bytes(self, count):
        return bytes(self.rng.randbytes(count))


# ---- the link alone ------------------------------------------------------------------

link_test = cocotb.test(skip=GROUP != "link")
pace_test = cocotb.test(skip=not GROUP.startswith("pace"))
loop_test = cocotb.test(skip=not LOOP)


@link_test
async def from_the_pc_at_full_speed(dut):
    """One byte in READ_CLOCKS clocks while it lasts, and not one sooner."""
    bench = Bench(dut)
    await bench.start()
    data = bench.bytes(6000)
    bench.pc_out += data
    started = get_sim_time("us")
    await bench.until(lambda: len(bench.received) == len(data), 50 + 100 * READ_CLOCKS, "6000 bytes from the PC")
    assert get_sim_time("us") - started > 6000 * READ_CLOCKS / 60 - 2, "faster than READ_CLOCKS allows"
    assert bench.received == data
    assert not bench.pc_in
    bench.check_model()


@link_test
async def to_the_pc_at_full_speed(dut):
    """One byte in two clocks: 6000 bytes in 200 us."""
    bench = Bench(dut)
    await bench.start()
    data = bench.bytes(6000)
    bench.to_send += data
    await bench.until(lambda: len(bench.pc_in) == len(data), 215, "6000 bytes to the PC")
    assert bench.pc_in == data
    bench.check_model()


# How often RXF# and TXE# are high (of 256) | PC offers, PC takes, system takes, system offers.
PACES = {
    "pace0": [(0, 0, 1, 1, 1, 1), (60, 60, 1, 1, 1, 1), (10, 10, 1, 1, .1, 1)],
    "pace1": [(128, 128, 1, 1, 1, 1), (200, 30, 1, 1, 1, 1), (20, 20, .5, .5, .3, .3)],
    "pace2": [(30, 200, 1, 1, 1, 1), (10, 10, 1, .05, 1, 1), (10, 10, .1, 1, 1, .1)],
}


@pace_test
@cocotb.parametrize(case=PACES.get(GROUP, PACES["pace0"]))
async def both_ways_at_any_pace(dut, case):
    bench = Bench(dut, seed=repr(case))
    await bench.start()
    dut.gap_rx.value, dut.gap_tx.value = case[:2]
    bench.pc_out_rate, bench.pc_in_rate, bench.rx_rate, bench.tx_rate = case[2:]
    down, up = bench.bytes(4000), bench.bytes(4000)
    bench.pc_out += down
    bench.to_send += up
    await bench.until(lambda: len(bench.received) == len(down) and len(bench.pc_in) == len(up), 2200 + 300 * READ_CLOCKS, "4000 bytes each way")
    await Timer(3, unit="us")
    assert bench.received == down, "PC to FPGA"
    assert bench.pc_in == up, "FPGA to PC"
    assert bench.count("reads") == bench.count("writes") == 4000
    if case[1]:
        assert bench.count("refused") > 50, "TXE# was hardly ever high at a strobe: the test does not test it"
    bench.check_model()


@link_test
async def neither_direction_starves(dut):
    """The PC sends without end; what goes back still gets its turn, and the
    other way round."""
    bench = Bench(dut)
    await bench.start()
    bench.pc_out += bench.bytes(60000)
    bench.to_send += bench.bytes(60000)
    await Timer(20 * READ_CLOCKS, unit="us")
    for _ in range(12 // READ_CLOCKS):
        down, up = len(bench.received), len(bench.pc_in)
        await Timer(20 * READ_CLOCKS, unit="us")      # a burst lasts READ_CLOCKS times as long
        assert len(bench.received) - down > 100 and len(bench.pc_in) - up > 100, \
            f"in {20 * READ_CLOCKS} us {len(bench.received) - down} bytes from the PC, {len(bench.pc_in) - up} to it"
    bench.check_model()


@link_test
async def a_stop_holds_everything(dut):
    """The system side takes nothing: the FIFO fills, RD# stays high, the PC
    waits; then all of it arrives."""
    bench = Bench(dut)
    await bench.start()
    bench.rx_rate = 0.0
    data = bench.bytes(3000)
    bench.pc_out += data
    await Timer(60, unit="us")      # 64 bytes take 1 to 4
    taken = bench.count("reads")
    assert FIFO_DEPTH - 4 <= taken <= FIFO_DEPTH + 2, f"{taken} bytes taken with nobody to take them"
    await Timer(20, unit="us")
    assert bench.count("reads") == taken
    assert bench.pc_out, "the PC was not held up"
    bench.rx_rate = 1.0
    await bench.until(lambda: len(bench.received) == len(data), 200 * READ_CLOCKS, "the rest")
    assert bench.received == data
    bench.check_model()


@link_test
async def the_clock_stops_and_starts(dut):
    """The PC's program ends in the middle of everything and starts again, and
    the link is reset while the clock stands still, as ft245_test.py does."""
    bench = Bench(dut)
    await bench.start(run=False)
    await Timer(5, unit="us")
    assert not int(dut.rx_valid.value)
    for round_ in range(4):
        dut.run.value = 1
        await Timer(1, unit="us")
        down, up = bench.bytes(500), bench.bytes(500)
        bench.received.clear()
        bench.pc_in.clear()
        bench.pc_out[:], bench.to_send[:] = down, up
        await bench.until(lambda: len(bench.received) == 500 and len(bench.pc_in) == 500, 100 * READ_CLOCKS, f"round {round_}")
        assert bench.received == down and bench.pc_in == up, f"round {round_}"

        bench.pc_out += bench.bytes(3000)
        bench.to_send += bench.bytes(3000)
        await Timer(7_000 + 137 * round_, unit="ns")
        await FallingEdge(dut.clkout)
        dut.run.value = 0
        await Timer(300, unit="ns")
        bench.pc_out.clear()
        bench.to_send.clear()
        await FallingEdge(dut.clk)
        await FallingEdge(dut.clk)
        dut.arst.value = 1
        await Timer(100, unit="ns")
        await FallingEdge(dut.clk)
        dut.arst.value = 0
        await Timer(300, unit="ns")
        assert not int(dut.rx_valid.value), "an old byte after the reset"
    bench.check_model()


# ---- the loopback test design ----------------------------------------------------------

async def loop_bench(dut, run=True):
    bench = Bench(dut)
    await bench.start(run)
    pc = SerialPc(dut.uart_rxd, dut.uart_txd, UART_BIT_NS)
    pc.start_receiver()
    await Timer(1, unit="us")
    return bench, pc


@loop_test
async def registers(dut):
    bench, pc = await loop_bench(dut, run=False)
    assert await pc.read(ft245_test.FT_ID) == ft245_test.FT_ID_VALUE
    await Timer(250, unit="us")
    assert await pc.read(ft245_test.FT_CLOCK) == 0, "no clock yet"
    dut.run.value = 1
    await Timer(250, unit="us")
    # A tenth of a millisecond here, a hundredth of a second on the board.
    ticks = await pc.read(ft245_test.FT_CLOCK)
    assert abs(ft245_test.ticks_to_mhz(100 * ticks) - 60.0) < 0.2, ticks
    assert await pc.read(ft245_test.FT_TAKEN) == 0
    assert await pc.read(ft245_test.FT_CRC) == zlib.crc32(b"")
    bench.check_model()


@loop_test
@cocotb.parametrize(gaps=[(0, 0, 1.0), (40, 40, 1.0), (10, 10, 0.1)])
async def every_byte_comes_back(dut, gaps):
    bench, pc = await loop_bench(dut)
    dut.gap_rx.value, dut.gap_tx.value = gaps[:2]
    bench.pc_in_rate = gaps[2]
    data = bench.bytes(8000)
    bench.pc_out += data
    await bench.until(lambda: len(bench.pc_in) == len(data), 2500, "8000 bytes and back")
    assert bench.pc_in == data
    assert await pc.read(ft245_test.FT_TAKEN) == len(data)
    assert await pc.read(ft245_test.FT_GIVEN) == len(data)
    assert await pc.read(ft245_test.FT_CRC) == zlib.crc32(data)
    bench.check_model()


@loop_test
async def one_way_and_clear(dut):
    """The bytes are only counted; a clear drops what is inside."""
    bench, pc = await loop_bench(dut)
    await pc.write(ft245_test.FT_CTRL, ft245_test.CTRL_DROP | ft245_test.CTRL_CLEAR)
    await Timer(5, unit="us")
    data = bench.bytes(5000)
    bench.pc_out += data
    await bench.until(lambda: not bench.pc_out, 200 * READ_CLOCKS, "5000 bytes")
    await Timer(30 * READ_CLOCKS, unit="us")     # the FT232H's 1024 are still to come
    assert not bench.pc_in
    assert await pc.read(ft245_test.FT_CTRL) == ft245_test.CTRL_DROP
    assert await pc.read(ft245_test.FT_TAKEN) == len(data)
    assert await pc.read(ft245_test.FT_GIVEN) == 0
    assert await pc.read(ft245_test.FT_CRC) == zlib.crc32(data)

    # Fill it up with nobody reading, then clear.
    await pc.write(ft245_test.FT_CTRL, ft245_test.CTRL_CLEAR)
    bench.pc_in_rate = 0.0
    # 1024 bytes in the FT232H, 64 and a few in the link: all of these get in.
    bench.pc_out += bench.bytes(1080)
    await Timer(100 * READ_CLOCKS, unit="us")
    assert await pc.read(ft245_test.FT_TAKEN) == 1080
    await pc.write(ft245_test.FT_CTRL, ft245_test.CTRL_CLEAR)
    await Timer(5, unit="us")
    assert await pc.read(ft245_test.FT_TAKEN) == 0
    bench.pc_in_rate = 1.0
    await Timer(50, unit="us")
    inside_ft232h = len(bench.pc_in)     # these the clear cannot reach: the PC's purge does
    bench.pc_in.clear()
    assert 1000 < inside_ft232h <= 1025
    bench.pc_out += data[:500]
    await bench.until(lambda: len(bench.pc_in) == 500, 100, "500 bytes after the clear")
    assert bench.pc_in == data[:500]
    bench.check_model()


@pytest.mark.parametrize("read_clocks", [1, 4])
@pytest.mark.parametrize("group", ["link", *PACES, "loop"])
def test_ft245(group, read_clocks):
    build_dir = ROOT / "build" / "cocotb" / f"ft245_{group}_{read_clocks}"
    rtl = ROOT / "rtl"
    runner = get_runner("verilator")
    runner.build(
        sources=[
            rtl / "common" / "fifo_async.sv",
            rtl / "common" / "fifo_sync.sv",
            rtl / "common" / "pipe_reg.sv",
            rtl / "common" / "promise.sv",
            rtl / "common" / "ram_dual_clock.sv",
            rtl / "common" / "reset_sync.sv",
            rtl / "common" / "sync_ff.sv",
            rtl / "uart" / "uart_rx.sv",
            rtl / "uart" / "uart_tx.sv",
            rtl / "host" / "host_bridge.sv",
            rtl / "host" / "host_uart.sv",
            rtl / "host" / "ft245_bus.sv",
            rtl / "host" / "ft245_sync.sv",
            rtl / "host" / "ft245_loop.sv",
            ROOT / "sim" / "models" / "ft232h_model.sv",
            ROOT / "sim" / "models" / "ft_wires.sv",
            ROOT / "sim" / "cocotb" / "tb_ft245.sv",
        ],
        hdl_toplevel="tb_ft245",
        parameters={"LOOP": int(group == "loop"), "FIFO_DEPTH": FIFO_DEPTH, "READ_CLOCKS": read_clocks},
        build_args=["-Wall", "--timing", "--assert"],
        build_dir=build_dir,
        timescale=("1ns", "1ps"),
        always=True,
    )
    runner.test(hdl_toplevel="tb_ft245", test_module="test_ft245", build_dir=build_dir, test_dir=build_dir,
                extra_env={"FT245_GROUP": group, "FT245_READ_CLOCKS": str(read_clocks)})
