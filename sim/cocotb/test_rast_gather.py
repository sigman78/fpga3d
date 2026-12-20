"""cocotb test for rtl/rast/rast_gather.sv: a triangle's list of values at
the corners, made of three corners that are in the memory of corners.

Top level is sim/cocotb/tb_gather.sv: the memory, the module, and a list of
62 words written as the register block writes it. What must be in the list
at the end is what the reference model makes of the same three corners
(`gather` in sim/models/raster_model.py), word for word: the places the
model names, and no other place written. `gather` is checked against
Python's sort and against fractions in test_raster_model.py. So this test is
"the hardware is the model", for

  - corners of any sixteen words, and corners as a picture has them;
  - every mode (shading, texture, perspective, levels);
  - corners in one row, at one place, one corner twice or three times;
  - w of every size: 0, one bit, next to 2**30, 2**31 and above, the three
    far apart or equal;
  - u and v at the ends of what 32 bits hold;
  - a corner written in the clock before `go`;
  - one triangle started in the clock the one before is done;
  - a reset in the middle, at every clock of a triangle.

And how long it takes.
"""

import random
import sys
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, RisingEdge, with_timeout
from cocotb_tools.runner import get_runner

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "sim" / "models"))

import raster_model as rm  # noqa: E402

M16, M32 = 0xFFFF, 0xFFFFFFFF
MOST_CLOCKS = 118                  # a triangle does not take longer: see the_model_s_words
ENDS_16 = [0, 1, M16, 0x7FFF, 0x8000, 0x8001, 0x7FFE]
ENDS_32 = [0, 1, M32, 0x7FFFFFFF, 0x80000000, 0x80000001, 0x7FFFFFFE, 0x00010000, 0xFFFF0000, 0x3FFFFFFF, 0x40000000]
MODES = [(shade, texture, persp, mip) for shade in (0, 1) for texture in (0, 1) for persp in (0, 1) for mip in (0, 1)]


def mode_of(shade, texture, persp, mip):
    return ((rm.MODE_SHADE if shade else 0) | (rm.MODE_TEXTURE if texture else 0) | (rm.MODE_PERSP if persp else 0)
            | (rm.MODE_MIP if mip else 0))


def packed(words):
    return sum(word << (16 * place) for place, word in enumerate(words))


class Bench:
    def __init__(self, dut):
        self.dut = dut
        self.kept = {}             # what the memory holds: number -> 16 words

    async def reset(self):
        dut = self.dut
        cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
        dut.go.value = dut.keep.value = 0
        dut.rst.value = 1
        for _ in range(3):
            await FallingEdge(dut.clk)
        dut.rst.value = 0
        await FallingEdge(dut.clk)
        assert not int(dut.busy.value) and not int(dut.done.value)

    async def keep(self, number, words, only=range(16)):
        """Write a corner's words (those of `only`), one a clock."""
        dut = self.dut
        corner = self.kept.setdefault(number, [0] * 16)
        for at in only:
            dut.keep.value = 1
            dut.keep_at.value = number << 4 | at
            dut.keep_word.value = words[at]
            corner[at] = words[at]
            await FallingEdge(dut.clk)
        dut.keep.value = 0

    def start(self, numbers, flags, level, first):
        dut = self.dut
        dut.go.value = 1
        dut.numbers.value = numbers[0] | numbers[1] << 8 | numbers[2] << 16
        dut.shade.value, dut.texture.value, dut.persp.value, dut.mip.value = flags
        dut.level.value = level
        dut.first.value = packed(first)

    async def gather(self, rng, numbers, flags, level, first, then=None, started=False):
        """One triangle, from `go` to `done`, against the model. `then`: the
        next one's (numbers, flags, level, first), to start in the clock of
        `done`. Returns the clocks it took."""
        dut = self.dut
        want, swapped = rm.gather([self.kept[n] for n in numbers], mode_of(*flags), level)
        if not started:
            self.start(numbers, flags, level, first)
            await FallingEdge(dut.clk)
        dut.go.value = 0
        dut.numbers.value = rng.getrandbits(24)          # the bench has taken them: these must not matter
        dut.shade.value, dut.texture.value, dut.persp.value, dut.mip.value = (rng.getrandbits(1) for _ in range(4))
        dut.level.value = rng.getrandbits(16)
        dut.first.value = rng.getrandbits(16 * rm.PARAMS)
        name = f"corners {[self.kept[n][:11] for n in numbers]}, shade/texture/perspective/levels {flags}"
        assert int(dut.busy.value) and not int(dut.done.value), f"{name}: not busy after `go`"
        await with_timeout(RisingEdge(dut.done), 10 * MOST_CLOCKS, "ns")
        await FallingEdge(dut.clk)
        assert int(dut.done.value) and not int(dut.busy.value), f"{name}: busy with `done`"
        assert not int(dut.bad_write.value), f"{name}: a place written twice, or with `done`"
        written, got = int(dut.written.value), int(dut.list.value)
        places = sum(1 << place for place in want)
        assert written == places, f"{name}: places written:\n  module {written:062b}\n  model  {places:062b}"
        have = [(got >> (16 * place)) & M16 for place in range(rm.PARAMS)]
        whole = [want.get(place, first[place]) for place in range(rm.PARAMS)]
        wrong = [place for place in range(rm.PARAMS) if have[place] != whole[place]]
        assert not wrong, f"{name}: places {wrong}\n  module {[have[p] for p in wrong]}\n  model  {[whole[p] for p in wrong]}"
        assert bool(int(dut.swapped.value)) == swapped, f"{name}: turned over or not"
        clocks = int(dut.clocks.value)
        assert clocks <= MOST_CLOCKS, f"{name}: {clocks} clocks"
        if then is not None:
            self.start(*then)
            await FallingEdge(dut.clk)
        return clocks


