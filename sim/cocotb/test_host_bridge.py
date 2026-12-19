"""cocotb test for rtl/host/host_bridge.sv.

The test plays three parts around the bridge: the PC sending command bytes
(with random gaps), the PC taking reply bytes (with random stalls) and a
register bus target that is a Python dict and answers after random delays.
Every bus request and every reply byte is compared with what the command
stream should produce.
"""

import random
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge
from cocotb_tools.runner import get_runner

ROOT = Path(__file__).resolve().parents[2]

TIMEOUT_CLOCKS = 64


def write_cmd(addr, data):
    return bytes([0x57]) + addr.to_bytes(2, "little") + data.to_bytes(4, "little")


def read_cmd(addr):
    return bytes([0x52]) + addr.to_bytes(2, "little")


def unwritten(addr):
    """What the bus target returns for a register nobody has written."""
    return (addr * 0x9E3779B1 + 0x1234567) & 0xFFFFFFFF


class Bench:
    """Drives all three sides of the bridge and records what it does."""

    def __init__(self, dut, in_rate=1.0, out_rate=1.0, bus_rate=1.0, seed=7):
        self.dut = dut
        self.rng = random.Random(seed)
        self.in_rate, self.out_rate, self.bus_rate = in_rate, out_rate, bus_rate
        self.to_send = []    # each entry: a byte, or None for one idle clock
        self.replies = []    # reply bytes taken from the bridge
        self.bus_log = []    # ("W", addr, data) or ("R", addr), in bus order
        self.mem = {}

    async def reset(self):
        dut = self.dut
        cocotb.start_soon(Clock(dut.clk, 40, unit="ns").start())
        dut.rst.value = 1
        dut.in_valid.value = 0
        dut.in_data.value = 0
        dut.out_ready.value = 0
        dut.bus_ready.value = 0
        dut.bus_rdata.value = 0
        await ClockCycles(dut.clk, 3)
        await FallingEdge(dut.clk)
        dut.rst.value = 0

    def send(self, data):
        self.to_send.extend(data)

    def pause(self, clocks):
        self.to_send.extend([None] * clocks)

    async def step(self):
        """Set inputs for the next rising edge, note what it will do, pass it.

        The bridge's valid/ready outputs depend only on its state, so read at a
        falling edge they tell what the coming rising edge will transfer.
        """
        dut, rng = self.dut, self.rng

        offer = None
        if self.to_send and (self.to_send[0] is None or rng.random() < self.in_rate):
            offer = self.to_send[0]
            if offer is None:
                self.to_send.pop(0)
        dut.in_valid.value = int(offer is not None)
        dut.in_data.value = offer if offer is not None else rng.randrange(256)
        if offer is not None and int(dut.in_ready.value):
            self.to_send.pop(0)

        out_ready = rng.random() < self.out_rate
        dut.out_ready.value = int(out_ready)
        if out_ready and int(dut.out_valid.value):
            self.replies.append(int(dut.out_data.value))

        bus_ready = rng.random() < self.bus_rate
        dut.bus_ready.value = int(bus_ready)
        if int(dut.bus_valid.value):
            addr = int(dut.bus_addr.value)
            dut.bus_rdata.value = self.mem.get(addr, unwritten(addr))
            if bus_ready and int(dut.bus_write.value):
                self.mem[addr] = int(dut.bus_wdata.value)
                self.bus_log.append(("W", addr, self.mem[addr]))
            elif bus_ready:
                self.bus_log.append(("R", addr))
        else:
            dut.bus_rdata.value = rng.getrandbits(32)  # must be ignored

        await FallingEdge(dut.clk)

    async def run_until_idle(self, limit=200_000):
        """Step until everything queued is sent and the bridge has gone quiet."""
        quiet = 0
        for _ in range(limit):
            await self.step()
            busy = self.to_send or int(self.dut.bus_valid.value) or int(self.dut.out_valid.value)
            quiet = 0 if busy else quiet + 1
            if quiet > 4:
                return
        raise AssertionError("bridge never went idle")


@cocotb.test()
@cocotb.parametrize(rates=[(1.0, 1.0, 1.0), (0.4, 1.0, 1.0), (1.0, 0.2, 1.0), (1.0, 1.0, 0.2), (0.6, 0.5, 0.5)])
async def random_commands(dut, rates):
    bench = Bench(dut, *rates)
    await bench.reset()

    rng = random.Random(11)
    addrs = [0x0000, 0x0004, 0x00FF, 0x0100, 0x1234, 0xFFFC, 0xFFFF]
    expect_bus, expect_replies, model = [], [], {}
    for _ in range(300):
        addr = rng.choice(addrs)
        if rng.random() < 0.5:
            data = rng.getrandbits(32)
            bench.send(write_cmd(addr, data))
            model[addr] = data
            expect_bus.append(("W", addr, data))
        else:
            bench.send(read_cmd(addr))
            expect_bus.append(("R", addr))
            expect_replies += list(model.get(addr, unwritten(addr)).to_bytes(4, "little"))
        if rng.random() < 0.2:
            # Bytes that are not a command, where a command should start.
            bench.send(bytes(rng.choice([0x00, 0x51, 0x53, 0x56, 0x58, 0x77, 0xFF]) for _ in range(rng.randrange(1, 4))))

    await bench.run_until_idle()
    assert bench.bus_log == expect_bus
    assert bench.replies == expect_replies


@cocotb.test()
async def byte_order(dut):
    """Spelled out by hand, so the test does not share a mistake with its helpers."""
    bench = Bench(dut)
    await bench.reset()
    bench.send([0x57, 0x34, 0x12, 0x78, 0x56, 0x34, 0x12])  # write 0x12345678 to 0x1234
    bench.send([0x52, 0x34, 0x12])                          # read it back
    await bench.run_until_idle()
    assert bench.bus_log == [("W", 0x1234, 0x12345678), ("R", 0x1234)]
    assert bench.replies == [0x78, 0x56, 0x34, 0x12]


@cocotb.test()
async def half_command_times_out(dut):
    bench = Bench(dut)
    await bench.reset()

    # A write that stops after five of its seven bytes, then silence.
    bench.send(write_cmd(0x0004, 0xAABBCCDD)[:5])
    bench.pause(TIMEOUT_CLOCKS + 2)
    # The next command must be understood as a fresh one.
    bench.send(read_cmd(0x0008))
    await bench.run_until_idle()

    assert bench.bus_log == [("R", 0x0008)]
    assert bench.replies == list(unwritten(0x0008).to_bytes(4, "little"))


@cocotb.test()
async def slow_command_does_not_time_out(dut):
    bench = Bench(dut)
    await bench.reset()

    # Gaps just under the timeout between every two bytes: still one command.
    for byte in write_cmd(0x0010, 0x01020304):
        bench.send([byte])
        bench.pause(TIMEOUT_CLOCKS - 2)
    await bench.run_until_idle()

    assert bench.bus_log == [("W", 0x0010, 0x01020304)]
    assert bench.replies == []


def test_host_bridge():
    build_dir = ROOT / "build" / "cocotb" / "host_bridge"
    runner = get_runner("verilator")
    runner.build(
        sources=[ROOT / "rtl" / "host" / "host_bridge.sv"],
        hdl_toplevel="host_bridge",
        parameters={"TIMEOUT_CLOCKS": TIMEOUT_CLOCKS},
        build_args=["-Wall"],
        build_dir=build_dir,
        always=True,
    )
    runner.test(
        hdl_toplevel="host_bridge",
        test_module="test_host_bridge",
        build_dir=build_dir,
        test_dir=build_dir,
    )
