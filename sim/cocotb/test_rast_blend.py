"""cocotb test for rtl/rast/rast_blend.sv, the pixels' way to the memory.

The test is the engine on one side (pixels with an address, a colour of 8
bits a part and a dithering number, offered when it pleases) and the memory
on the other (takes a request when it pleases, answers a read some clocks
later, at least two). Every word the unit writes is compared with the
reference model's arithmetic (sim/models/raster_model.py, "Blending"), and
the reads and the writes each have to come in the pixels' order.
"""

import random
import sys
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, Timer
from cocotb_tools.runner import get_runner

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "sim" / "models"))

import raster_model as rm  # noqa: E402

MASK = (1 << 24) - 1


def expected(mode, alpha, color, dither, there, dithering=True):
    """The word written for a pixel: as the model's _pixel and to565 have
    it. `dither` is the pattern's number as the engine hands it over: half
    the model's, 0 to 7, and 0 without dithering."""
    parts = [(color >> 16) & 0xFF, (color >> 8) & 0xFF, color & 0xFF]
    if mode != "off":
        weight = alpha + (alpha >> 7)
        was = rm.expand565(there)
        if mode == "add":
            parts = [min(255, d + ((c * weight) >> 8)) for c, d in zip(parts, was)]
        elif mode == "multiply":
            parts = [(d * (c + (c >> 7))) >> 8 for c, d in zip(parts, was)]
        elif mode == "premultiplied":
            parts = [min(255, c + d + ((-d * weight) >> 8)) for c, d in zip(parts, was)]
        else:
            parts = [d + (((c - d) * weight) >> 8) for c, d in zip(parts, was)]
    r, g, b = parts
    if dithering:
        r, g, b = r - (r >> 5) + dither, g - (g >> 6) + (dither >> 1), b - (b >> 5) + dither
    return (r >> 3) << 11 | (g >> 2) << 5 | (b >> 3)


class Bench:
    def __init__(self, dut, seed, offer=1.0, ready=1.0):
        self.dut, self.rng = dut, random.Random(seed)
        self.offer, self.ready = offer, ready      # how often a pixel is offered, the memory is ready
        self.mem = {}
        self.reads, self.writes = [], []           # as the memory took them
        self.order = []                            # 'r' and 'w' in the order taken
        self.answers = []
        self.clock = 0
        self.errors = []

    async def start(self, mode, dithering=True):
        dut = self.dut
        cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
        dut.rst.value = 1
        dut.blend.value = int(mode != "off")
        dut.blend_mode.value = {"add": 1, "multiply": 2, "premultiplied": 3}.get(mode, 0)
        dut.dither.value = int(dithering)
        dut.in_valid.value = 0
        dut.read_ready.value = dut.write_ready.value = 0
        dut.rsp_valid.value = 0
        await ClockCycles(dut.clk, 3)
        await FallingEdge(dut.clk)
        dut.rst.value = 0

    async def run(self, pixels, mode):
        """Offer the pixels; returns when all are written and the unit says
        it is empty. Inputs are set at a falling edge, and what the rising
        edge after it will do is read off a moment later."""
        dut, rng = self.dut, self.rng
        todo = list(pixels)
        offering = False         # in_valid is high, with todo[0]
        held = 0                 # let in, not yet written
        due = 0                  # reads taken, not yet answered
        quiet = 0
        limit = self.clock + 400 * len(pixels) + 1000
        while quiet < 4:
            await FallingEdge(dut.clk)
            self.clock += 1
            assert self.clock < limit, f"stuck: {len(todo)} pixels to offer, {held} held, {due} answers due"
            if int(dut.busy.value) != (held > 0):
                self.errors.append(f"clock {self.clock}: busy is {int(dut.busy.value)} with {held} pixels held")
            if int(dut.reading.value) != (due > 0):
                self.errors.append(f"clock {self.clock}: reading is {int(dut.reading.value)}, {due} answers due")

            answer = bool(self.answers) and self.answers[0][0] <= self.clock
            dut.rsp_valid.value = int(answer)
            dut.rsp_rdata.value = self.answers.pop(0)[1] if answer else rng.getrandbits(16)
            dut.read_ready.value, dut.write_ready.value = (int(rng.random() < self.ready) for _ in range(2))      # each its own
            if todo and (offering or rng.random() < self.offer):      # what was offered and not taken stays
                offering = True
                dut.in_valid.value = 1
                dut.in_addr.value, dut.in_color.value, dut.in_dither.value, dut.in_alpha.value = todo[0]
            else:
                dut.in_valid.value = 0
                dut.in_addr.value = rng.getrandbits(24)
                dut.in_alpha.value = rng.getrandbits(8)

            await Timer(1, unit="ns")
            if answer:
                due -= 1
                if not int(dut.u_waiting.out_valid.value):
                    self.errors.append(f"clock {self.clock}: an answer, and the waiting pixel is not there yet")
            if offering and int(dut.in_ready.value):
                todo.pop(0)
                held += 1
                offering = False
            if int(dut.req_valid.value) and int((dut.write_ready if int(dut.req_write.value) else dut.read_ready).value):
                addr = int(dut.req_addr.value)
                if int(dut.req_write.value):
                    self.writes.append((addr, int(dut.req_wdata.value)))
                    self.mem[addr] = int(dut.req_wdata.value)
                    self.order.append("w")
                    held -= 1
                else:
                    if mode == "off":
                        self.errors.append(f"clock {self.clock}: a read without blending")
                    self.reads.append(addr)
                    self.order.append("r")
                    due += 1
                    after = max(self.clock + rng.randint(2, 7), self.answers[-1][0] + 1 if self.answers else 0)
                    self.answers.append((after, self.mem.get(addr, 0)))
            quiet = quiet + 1 if not todo and held == 0 and due == 0 else 0
        dut.in_valid.value = 0
        dut.rsp_valid.value = 0
        assert not self.errors, self.errors[:3]


