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


def block_write_cmd(addr, values):
    assert 1 <= len(values) <= 65536
    return (bytes([0x77]) + addr.to_bytes(2, "little") + (len(values) - 1).to_bytes(2, "little")
            + b"".join(v.to_bytes(2, "little") for v in values))


def block_read_cmd(addr, count):
    assert 1 <= count <= 65536
    return bytes([0x72]) + addr.to_bytes(2, "little") + (count - 1).to_bytes(2, "little")


def unwritten(addr):
    """What the bus target returns for a register nobody has written."""
    return (addr * 0x9E3779B1 + 0x1234567) & 0xFFFFFFFF


class Target:
    """The registers behind the bus. Addresses below 0x8000 are plain storage.
    From 0x8000 up they are streams, like the memory data register: every read
    returns the next value of a sequence, so that a block read is seen to make
    one access per value. The test keeps a second Target fed with the commands
    in the order sent, to know what the bridge should produce."""

    def __init__(self):
        self.mem = {}
        self.stream_reads = {}

    def write(self, addr, data):
        self.mem[addr] = data

    def peek(self, addr):
        """The value the next read of addr returns."""
        if addr >= 0x8000:
            n = self.stream_reads.get(addr, 0)
            return ((addr + 1) * 0x9E3779B1 + n * 0x01000193 + 0x55AA) & 0xFFFFFFFF
        return self.mem.get(addr, unwritten(addr))

    def read(self, addr):
        value = self.peek(addr)
        if addr >= 0x8000:
            self.stream_reads[addr] = self.stream_reads.get(addr, 0) + 1
        return value


class Bench:
    """Drives all three sides of the bridge and records what it does."""

    def __init__(self, dut, in_rate=1.0, out_rate=1.0, bus_rate=1.0, seed=7):
        self.dut = dut
        self.rng = random.Random(seed)
        self.in_rate, self.out_rate, self.bus_rate = in_rate, out_rate, bus_rate
        self.to_send = []    # each entry: a byte, or None for one idle clock
        self.replies = []    # reply bytes taken from the bridge
        self.bus_log = []    # ("W", addr, data) or ("R", addr), in bus order
        self.target = Target()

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
            dut.bus_rdata.value = self.target.peek(addr)
            if bus_ready and int(dut.bus_write.value):
                self.target.write(addr, int(dut.bus_wdata.value))
                self.bus_log.append(("W", addr, int(dut.bus_wdata.value)))
            elif bus_ready:
                self.target.read(addr)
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


class Script:
    """Queues commands on a bench and works out what they should produce."""

    def __init__(self, bench):
        self.bench = bench
        self.model = Target()
        self.bus = []
        self.replies = []

    def write(self, addr, data):
        self.bench.send(write_cmd(addr, data))
        self.model.write(addr, data)
        self.bus.append(("W", addr, data))

    def read(self, addr):
        self.bench.send(read_cmd(addr))
        self.bus.append(("R", addr))
        self.replies += list(self.model.read(addr).to_bytes(4, "little"))

    def block_write(self, addr, values):
        self.bench.send(block_write_cmd(addr, values))
        for v in values:
            self.model.write(addr, v)
            self.bus.append(("W", addr, v))  # the upper half of the bus data is zero

    def block_read(self, addr, count):
        self.bench.send(block_read_cmd(addr, count))
        for _ in range(count):
            self.bus.append(("R", addr))
            self.replies += list((self.model.read(addr) & 0xFFFF).to_bytes(2, "little"))

    async def run_and_check(self):
        await self.bench.run_until_idle()
        assert self.bench.bus_log == self.bus
        assert self.bench.replies == self.replies