def a_corner(rng, kind):
    """Sixteen words for a kept corner."""
    words = [rng.getrandbits(16) for _ in range(16)]
    if kind == "any":
        return words
    if kind == "ends":
        words[:5] = [rng.choice(ENDS_16) for _ in range(5)]
        for at in (rm.K_U, rm.K_V, rm.K_W):
            value = rng.choice(ENDS_32)
            words[at:at + 2] = [value & M16, value >> 16]
        return words
    # As a picture has them: on or around a surface, u and v within 2,048
    # texels, w of any size.
    words[0], words[1] = (rng.randint(-200, 16 * 340) & M16, rng.randint(-200, 16 * 260) & M16)
    for at in (rm.K_U, rm.K_V):
        value = rng.randint(-(2048 << 16), 2048 << 16) & M32
        words[at:at + 2] = [value & M16, value >> 16]
    w = rng.getrandbits(rng.randint(1, 32)) if kind == "picture" else rng.choice(ENDS_32)
    words[rm.K_W:rm.K_W + 2] = [w & M16, w >> 16]
    return words


async def triangles(bench, rng, count):
    """Three corners written and a triangle made of them, `count` times.
    Returns the clocks each took, by mode."""
    seen = {}
    for n in range(count):
        kind = rng.choice(["picture", "picture", "w", "ends", "any"])
        numbers = [rng.choice([0, 1, 2, 3, 127, 128, 254, 255, rng.randrange(256)]) for _ in range(3)]
        if rng.random() < 0.1:
            numbers[1] = numbers[0]                                # one corner twice
        if rng.random() < 0.03:
            numbers = [numbers[0]] * 3
        corners = {number: a_corner(rng, kind) for number in numbers}
        row = rng.random()
        if row < 0.25:                                             # two or three in one row
            for number in numbers[:rng.choice([2, 3])]:
                corners[number][1] = corners[numbers[0]][1]
        if row < 0.08:                                             # and at one place
            for number in numbers[:rng.choice([2, 3])]:
                corners[number][0] = corners[numbers[0]][0]
        if kind != "ends" and rng.random() < 0.3:                  # w near each other: within two bits
            w = corners[numbers[0]][rm.K_W] | corners[numbers[0]][rm.K_W + 1] << 16
            for number in numbers[1:]:
                near = min(max(w + rng.randint(-w // 2, w), 0), M32)
                corners[number][rm.K_W:rm.K_W + 2] = [near & M16, near >> 16]
        this = (numbers, rng.choice(MODES), rng.getrandbits(16), [rng.getrandbits(16) for _ in range(rm.PARAMS)])
        for number in set(numbers):
            await bench.keep(number, corners[number])
        clocks = await bench.gather(rng, *this)
        seen.setdefault(this[1], []).append(clocks)
    return seen


@cocotb.test()
async def the_model_s_words(dut):
    """Many triangles of corners of every kind, in every mode: the list as
    the model's."""
    bench = Bench(dut)
    await bench.reset()
    rng = random.Random(81)
    seen = await triangles(bench, rng, 12000)
    assert set(seen) == set(MODES)
    for flags in MODES:
        clocks = seen[flags]
        dut._log.info(f"shade/texture/perspective/levels {flags}: {len(clocks)} triangles, {min(clocks)} to {max(clocks)} clocks")
    # Without perspective always the same: 23 clocks with depth only, 6 more for
    # the colours, 13 more for u and v. In perspective 46 more than that, and a
    # clock for each bit that w is moved: none and all 30 were among them.
    for flags, clocks in seen.items():
        shade, texture, persp, _mip = flags
        least = 23 + 6 * shade + (13 + 46 * persp) * texture
        assert (min(clocks), max(clocks)) == (least, least + (30 if texture and persp else 0)), flags


@cocotb.test()
async def one_after_the_other(dut):
    """A triangle started in the clock in which the one before is done; and
    one started in the clock after its last corner's last word was written."""
    bench = Bench(dut)
    await bench.reset()
    rng = random.Random(82)
    for number in range(16):
        await bench.keep(number, a_corner(rng, "picture"))
    todo = [([rng.randrange(16) for _ in range(3)], rng.choice(MODES), rng.getrandbits(16),
             [rng.getrandbits(16) for _ in range(rm.PARAMS)]) for _ in range(400)]
    started = False
    for n, this in enumerate(todo):
        then = todo[n + 1] if n + 1 < len(todo) and rng.random() < 0.7 else None
        await bench.gather(rng, *this, then=then, started=started)
        started = then is not None

    for n in range(300):
        numbers = [rng.randrange(16) for _ in range(3)]
        words = a_corner(rng, "picture")
        last = rng.choice([0, 1, 2, 4, 8, 9, 10])                  # the word that is written last: any that is used
        await bench.keep(numbers[n % 3], words, only=[at for at in range(16) if at != last] + [last])
        await bench.gather(rng, numbers, rng.choice(MODES), rng.getrandbits(16), [rng.getrandbits(16) for _ in range(rm.PARAMS)])


@cocotb.test()
async def reset_in_the_middle(dut):
    """A reset at every clock of a triangle in perspective: not busy after
    it, no word written after it, and the next triangle is right."""
    bench = Bench(dut)
    await bench.reset()
    rng = random.Random(83)
    for number in range(6):
        words = a_corner(rng, "picture")
        words[rm.K_W:rm.K_W + 2] = [rng.getrandbits(16) | 1, 0]    # w small: moved far
        await bench.keep(number, words)
    flags, level = (1, 1, 1, 1), 0x1234
    first = [rng.getrandbits(16) for _ in range(rm.PARAMS)]
    whole = await bench.gather(rng, [0, 1, 2], flags, level, first)
    assert whole > 100
    for after in range(whole + 2):
        bench.start([0, 1, 2], flags, level, first)
        await FallingEdge(dut.clk)
        dut.go.value = 0
        for _ in range(after):
            await FallingEdge(dut.clk)
        dut.rst.value = 1
        await FallingEdge(dut.clk)
        dut.rst.value = 0
        assert not int(dut.busy.value) and not int(dut.done.value), f"reset {after} clocks in: still busy"
        before = int(dut.written.value)
        for _ in range(4):
            await FallingEdge(dut.clk)
            assert not int(dut.busy.value) and not int(dut.done.value)
        assert int(dut.written.value) == before, f"reset {after} clocks in: words written afterwards"
        await bench.gather(rng, [3, 4, 5], rng.choice(MODES), rng.getrandbits(16), [rng.getrandbits(16) for _ in range(rm.PARAMS)])


def test_rast_gather():
    sim = get_runner("verilator")
    build_dir = ROOT / "build" / "cocotb" / "rast_gather"
    sim.build(
        sources=[
            ROOT / "sim" / "cocotb" / "tb_gather.sv",
            ROOT / "rtl" / "rast" / "rast_gather.sv",
            ROOT / "rtl" / "common" / "ram_dual_clock.sv",
            ROOT / "rtl" / "common" / "promise.sv",
        ],
        hdl_toplevel="tb_gather",
        build_dir=build_dir,
        build_args=["--timing", "-Wall", "-Wno-fatal"],
        always=True,
    )
    sim.test(hdl_toplevel="tb_gather", test_module="test_rast_gather", build_dir=build_dir, test_dir=build_dir)