def some_pixels(rng, count, base=0x1000, dithering=True):
    """Pixels next to each other in runs, as rows are; every address once."""
    pixels, addr = [], base
    while len(pixels) < count:
        addr = (addr + rng.choice([1, 1, 1, 1, 1, 7, 300])) & MASK
        color = rng.choice([0, 0xFFFFFF, rng.getrandbits(24)])
        pixels.append((addr, color, rng.choice([0, 0, 7, rng.randrange(8)]) if dithering else 0))
    return pixels


async def check(dut, mode, alpha, seed, count=600, offer=1.0, ready=1.0):
    rng = random.Random(seed)
    bench = Bench(dut, seed, offer, ready)
    dithering = seed % 3 != 0            # most with dithering, some without
    # Each pixel has an alpha of its own: the one given, mostly, and any other.
    pixels = [(*pixel, rng.choice([alpha, alpha, alpha, rng.randrange(256)])) for pixel in some_pixels(rng, count, dithering=dithering)]
    before = {addr: rng.choice([0, 0xFFFF, rng.getrandbits(16)]) for addr, _c, _t, _a in pixels}
    bench.mem = dict(before)
    await bench.start(mode, dithering)
    await bench.run(pixels, mode)
    want = [(addr, expected(mode, own, color, dither, before[addr], dithering)) for addr, color, dither, own in pixels]
    assert bench.writes == want, next((n, got, exp) for n, (got, exp) in enumerate(zip(bench.writes, want)) if got != exp)
    assert bench.reads == ([] if mode == "off" else [addr for addr, _c, _t, _a in pixels])
    return bench


@cocotb.test()
async def without_blending(dut):
    """Pixels go straight through: dithered, cut to 16 bits, written; a
    pixel a clock when the memory keeps up, and nothing is read."""
    for seed, (offer, ready) in enumerate([(1.0, 1.0), (0.6, 1.0), (1.0, 0.5), (0.3, 0.3)]):
        bench = await check(dut, "off", seed * 37 % 256, seed, offer=offer, ready=ready)
        if (offer, ready) == (1.0, 1.0):
            assert bench.clock < 600 + 30, f"{bench.clock} clocks for 600 pixels"
    assert expected("off", 0, 0x123456, 0, 0xFFFF, False) == (0x12 >> 3) << 11 | (0x34 >> 2) << 5 | (0x56 >> 3)
    assert expected("off", 0, 0xFFFFFF, 7, 0) == 0xFFFF            # 255 - 7 + 7: white stays white
    # What the unit is given and the model's to565 are the same thing.
    rng = random.Random(1)
    for _ in range(200):
        r, g, b, x, y = (rng.randrange(256) for _ in range(5))
        assert expected("off", 0, r << 16 | g << 8 | b, rm.BAYER[y & 3][x & 3] >> 1, 0) == rm.to565(r, g, b, x, y, True)
        assert expected("off", 0, r << 16 | g << 8 | b, 0, 0, False) == rm.to565(r, g, b, x, y, False)


