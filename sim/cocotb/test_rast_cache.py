"""cocotb test for rtl/rast/rast_cache.sv, the texture cache.

A user here does what the rasteriser does: it offers one lookup after the
other, a new one in every clock if it likes, and when one misses it waits
until the cache is no longer busy and starts again with the one that missed.
Like the rasteriser, it learns of a miss a clock late: the next lookup is
then already offered, and the cache must drop it.
A memory answers the cache's reads, with random pauses, from a table in
which every word is different. Every word that a lookup returns must be the
memory's word at that address.

The cache under test keeps 8 blocks of 64 words, so that blocks push each
other out all the time.
"""

import random
from collections import deque
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, RisingEdge
from cocotb_tools.runner import get_runner

ROOT = Path(__file__).resolve().parents[2]

AW, BLOCK, SETS = 24, 6, 3
BKW, WW = AW - BLOCK, BLOCK - 2
LATENCY = 3


def word_at(addr):
    """What the memory holds: a different word at every address nearby."""
    return (addr * 0x9E37 + (addr >> 7) * 0x51) & 0xFFFF


class Memory:
    """Answers the cache's reads in order, each a few clocks later, and now
    and then does not take a request or holds an answer back."""

    def __init__(self, dut, rng, stall=0.3):
        self.dut, self.rng, self.stall = dut, rng, stall
        self.reads = []
        self.waiting = deque()

    async def run(self):
        dut = self.dut
        dut.req_ready.value = 0
        dut.rsp_valid.value = 0
        clock = 0
        while True:
            await RisingEdge(dut.clk)
            clock += 1
            if int(dut.req_valid.value) and int(dut.req_ready.value):
                addr = int(dut.req_addr.value)
                self.reads.append(addr)
                self.waiting.append((clock + 2, addr))
            await FallingEdge(dut.clk)
            dut.req_ready.value = int(self.rng.random() >= self.stall)
            if self.waiting and self.waiting[0][0] <= clock and self.rng.random() >= self.stall:
                dut.rsp_valid.value = 1
                dut.rsp_rdata.value = word_at(self.waiting.popleft()[1])
            else:
                dut.rsp_valid.value = 0


async def start(dut, seed=1, stall=0.3):
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    memory = Memory(dut, random.Random(seed), stall)
    cocotb.start_soon(memory.run())
    dut.rst.value = 1
    dut.flush.value = 0
    dut.lk_valid.value = 0
    await ClockCycles(dut.clk, 3)
    await FallingEdge(dut.clk)
    dut.rst.value = 0
    while int(dut.busy.value):        # the cache empties itself after reset
        await FallingEdge(dut.clk)
    return memory


def packed(values, width):
    return sum(value << (width * quarter) for quarter, value in enumerate(values))


async def look_up(dut, lookups, rng=None, gaps=0.0, at_once=False):
    """Do the lookups in order, as the rasteriser would. Each is (need,
    [block] * 4, [word] * 4). Returns for each the four words it got, how
    often each missed, and the clocks it all took. `at_once`: the first one
    is offered now, in the clock in which the caller has seen `busy` go low,
    and not a clock later."""
    got, misses = [None] * len(lookups), [0] * len(lookups)
    first = offer = clocks = 0          # the oldest not answered; the next to offer
    on_the_way = deque([None] * LATENCY)
    while first < len(lookups):
        if at_once:
            at_once = False
        else:
            await FallingEdge(dut.clk)
            clocks += 1
        answered = on_the_way.popleft()
        hit, miss, busy = int(dut.lk_hit.value), int(dut.lk_miss.value), int(dut.busy.value)
        assert not (hit and miss)
        if hit:
            assert answered == first, "an answer nobody was waiting for, or out of order"
            data = int(dut.lk_data.value)
            got[first] = [(data >> (16 * quarter)) & 0xFFFF for quarter in range(4)]
            first += 1
        elif miss:
            assert answered == first and busy, "a miss is for the oldest lookup, and the cache is busy from then on"
            misses[first] += 1
            assert misses[first] <= 4, "the same lookup missed a fifth time"
            offer = first                   # those behind it were dropped: again from here
            on_the_way = deque([None] * (LATENCY - 1))
        else:
            assert answered is None, "a lookup got no answer"
        if miss and first + 1 < len(lookups):
            # The lookup behind it, as if nothing had happened: no answer is to come for it.
            need, blocks, words = lookups[first + 1]
            dut.lk_valid.value = 1
            dut.lk_need.value = need
            dut.lk_block.value = packed(blocks, BKW)
            dut.lk_word.value = packed(words, WW)
            on_the_way.append(None)
        elif offer < len(lookups) and not busy and not miss and not (rng and rng.random() < gaps):
            need, blocks, words = lookups[offer]
            dut.lk_valid.value = 1
            dut.lk_need.value = need
            dut.lk_block.value = packed(blocks, BKW)
            dut.lk_word.value = packed(words, WW)
            on_the_way.append(offer)
            offer += 1
        else:
            dut.lk_valid.value = 0
            on_the_way.append(None)
    dut.lk_valid.value = 0
    return got, misses, clocks


def check(lookups, got):
    for (need, blocks, words), data in zip(lookups, got):
        for quarter in range(4):
            if need >> quarter & 1:
                addr = blocks[quarter] << BLOCK | words[quarter] << 2 | quarter
                assert data[quarter] == word_at(addr), f"address {addr:#x}: {data[quarter]:#x}"


