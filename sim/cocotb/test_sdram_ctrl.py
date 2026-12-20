"""cocotb test for rtl/mem/sdram_ctrl.sv against sim/models/sdram_model.sv.

Top level is sim/cocotb/tb_sdram.sv. The model checks every command against
the datasheet times in nanoseconds and counts violations; each test here ends
by requiring that count to be zero, on top of checking the data.

The whole set runs three times: at 25 MHz with CAS latency 2 (where nearly
every wait is a single clock), at 100 MHz with CAS latency 3 (where the waits
are several clocks each), and as the board has it: 83.33 MHz, CAS latency 2,
and the pin registers that make read data 4 clocks later (a read delay of
6). The datasheet's times make other numbers of clocks there than in the
other two, so it is run for itself and not taken on trust from them.
"""

import os
import random
from pathlib import Path

import cocotb
import pytest
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, Timer
from cocotb.utils import get_sim_time
from cocotb_tools.runner import get_runner

ROOT = Path(__file__).resolve().parents[2]

CLK_HZ = int(os.environ.get("SDRAM_CLK_HZ", "25000000"))
CLK_PS = round(1e12 / CLK_HZ)

# Clocks from one accepted request to the next when requests never pause and
# every one is for a different row, (read, write), worked out by hand from the
# datasheet times.
CLOCKS_PER_ROW = {25_000_000: (3, 4), 100_000_000: (8, 8), 83_333_333: (7, 7)}

# Clocks a WRITE must keep away from the READ before it: the read delay (CAS
# latency, and 4 more with the board's pin registers) + 2.
TURN_CLOCKS = {25_000_000: 4, 100_000_000: 5, 83_333_333: 8}


class Bench:
    def __init__(self, dut):
        self.dut = dut
        self.answers = []  # read data, in the order it came back
        self.pin_errors = []

    async def start(self):
        dut = self.dut
        cocotb.start_soon(Clock(dut.clk, CLK_PS, unit="ps").start())
        dut.rst.value = 1
        dut.req_valid.value = 0
        dut.req_write.value = 0
        dut.req_addr.value = 0
        dut.req_wdata.value = 0
        await ClockCycles(dut.clk, 3)
        await FallingEdge(dut.clk)
        dut.rst.value = 0
        cocotb.start_soon(self._watch_pins())

    async def _watch_pins(self):
        """One rule the SDRAM model does not check, because it is about margin
        rather than about a collision: after a READ, the data pins get
        TURN_CLOCKS clocks before a WRITE drives them."""
        dut = self.dut
        since_read = 1000   # clocks since a READ was on the pins
        while True:
            await FallingEdge(dut.clk)
            command = (int(dut.sdram_csn.value) << 3 | int(dut.sdram_rasn.value) << 2
                       | int(dut.sdram_casn.value) << 1 | int(dut.sdram_wen.value))
            since_read += 1
            if command == 0b0100 and since_read < TURN_CLOCKS[CLK_HZ]:
                self.pin_errors.append(f"WRITE {since_read} clocks after a READ")
            if command == 0b0101:
                since_read = 0

    async def wait_init(self):
        while not int(self.dut.init_done.value):
            await ClockCycles(self.dut.clk, 100)
        await FallingEdge(self.dut.clk)

    async def step(self, request=None):
        """One clock. `request` is None, ("W", addr, data) or ("R", addr).
        Returns True if the request was taken."""
        dut = self.dut
        dut.req_valid.value = int(request is not None)
        if request is not None:
            dut.req_write.value = int(request[0] == "W")
            dut.req_addr.value = request[1]
            dut.req_wdata.value = request[2] if request[0] == "W" else 0
        # req_ready depends on the request (is it for the open row?), so let
        # the simulator work it out before looking.
        await Timer(1, unit="ns")
        taken = request is not None and bool(int(dut.req_ready.value))
        if int(dut.rsp_valid.value):
            self.answers.append(int(dut.rsp_rdata.value))
        await FallingEdge(dut.clk)
        return taken

    async def do(self, request):
        """Offer a request until it is taken; returns the clocks that took."""
        clocks = 1
        while not await self.step(request):
            clocks += 1
            assert clocks < 5000, f"request {request} was never taken"
        return clocks

    async def open_row(self, addr):
        """Wait for a refresh to pass, then write 0xFFFF to `addr` and wait
        until that is done: its row is then open, and nothing will interrupt
        for the rest of the refresh interval."""
        while int(self.dut.u_ctrl.ref_cnt.value) != 3:
            await self.step()
        await self.do(("W", addr, 0xFFFF))
        for _ in range(8):
            await self.step()

    async def drain(self):
        for _ in range(12):
            await self.step()

    def check_model(self):
        assert int(self.dut.model_errors.value) == 0, "the SDRAM model reported timing or protocol errors"
        assert self.pin_errors == [], self.pin_errors[:3]