@cocotb.test()
async def over_what_is_there(dut):
    """Each pixel mixed with the word at its address: all of it, none of
    it, and in between, with the memory and the engine fast and slow."""
    seed = 10
    for alpha in (255, 0, 128, 127, 1, 254, 77):
        for offer, ready in ((1.0, 1.0), (0.5, 0.7)):
            seed += 1
            await check(dut, "over", alpha, seed, count=300, offer=offer, ready=ready)
    # All of the pixel is the pixel exactly; none of it, what was there.
    assert expected("over", 255, 0x123456, 0, 0xFFFF) == expected("off", 0, 0x123456, 0, 0)
    assert expected("over", 0, 0x123456, 0, 0xABCD, False) == 0xABCD


@cocotb.test()
async def added_to_what_is_there(dut):
    seed = 30
    for alpha in (255, 0, 128, 40):
        for offer, ready in ((1.0, 1.0), (0.4, 0.6)):
            seed += 1
            await check(dut, "add", alpha, seed, count=300, offer=offer, ready=ready)
    assert expected("add", 255, 0xFFFFFF, 0, 0x8410, False) == 0xFFFF     # stops at white
    assert expected("add", 255, 0x000000, 0, 0x8410, False) == 0x8410


@cocotb.test()
async def multiplied_with_what_is_there(dut):
    """The multiplying blend mode: what is there times the pixel, whatever
    the alpha."""
    seed = 50
    for alpha in (255, 0, 128):
        for offer, ready in ((1.0, 1.0), (0.4, 0.6)):
            seed += 1
            await check(dut, "multiply", alpha, seed, count=300, offer=offer, ready=ready)
    assert expected("multiply", 0, 0xFFFFFF, 0, 0x8410, False) == 0x8410      # white leaves what is there
    assert expected("multiply", 255, 0x000000, 0, 0xFFFF, False) == 0         # black makes it black
    assert expected("multiply", 77, 0x808080, 0, 0xFFFF, False) == 0x8410     # half of white (128 * 255 / 256, cut)


@cocotb.test()
async def premultiplied(dut):
    """The premultiplied blend mode: the pixel as it is, plus the rest of
    its alpha of what is there, stopping at white."""
    seed = 70
    for alpha in (255, 0, 128, 127, 1, 254, 77):
        for offer, ready in ((1.0, 1.0), (0.5, 0.7)):
            seed += 1
            await check(dut, "premultiplied", alpha, seed, count=300, offer=offer, ready=ready)
    assert expected("premultiplied", 255, 0x123456, 0, 0xFFFF, False) == expected("off", 0, 0x123456, 0, 0, False)
    assert expected("premultiplied", 0, 0x000000, 0, 0xABCD, False) == 0xABCD
    assert expected("premultiplied", 0, 0xFFFFFF, 0, 0x8410, False) == 0xFFFF  # alpha 0 and a colour: added


@cocotb.test()
async def reads_and_writes_in_runs(dut):
    """With blending the memory is asked for reads next to each other and
    then for writes next to each other, not one of each in turn: once the
    writing has begun it goes on until everything let in is written. With
    pixels arriving all the time, the runs are long."""
    bench = await check(dut, "over", 100, 50, count=2000)
    changes = sum(1 for a, b in zip(bench.order, bench.order[1:]) if a != b)
    assert changes < 2 * 2000 / 20, f"{changes} changes between reading and writing for 2000 pixels"
    held = 0
    writing = False
    for what in bench.order:
        if what == "r":
            assert not writing, "a read while pixels are still to be written"
            held += 1
        else:
            held -= 1
            writing = held > 0
    assert bench.clock < 3 * 2000, f"{bench.clock} clocks for 2000 blended pixels"
    dut._log.info(f"2000 blended pixels: {bench.clock} clocks, {changes} changes between reading and writing")
    # Pixels that come one at a time, with pauses: each is written all the same.
    bench = await check(dut, "over", 200, 51, count=200, offer=0.05)
    assert len(bench.writes) == 200


def test_rast_blend():
    sim = get_runner("verilator")
    build_dir = ROOT / "build" / "cocotb" / "rast_blend"
    sim.build(
        sources=[ROOT / "rtl" / "rast" / "rast_blend.sv", ROOT / "rtl" / "common" / "fifo_sync.sv"],
        hdl_toplevel="rast_blend",
        build_dir=build_dir,
        build_args=["--timing", "-Wall", "-Wno-fatal"],
        always=True,
    )
    sim.test(hdl_toplevel="rast_blend", test_module="test_rast_blend", build_dir=build_dir, test_dir=build_dir)
