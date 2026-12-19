"""cocotb test for the whole host path, at the level of the serial wires.

Top level is sim/cocotb/tb_host.sv: host_uart (receiver, FIFO, bridge,
transmitter) plus sys_regs. The test is the PC: it sends command bytes as
serial bits on rxd, decodes txd, and checks the registers behave as documented
in rtl/host/sys_regs.sv. The FIFO is built small (16 bytes) so that the
overflow case is cheap to reach.
"""

import random
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, Timer
from cocotb_tools.runner import get_runner

from serial_pc import SerialPc

ROOT = Path(__file__).resolve().parents[2]

CLK_HZ = 25_000_000
BAUD = 1_000_000
BIT_NS = 1000
FIFO_DEPTH = 16
TIMEOUT_CLOCKS = 2000

ID, SCRATCH, LED, BUTTONS, FRAMES, STATUS = 0x0000, 0x0004, 0x0008, 0x000C, 0x0010, 0x0014
ID_VALUE = 0x5647_0001


class Pc(SerialPc):
    """The PC end of the serial link, plus the test's clock and reset."""

    def __init__(self, dut):
        super().__init__(dut.rxd, dut.txd, BIT_NS)
        self.dut = dut

    async def start(self):
        dut = self.dut
        cocotb.start_soon(Clock(dut.clk, 40, unit="ns").start())
        dut.rst.value = 1
        dut.rxd.value = 1
        dut.buttons.value = 0
        dut.frame_tick.value = 0
        await ClockCycles(dut.clk, 3)
        await FallingEdge(dut.clk)
        dut.rst.value = 0
        self.start_receiver()
        await Timer(7, unit="ns")  # serial bits at an odd phase to the clock

    async def resync(self):
        """Wait until nothing has come back for longer than the bridge's
        timeout. Returns the number of bytes discarded."""
        return await self.wait_quiet((TIMEOUT_CLOCKS + 300) * 40)


@cocotb.test()
async def id_and_scratch(dut):
    pc = Pc(dut)
    await pc.start()
    assert await pc.read(ID) == ID_VALUE
    assert await pc.read(SCRATCH) == 0

    rng = random.Random(3)
    for value in [0xFFFFFFFF, 0x00000001, 0x80000000, 0x12345678] + [rng.getrandbits(32) for _ in range(12)]:
        await pc.write(SCRATCH, value)
        assert await pc.read(SCRATCH) == value

    # Writing the ID changes nothing; an unmapped address reads zero.
    await pc.write(ID, 0xDEADBEEF)
    await pc.write(0x0F00, 0xDEADBEEF)
    assert await pc.read(ID) == ID_VALUE
    assert await pc.read(0x0F00) == 0
    assert await pc.read(STATUS) == 0


@cocotb.test()
async def leds_buttons_frames(dut):
    pc = Pc(dut)
    await pc.start()

    assert int(dut.led_override.value) == 0
    await pc.write(LED, 0x1A5)
    await Timer(BIT_NS, unit="ns")
    assert int(dut.led_override.value) == 1
    assert int(dut.led_value.value) == 0xA5
    assert await pc.read(LED) == 0x1A5
    await pc.write(LED, 0xFFFFFE3C)  # bits above 8 are not kept
    assert await pc.read(LED) == 0x03C
    assert int(dut.led_override.value) == 0

    dut.buttons.value = 0b1010011
    assert await pc.read(BUTTONS) == 0b1010011

    assert await pc.read(FRAMES) == 0
    for _ in range(5):
        await FallingEdge(dut.clk)
        dut.frame_tick.value = 1
        await FallingEdge(dut.clk)
        dut.frame_tick.value = 0
        await ClockCycles(dut.clk, 3)
    assert await pc.read(FRAMES) == 5


@cocotb.test()
async def reads_sent_without_waiting(dut):
    """A short run of reads sent back to back: the FIFO holds the backlog."""
    pc = Pc(dut)
    await pc.start()
    await pc.write(SCRATCH, 0xCAFE0000)
    pc.received.clear()

    addrs = [ID, SCRATCH, ID, SCRATCH, STATUS, SCRATCH, ID, SCRATCH]
    await pc.send(b"".join(bytes([0x52]) + a.to_bytes(2, "little") for a in addrs))
    # 24 bytes went out while 32 come back, so the replies finish later.
    await Timer(120 * BIT_NS, unit="ns")

    values = {ID: ID_VALUE, SCRATCH: 0xCAFE0000, STATUS: 0}
    expect = b"".join(values[a].to_bytes(4, "little") for a in addrs)
    assert bytes(pc.received) == expect


@cocotb.test()
async def overflow_is_flagged_and_link_recovers(dut):
    pc = Pc(dut)
    await pc.start()
    assert await pc.read(STATUS) == 0

    # Far more reads than a 16-byte FIFO can hold the backlog of.
    reads = 60
    await pc.send((bytes([0x52]) + ID.to_bytes(2, "little")) * reads)
    came_back = await pc.resync()
    assert 0 < came_back < 4 * reads, "expected some, not all, of the replies"

    assert await pc.read(STATUS) == 1
    await pc.write(STATUS, 1)
    assert await pc.read(STATUS) == 0
    assert await pc.read(ID) == ID_VALUE


def test_host_uart():
    build_dir = ROOT / "build" / "cocotb" / "host_uart"
    rtl = ROOT / "rtl"
    runner = get_runner("verilator")
    runner.build(
        sources=[
            ROOT / "sim" / "cocotb" / "tb_host.sv",
            rtl / "host" / "host_uart.sv",
            rtl / "host" / "host_bridge.sv",
            rtl / "host" / "sys_regs.sv",
            rtl / "uart" / "uart_rx.sv",
            rtl / "uart" / "uart_tx.sv",
            rtl / "common" / "fifo_sync.sv",
            rtl / "common" / "pipe_reg.sv",
        ],
        hdl_toplevel="tb_host",
        parameters={
            "CLK_HZ": CLK_HZ,
            "BAUD": BAUD,
            "FIFO_DEPTH": FIFO_DEPTH,
            "TIMEOUT_CLOCKS": TIMEOUT_CLOCKS,
        },
        build_args=["-Wall"],
        build_dir=build_dir,
        always=True,
    )
    runner.test(
        hdl_toplevel="tb_host",
        test_module="test_host_uart",
        build_dir=build_dir,
        test_dir=build_dir,
    )