@cocotb.test()
async def start_up(dut):
    bench = Bench(dut)
    await bench.start()
    released = get_sim_time("ns")
    while not int(dut.init_done.value):
        await ClockCycles(dut.clk, 1)
    took_us = (get_sim_time("ns") - released) / 1000
    dut._log.info("start-up sequence took %.1f us", took_us)
    assert 200 <= took_us < 215
    await ClockCycles(dut.clk, 50)
    bench.check_model()


@cocotb.test()
async def address_corners(dut):
    """One value per address at the corners of the address space and at each
    single address bit: bank, row and column bits must all reach the chip."""
    bench = Bench(dut)
    await bench.start()
    await bench.wait_init()

    addrs = [0x000000, 0x000001, 0x0001FF, 0x000200, 0x3FFFFF, 0x400000, 0xBFFFFF, 0xC00000, 0xFFFFFF]
    addrs += [1 << bit for bit in range(1, 24) if (1 << bit) not in addrs]
    rng = random.Random(5)
    values = {addr: rng.getrandbits(16) for addr in addrs}

    for addr in addrs:
        await bench.do(("W", addr, values[addr]))
    for addr in addrs:
        await bench.do(("R", addr))
    await bench.drain()

    assert bench.answers == [values[addr] for addr in addrs]
    bench.check_model()