@cocotb.test()
@cocotb.parametrize(rates=[(1.0, 1.0, 1.0), (0.4, 1.0, 1.0), (1.0, 0.2, 1.0), (1.0, 1.0, 0.2), (0.6, 0.5, 0.5)])
async def random_commands(dut, rates):
    bench = Bench(dut, *rates)
    await bench.reset()
    script = Script(bench)

    rng = random.Random(11)
    addrs = [0x0000, 0x0004, 0x00FF, 0x0100, 0x1234, 0x8000, 0x9ABC, 0xFFFC, 0xFFFF]
    for _ in range(300):
        addr = rng.choice(addrs)
        kind = rng.random()
        if kind < 0.35:
            script.write(addr, rng.getrandbits(32))
        elif kind < 0.7:
            script.read(addr)
        elif kind < 0.85:
            script.block_write(addr, [rng.getrandbits(16) for _ in range(rng.choice([1, 1, 2, 3, 5, 17]))])
        else:
            script.block_read(addr, rng.choice([1, 1, 2, 3, 5, 17]))
        if rng.random() < 0.2:
            # Bytes that are not a command, where a command should start.
            bench.send(bytes(rng.choice([0x00, 0x51, 0x53, 0x56, 0x58, 0x73, 0x76, 0xFF])
                             for _ in range(rng.randrange(1, 4))))

    await script.run_and_check()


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
async def block_byte_order(dut):
    """Spelled out by hand, like byte_order."""
    bench = Bench(dut)
    await bench.reset()
    # Three values to 0x1234: count field is 3 - 1.
    bench.send([0x77, 0x34, 0x12, 0x02, 0x00, 0x11, 0x22, 0x33, 0x44, 0x55, 0x66])
    # Two reads of the stream register at 0x9000: count field is 2 - 1.
    bench.send([0x72, 0x00, 0x90, 0x01, 0x00])
    # A plain read after it is still understood.
    bench.send([0x52, 0x34, 0x12])
    await bench.run_until_idle()

    model = Target()
    first, second = model.read(0x9000), model.read(0x9000)
    assert first & 0xFFFF != second & 0xFFFF
    assert bench.bus_log == [("W", 0x1234, 0x2211), ("W", 0x1234, 0x4433), ("W", 0x1234, 0x6655),
                             ("R", 0x9000), ("R", 0x9000), ("R", 0x1234)]
    assert bench.replies == [first & 0xFF, (first >> 8) & 0xFF, second & 0xFF, (second >> 8) & 0xFF,
                             0x55, 0x66, 0x00, 0x00]


@cocotb.test()
async def long_blocks(dut):
    """Counts that need both bytes of the count field."""
    bench = Bench(dut, 1.0, 0.7, 0.7)
    await bench.reset()
    script = Script(bench)
    rng = random.Random(5)
    script.block_write(0x0104, [rng.getrandbits(16) for _ in range(300)])
    script.block_read(0x8104, 258)
    script.block_write(0x0104, [0xBEEF])
    script.block_read(0x8104, 1)
    script.read(0x0104)
    await script.run_and_check()


@cocotb.test()
async def half_block_times_out(dut):
    bench = Bench(dut)
    await bench.reset()

    # A block write of five values that stops in the middle of the third.
    bench.send(block_write_cmd(0x0020, [0x1111, 0x2222, 0x3333, 0x4444, 0x5555])[:5 + 5])
    bench.pause(TIMEOUT_CLOCKS + 2)
    # A block read whose count never arrives.
    bench.send(block_read_cmd(0x8020, 9)[:4])
    bench.pause(TIMEOUT_CLOCKS + 2)
    bench.send(read_cmd(0x0020))
    await bench.run_until_idle()

    # The two whole values were written; the rest of both blocks is forgotten.
    assert bench.bus_log == [("W", 0x0020, 0x1111), ("W", 0x0020, 0x2222), ("R", 0x0020)]
    assert bench.replies == [0x22, 0x22, 0x00, 0x00]


@cocotb.test()
async def slow_bus_does_not_time_out(dut):
    """The timeout measures silence from the PC, not time spent waiting for
    the bus: here the bus takes longer than the timeout for most accesses."""
    bench = Bench(dut, 1.0, 1.0, 0.01)
    await bench.reset()
    script = Script(bench)
    script.block_write(0x0030, [0x0A0A, 0x0B0B, 0x0C0C, 0x0D0D])
    script.block_read(0x8030, 4)
    script.write(0x0034, 0x12345678)
    script.read(0x0034)
    await script.run_and_check()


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