def some_lookups(rng, count, blocks_around, need=None):
    """Lookups as textures make them: the four words' blocks are the same
    one or neighbours, whose numbers differ in the lowest two bits only."""
    lookups = []
    for _ in range(count):
        near = rng.choice(blocks_around) & ~3
        lookups.append((rng.randrange(16) if need is None else need,
                        [near | rng.randrange(4) if rng.random() < 0.3 else near for _ in range(4)],
                        [rng.randrange(1 << WW) for _ in range(4)]))
    return lookups


@cocotb.test()
async def every_word_is_the_memorys(dut):
    """Random lookups among more blocks than the cache keeps, with a memory
    that dawdles: every word is right, nothing misses more than four times,
    and every fetch is 64 reads of one block, in order."""
    memory = await start(dut)
    rng = random.Random(2)
    around = [rng.randrange(1 << BKW) for _ in range(6)] + [0, (1 << BKW) - 4]
    lookups = some_lookups(rng, 1500, around)
    got, misses, _clocks = await look_up(dut, lookups, rng, gaps=0.2)
    check(lookups, got)
    assert max(misses) <= 4 and sum(misses) > 100
    assert all(not misses[i] for i, (need, _b, _w) in enumerate(lookups) if need == 0)   # nothing needed: nothing fetched
    fetches = int(dut.fetches.value)
    assert fetches == sum(misses) and len(memory.reads) == 64 * fetches
    for i in range(0, len(memory.reads), 64):
        assert memory.reads[i] % 64 == 0 and memory.reads[i:i + 64] == list(range(memory.reads[i], memory.reads[i] + 64))


@cocotb.test()
async def what_is_there_costs_nothing(dut):
    """Blocks that all fit: the second time round there is not one read, and
    a lookup is answered in every clock. After a flush, and after a reset,
    everything is fetched again."""
    memory = await start(dut, stall=0.0)
    rng = random.Random(3)
    lookups = some_lookups(rng, 400, [0x1230, 0x1234], need=15)     # 8 blocks, one for each place
    got, misses, _clocks = await look_up(dut, lookups)
    check(lookups, got)
    blocks = {block for _need, four, _words in lookups for block in four}
    assert sum(misses) == len(blocks) == 8 and len(memory.reads) == 64 * 8

    del memory.reads[:]
    got, misses, clocks = await look_up(dut, lookups)
    check(lookups, got)
    assert sum(misses) == 0 and memory.reads == [] and clocks == len(lookups) + LATENCY
    assert int(dut.fetches.value) == 8

    for forget in ("flush", "rst"):
        getattr(dut, forget).value = 1
        await FallingEdge(dut.clk)
        getattr(dut, forget).value = 0
        await FallingEdge(dut.clk)
        assert int(dut.busy.value) and int(dut.fetches.value) == 0
        emptying = 1
        while int(dut.busy.value):
            await FallingEdge(dut.clk)
            emptying += 1
        assert emptying >= 1 << SETS
        # The place that was emptied last, asked about in the first clock
        # that the cache is not busy: its block is gone like the others.
        again = [(15, [0x1237] * 4, [3] * 4)] + lookups
        got, misses, _clocks = await look_up(dut, again, at_once=True)
        check(again, got)
        assert misses[0] == 1 and sum(misses) == 8 and int(dut.fetches.value) == 8


@cocotb.test()
async def blocks_push_each_other_out(dut):
    """Two blocks whose numbers end in the same bits, in turn: each lookup
    fetches its block again, and gets its own block's words. The lookup
    right behind a fetch always finds the block."""
    await start(dut, stall=0.1)
    one, other = 0x0105, 0x0105 + (1 << SETS) * 37
    lookups = [(1 << (i % 4), [(one, other)[i // 3 % 2]] * 4, [i % 16] * 4) for i in range(60)]
    got, misses, _clocks = await look_up(dut, lookups)
    check(lookups, got)
    assert misses == [1 if i % 3 == 0 else 0 for i in range(60)]


@cocotb.test()
async def four_blocks_for_one_lookup(dut):
    """A lookup at the corner of four blocks misses four times, once for
    each, and then has all four words."""
    memory = await start(dut)
    lookups = [(15, [0x2000, 0x2001, 0x2002, 0x2003], [15, 10, 5, 0])]
    got, misses, _clocks = await look_up(dut, lookups)
    check(lookups, got)
    assert misses == [4] and [addr >> BLOCK for addr in memory.reads[::64]] == [0x2000, 0x2001, 0x2002, 0x2003]
    # With only the last quarter needed, only its block is asked about.
    await start(dut)
    got, misses, _clocks = await look_up(dut, [(8, [0x2000, 0x2001, 0x2002, 0x2003], [15, 10, 5, 0])])
    assert misses == [1] and int(dut.fetches.value) == 1


def test_rast_cache():
    build_dir = ROOT / "build" / "cocotb" / "rast_cache"
    rtl = ROOT / "rtl"
    runner = get_runner("verilator")
    runner.build(
        sources=[rtl / "rast" / "rast_cache.sv", rtl / "rast" / "rast_texram.sv", rtl / "common" / "ram_dual_clock.sv",
                 rtl / "common" / "promise.sv"],
        hdl_toplevel="rast_cache",
        parameters={"AW": AW, "BLOCK": BLOCK, "SETS": SETS},
        build_args=["-Wall"],
        timescale=("1ns", "1ps"),
        build_dir=build_dir,
        always=True,
    )
    runner.test(hdl_toplevel="rast_cache", test_module="test_rast_cache", build_dir=build_dir, test_dir=build_dir)