@cocotb.test()
@cocotb.parametrize(rate=[1.0, 0.5, 0.05])
async def random_traffic(dut, rate):
    """Random reads and writes for 0.6 ms, long enough for many refreshes."""
    bench = Bench(dut)
    await bench.start()
    await bench.wait_init()

    rng = random.Random(9)
    pool = [rng.getrandbits(24) for _ in range(40)] + [0x000000, 0xFFFFFF]
    stored, expect = {}, []
    reads = writes = 0
    request = None
    for _ in range(600_000_000 // CLK_PS):
        if request is None and rng.random() < rate:
            addr = rng.choice(pool)
            if addr in stored and rng.random() < 0.5:
                request = ("R", addr)
            else:
                request = ("W", addr, rng.getrandbits(16))
        if await bench.step(request):
            if request[0] == "W":
                stored[request[1]] = request[2]
                writes += 1
            else:
                expect.append(stored[request[1]])
                reads += 1
            request = None
    await bench.drain()

    dut._log.info("%d writes, %d reads", writes, reads)
    assert reads > 50 and writes > 50
    assert bench.answers == expect
    bench.check_model()


@cocotb.test()
async def row_after_row(dut):
    """Every request for a different row: each one costs a full
    ACTIVATE - access - PRECHARGE cycle."""
    bench = Bench(dut)
    await bench.start()
    await bench.wait_init()
    read_clocks, write_clocks = CLOCKS_PER_ROW[CLK_HZ]

    count = 400
    addrs = [0x123400 + n * 0x200 + n for n in range(count)]
    clocks = 0
    for n, addr in enumerate(addrs):
        clocks += await bench.do(("W", addr, n ^ 0x5A5A))
    per_write = clocks / count
    clocks = 0
    for addr in addrs:
        clocks += await bench.do(("R", addr))
    per_read = clocks / count
    await bench.drain()

    dut._log.info("%.2f clocks per write, %.2f clocks per read (refreshes included)", per_write, per_read)
    assert bench.answers == [n ^ 0x5A5A for n in range(count)]
    # A few percent on top for the refreshes that slip in between.
    assert write_clocks <= per_write < write_clocks * 1.06
    assert read_clocks <= per_read < read_clocks * 1.06
    bench.check_model()


@cocotb.test()
async def within_a_row(dut):
    """Sequential addresses: one word per clock, apart from row changes
    (every 512 words) and refreshes. 1300 words from the middle of a row
    cross three row boundaries, one of them a bank boundary."""
    bench = Bench(dut)
    await bench.start()
    await bench.wait_init()

    count = 1300
    first = 0x3FFE00 - 400
    clocks = 0
    for n in range(count):
        clocks += await bench.do(("W", first + n, (n * 7) & 0xFFFF))
    per_write = clocks / count
    clocks = 0
    for n in range(count):
        clocks += await bench.do(("R", first + n))
    per_read = clocks / count
    await bench.drain()

    dut._log.info("%.3f clocks per write, %.3f clocks per read (row changes and refreshes included)",
                  per_write, per_read)
    assert bench.answers == [(n * 7) & 0xFFFF for n in range(count)]
    assert 1.0 <= per_write < 1.12
    assert 1.0 <= per_read < 1.12
    bench.check_model()


@cocotb.test()
async def one_word_per_clock(dut):
    """Within one refresh interval and one row nothing interrupts: 60 writes
    take exactly 60 clocks, and so do 60 reads; the answers come one per clock.
    (At 25 MHz a refresh interval is 195 clocks.)"""
    bench = Bench(dut)
    await bench.start()
    await bench.wait_init()

    await bench.open_row(0x654321)
    for n in range(60):
        assert await bench.do(("W", 0x654300 + n, 0x1000 + n)) == 1
    await bench.do(("R", 0x654321))
    answers_before = len(bench.answers)
    for n in range(60):
        assert await bench.do(("R", 0x654300 + n)) == 1
        # The pipeline is full after a few clocks: from then on, one answer a clock.
        if n >= 10:
            assert len(bench.answers) == answers_before + 1
        answers_before = len(bench.answers)
    await bench.drain()

    assert bench.answers == [0x1021] + [0x1000 + n for n in range(60)]
    bench.check_model()


@cocotb.test()
async def read_then_write(dut):
    """A write right after a read waits until the read data has left the data
    pins; a read right after a write does not wait."""
    bench = Bench(dut)
    await bench.start()
    await bench.wait_init()

    await bench.open_row(0x0AB1FF)
    assert await bench.do(("W", 0x0AB000, 0x1111)) == 1
    assert await bench.do(("R", 0x0AB000)) == 1          # write, then read: no wait
    assert await bench.do(("W", 0x0AB001, 0x2222)) == TURN_CLOCKS[CLK_HZ]
    assert await bench.do(("W", 0x0AB002, 0x3333)) == 1
    assert await bench.do(("R", 0x0AB001)) == 1
    assert await bench.do(("R", 0x0AB002)) == 1
    assert await bench.do(("R", 0x0AB000)) == 1
    await bench.drain()

    assert bench.answers == [0x1111, 0x2222, 0x3333, 0x1111]
    bench.check_model()


@cocotb.test()
async def read_then_write_in_another_row(dut):
    """The pause between a READ and a WRITE holds across a change of row too.
    At 25 MHz closing one row and opening another takes fewer clocks than the
    pause, so the first WRITE in the new row has to wait for it."""
    bench = Bench(dut)
    await bench.start()
    await bench.wait_init()

    for n in range(40):
        await bench.do(("W", 0x100000 + n * 0x200, n))
        await bench.do(("R", 0x100000 + n * 0x200))
        await bench.do(("W", 0x300000 + n * 0x200, n ^ 0xFF))
    for n in range(40):
        await bench.do(("R", 0x300000 + n * 0x200))
    await bench.drain()

    assert bench.answers == list(range(40)) + [n ^ 0xFF for n in range(40)]
    bench.check_model()


@cocotb.test()
async def one_row_for_a_long_time(dut):
    """Requests for the open row never stop for 0.2 ms, 25 refresh intervals.
    The refreshes must still happen on time: the model checks that any 32 of
    them in a row fit in 250 us."""
    bench = Bench(dut)
    await bench.start()
    await bench.wait_init()

    for _ in range(300_000_000 // CLK_PS):   # 0.3 ms idle: 38 refreshes on record
        await bench.step()
    rng = random.Random(3)
    stored, expect = {}, []
    waits = []
    for _ in range(200_000_000 // CLK_PS // 2):
        addr = 0x7FFE00 + rng.randrange(0x200)
        if addr in stored and rng.random() < 0.5:
            waits.append(await bench.do(("R", addr)))
            expect.append(stored[addr])
        else:
            stored[addr] = rng.getrandbits(16)
            waits.append(await bench.do(("W", addr, stored[addr])))
    for _ in range(40_000_000 // CLK_PS):    # room for the next few refreshes
        await bench.step()

    assert bench.answers == expect
    assert max(waits) > 6, "no refresh ever interrupted the run"
    bench.check_model()


@cocotb.test()
@cocotb.parametrize(rate=[1.0, 0.7, 0.2])
async def random_traffic_in_few_rows(dut, rate):
    """Random reads and writes for 0.4 ms in three rows (one of them next to
    another in memory), so that most requests find their row open and the
    rest force a change of row at every possible moment."""
    bench = Bench(dut)
    await bench.start()
    await bench.wait_init()

    rng = random.Random(21)
    rows = [0x2A5E00, 0x2A6000, 0xC00000]
    stored, expect = {}, []
    reads = writes = taken_at_once = 0
    request, waited = None, 0
    for _ in range(400_000_000 // CLK_PS):
        if request is None and rng.random() < rate:
            row = rng.choices(rows, weights=[8, 3, 1])[0] if rng.random() < 0.15 or not stored else last_row
            last_row = row
            addr = row + rng.randrange(0x200)
            if rng.random() < 0.3 and stored:
                addr = rng.choice(list(stored))
                last_row = addr & ~0x1FF
            if addr in stored and rng.random() < 0.6:
                request = ("R", addr)
            else:
                request = ("W", addr, rng.getrandbits(16))
            waited = 0
        if await bench.step(request):
            if request[0] == "W":
                stored[request[1]] = request[2]
                writes += 1
            else:
                expect.append(stored[request[1]])
                reads += 1
            taken_at_once += (waited == 0)
            request = None
        else:
            waited += 1
    await bench.drain()

    dut._log.info("%d writes, %d reads, %d of them taken without waiting", writes, reads, taken_at_once)
    assert reads > 500 and writes > 500
    assert taken_at_once > (reads + writes) // 4
    assert bench.answers == expect
    bench.check_model()


@pytest.mark.parametrize("clk_hz,cas_latency,pads", [(25_000_000, 2, 0), (100_000_000, 3, 0), (83_333_333, 2, 1)])
def test_sdram_ctrl(clk_hz, cas_latency, pads):
    build_dir = ROOT / "build" / "cocotb" / f"sdram_ctrl_{clk_hz // 1_000_000}mhz"
    runner = get_runner("verilator")
    runner.build(
        sources=[
            ROOT / "sim" / "cocotb" / "tb_sdram.sv",
            ROOT / "rtl" / "mem" / "sdram_ctrl.sv",
            ROOT / "rtl" / "mem" / "mem_same_row.sv",
            ROOT / "rtl" / "common" / "promise.sv",
            ROOT / "sim" / "models" / "sdram_model.sv",
        ],
        hdl_toplevel="tb_sdram",
        parameters={"CLK_HZ": clk_hz, "CAS_LATENCY": cas_latency, "PADS": pads},
        build_args=["-Wall"],
        timescale=("1ns", "1ps"),
        build_dir=build_dir,
        always=True,
    )
    runner.test(
        hdl_toplevel="tb_sdram",
        test_module="test_sdram_ctrl",
        build_dir=build_dir,
        test_dir=build_dir,
        extra_env={"SDRAM_CLK_HZ": str(clk_hz)},
    )
