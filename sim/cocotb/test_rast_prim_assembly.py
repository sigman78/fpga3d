"""cocotb test for rtl/rast/rast_prim_assembly.sv: a triangle's list of
vertex attributes, made of three vertices that are in the vertex buffer.

Top level is sim/cocotb/tb_prim_assembly.sv: the vertex buffer, the module,
and a list of 80 words written as the register block writes it. What must be
in the list at the end is what the reference model makes of the same three
vertices (`assemble` in sim/models/raster_model.py), word for word: the
places the model names, and no other place written. `assemble` is checked
against Python's sort and against fractions in test_raster_model.py. So this
test is "the hardware is the model", for

  - vertices of any sixteen words, and vertices as a picture has them;
  - every mode (shading, texture, perspective, two textures, vertex alpha, colour in perspective);
  - vertices in one row, at one place, one vertex twice or three times;
  - 1/w, a floating point number, of every size: 0, exponent 1, 254 and 255, with
    a sign, the three equal, near each other or as far apart as they go;
  - u, v, u2 and v2 at the ends of what 32 bits hold;
  - a vertex written in the clock before `go`;
  - one triangle started in the clock the one before is done;
  - a reset in the middle, at every clock of a triangle.

And how long it takes.
"""

import itertools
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
MOST_CLOCKS = 165                  # a triangle does not take longer: see the_model_s_words
ENDS_16 = [0, 1, M16, 0x7FFF, 0x8000, 0x8001, 0x7FFE]
ENDS_32 = [0, 1, M32, 0x7FFFFFFF, 0x80000000, 0x80000001, 0x7FFFFFFE, 0x00010000, 0xFFFF0000, 0x3FFFFFFF, 0x40000000]
MODES = list(itertools.product((0, 1), repeat=6))      # shade, texture, persp, two, with_alpha, persp_color


def mode_of(shade, texture, persp, two, alpha, color):
    return ((rm.MODE_SHADE if shade else 0) | (rm.MODE_TEXTURE if texture else 0) | (rm.MODE_PERSP if persp else 0)
            | (rm.MODE_TWO_TEXTURES if two else 0) | (rm.MODE_VERTEX_ALPHA if alpha else 0) | (rm.MODE_PERSP_COLOR if color else 0))


def drive(dut, flags):
    (dut.shade.value, dut.texture.value, dut.persp.value, dut.two.value, dut.with_alpha.value, dut.persp_color.value) = flags


def packed(words):
    return sum(word << (16 * place) for place, word in enumerate(words))


class Bench:
    def __init__(self, dut):
        self.dut = dut
        self.vertices = {}             # what the vertex buffer holds: index -> 16 words

    async def reset(self):
        dut = self.dut
        cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
        dut.go.value = dut.vtx_we.value = 0
        dut.rst.value = 1
        for _ in range(3):
            await FallingEdge(dut.clk)
        dut.rst.value = 0
        await FallingEdge(dut.clk)
        assert not int(dut.busy.value) and not int(dut.done.value)

    async def load(self, index, words, only=range(16)):
        """Write a vertex's words (those of `only`), one a clock."""
        dut = self.dut
        vert = self.vertices.setdefault(index, [0] * 16)
        for at in only:
            dut.vtx_we.value = 1
            dut.vtx_waddr.value = index << 4 | at
            dut.vtx_wdata.value = words[at]
            vert[at] = words[at]
            await FallingEdge(dut.clk)
        dut.vtx_we.value = 0

    def start(self, indices, flags, first):
        dut = self.dut
        dut.go.value = 1
        dut.indices.value = indices[0] | indices[1] << 8 | indices[2] << 16
        drive(dut, flags)
        dut.first.value = packed(first)

    async def assemble(self, rng, indices, flags, first, then=None, started=False):
        """One triangle, from `go` to `done`, against the model. `then`: the
        next one's (indices, flags, first), to start in the clock of
        `done`. Returns the clocks it took."""
        dut = self.dut
        want, swapped = rm.assemble([self.vertices[n] for n in indices], mode_of(*flags))
        if not started:
            self.start(indices, flags, first)
            await FallingEdge(dut.clk)
        dut.go.value = 0
        dut.indices.value = rng.getrandbits(24)          # the bench has taken them: these must not matter
        drive(dut, [rng.getrandbits(1) for _ in range(6)])
        dut.first.value = rng.getrandbits(16 * rm.PLACES)
        name = f"vertices {[self.vertices[n][:15] for n in indices]}, shade/texture/perspective/two/alpha/colour in perspective {flags}"
        assert int(dut.busy.value) and not int(dut.done.value), f"{name}: not busy after `go`"
        await with_timeout(RisingEdge(dut.done), 10 * MOST_CLOCKS, "ns")
        await FallingEdge(dut.clk)
        assert int(dut.done.value) and not int(dut.busy.value), f"{name}: busy with `done`"
        assert not int(dut.bad_write.value), f"{name}: a place written twice, or with `done`"
        written, got = int(dut.written.value), int(dut.list.value)
        places = sum(1 << place for place in want)
        assert written == places, f"{name}: places written:\n  module {written:080b}\n  model  {places:080b}"
        have = [(got >> (16 * place)) & M16 for place in range(rm.PLACES)]
        whole = [want.get(place, first[place]) for place in range(rm.PLACES)]
        wrong = [place for place in range(rm.PLACES) if have[place] != whole[place]]
        assert not wrong, f"{name}: places {wrong}\n  module {[have[p] for p in wrong]}\n  model  {[whole[p] for p in wrong]}"
        assert bool(int(dut.swapped.value)) == swapped, f"{name}: turned over or not"
        clocks = int(dut.clocks.value)
        assert clocks <= MOST_CLOCKS, f"{name}: {clocks} clocks"
        if then is not None:
            self.start(*then)
            await FallingEdge(dut.clk)
        return clocks


def a_float(rng, exponent):
    """The bits of a floating point number with this exponent."""
    return exponent << 23 | rng.choice([0, 1, 0x7FFFFF, rng.getrandbits(23), rng.getrandbits(23)])


def a_vertex(rng, kind):
    """Sixteen words for a vertex in the vertex buffer."""
    words = [rng.getrandbits(16) for _ in range(16)]
    if kind == "any":
        return words
    if kind == "ends":
        words[:5] = [rng.choice(ENDS_16) for _ in range(5)]
        for at in (rm.V_U, rm.V_V, rm.V_W, rm.V_U2, rm.V_V2):
            value = rng.choice(ENDS_32)
            words[at:at + 2] = [value & M16, value >> 16]
        return words
    # As a picture has them: on or around a surface, u, v, u2 and v2 within 2,048
    # texels, 1/w of any size.
    # (Mostly the exponents are near each other: any two of 256 are 85 apart.)
    words[0], words[1] = (rng.randint(-200, 16 * 340) & M16, rng.randint(-200, 16 * 260) & M16)
    for at in (rm.V_U, rm.V_V, rm.V_U2, rm.V_V2):
        value = rng.randint(-(2048 << 16), 2048 << 16) & M32
        words[at:at + 2] = [value & M16, value >> 16]
    w = (a_float(rng, rng.randint(120, 130)) if kind == "picture" else
         rng.choice(ENDS_32) if rng.random() < 0.3 else a_float(rng, rng.choice([0, 1, 2, 30, 31, 32, 33, 127, 254, 255])))
    words[rm.V_W:rm.V_W + 2] = [w & M16, w >> 16]
    return words


async def triangles(bench, rng, count):
    """Three vertices written and a triangle made of them, `count` times.
    Returns the clocks each took, by mode."""
    seen = {}
    for n in range(count):
        kind = rng.choice(["picture", "picture", "w", "ends", "any"])
        indices = [rng.choice([0, 1, 2, 3, 127, 128, 254, 255, rng.randrange(256)]) for _ in range(3)]
        if rng.random() < 0.1:
            indices[1] = indices[0]                                # one vertex twice
        if rng.random() < 0.03:
            indices = [indices[0]] * 3
        verts = {index: a_vertex(rng, kind) for index in indices}
        row = rng.random()
        if row < 0.25:                                             # two or three in one row
            for index in indices[:rng.choice([2, 3])]:
                verts[index][1] = verts[indices[0]][1]
        if row < 0.08:                                             # and at one place
            for index in indices[:rng.choice([2, 3])]:
                verts[index][0] = verts[indices[0]][0]
        if kind != "ends" and rng.random() < 0.3:                  # 1/w near each other: exponents at most one apart
            w = verts[indices[0]][rm.V_W] | verts[indices[0]][rm.V_W + 1] << 16
            for index in indices[1:]:
                near = a_float(rng, min(max((w >> 23 & 255) + rng.randint(-1, 1), 0), 255))
                verts[index][rm.V_W:rm.V_W + 2] = [near & M16, near >> 16]
        this = (indices, rng.choice(MODES), [rng.getrandbits(16) for _ in range(rm.PLACES)])
        for index in set(indices):
            await bench.load(index, verts[index])
        clocks = await bench.assemble(rng, *this)
        seen.setdefault(this[1], []).append(clocks)
    return seen


@cocotb.test()
async def the_model_s_words(dut):
    """Many triangles of vertices of every kind, in every mode: the list as
    the model's."""
    bench = Bench(dut)
    await bench.reset()
    rng = random.Random(81)
    seen = await triangles(bench, rng, 24000)
    assert set(seen) == set(MODES)
    for flags in MODES:
        clocks = seen[flags]
        dut._log.info(f"shade/texture/perspective/two/alpha/colour in perspective {flags}: {len(clocks)} triangles, {min(clocks)} to {max(clocks)} clocks")
    # Without perspective always the same: 24 clocks with depth only, 6 more for
    # the colours, 12 more for u and v, 12 more for u2 and v2. In perspective 38
    # more than that, with two textures 62, and a clock for each bit that a 1/w is
    # moved: none and all 31 were among them. The second texture's bit counts
    # only with texture. Colour in perspective (which counts only with shading and
    # perspective): 6 clocks for each part at each vertex, less the 6 of the
    # copy, and without texture the 1/w and Q for it.
    for flags, clocks in seen.items():
        shade, texture, persp, two, alpha, color = flags
        color = color and shade and persp
        least = 24 + 6 * shade + (12 + 12 * two + (38 + 24 * two) * persp) * texture + (12 + 6 * alpha + 17 * (not texture)) * color
        scaled = persp and (texture or color)
        assert least <= min(clocks) <= least + (2 if scaled else 0) and max(clocks) == least + (31 if scaled else 0), (flags, least, min(clocks), max(clocks))


@cocotb.test()
async def one_after_the_other(dut):
    """A triangle started in the clock in which the one before is done; and
    one started in the clock after its last vertex's last word was written."""
    bench = Bench(dut)
    await bench.reset()
    rng = random.Random(82)
    for index in range(16):
        await bench.load(index, a_vertex(rng, "picture"))
    todo = [([rng.randrange(16) for _ in range(3)], rng.choice(MODES),
             [rng.getrandbits(16) for _ in range(rm.PLACES)]) for _ in range(400)]
    started = False
    for n, this in enumerate(todo):
        then = todo[n + 1] if n + 1 < len(todo) and rng.random() < 0.7 else None
        await bench.assemble(rng, *this, then=then, started=started)
        started = then is not None

    for n in range(300):
        indices = [rng.randrange(16) for _ in range(3)]
        words = a_vertex(rng, "picture")
        last = rng.choice([0, 1, 2, 4, 8, 9, 10, 11, 14])                  # the word that is written last: any that is used
        await bench.load(indices[n % 3], words, only=[at for at in range(16) if at != last] + [last])
        await bench.assemble(rng, indices, rng.choice(MODES), [rng.getrandbits(16) for _ in range(rm.PLACES)])


@cocotb.test()
async def reset_in_the_middle(dut):
    """A reset at every clock of a triangle in perspective: not busy after
    it, no word written after it, and the next triangle is right."""
    bench = Bench(dut)
    await bench.reset()
    rng = random.Random(83)
    for index in range(6):
        words = a_vertex(rng, "picture")
        w = a_float(rng, 127 - 15 * (index % 3 == 1))
        words[rm.V_W:rm.V_W + 2] = [w & M16, w >> 16]              # one of them 15 bits to move
        await bench.load(index, words)
    flags = (1, 1, 1, 1, 1, 1)
    first = [rng.getrandbits(16) for _ in range(rm.PLACES)]
    whole = await bench.assemble(rng, [0, 1, 2], flags, first)
    assert whole > 125      # a long one: 1/w is moved 15 bits
    for after in range(whole + 2):
        bench.start([0, 1, 2], flags, first)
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
        await bench.assemble(rng, [3, 4, 5], rng.choice(MODES), [rng.getrandbits(16) for _ in range(rm.PLACES)])


def test_rast_prim_assembly():
    sim = get_runner("verilator")
    build_dir = ROOT / "build" / "cocotb" / "rast_prim_assembly"
    sim.build(
        sources=[
            ROOT / "sim" / "cocotb" / "tb_prim_assembly.sv",
            ROOT / "rtl" / "rast" / "rast_prim_assembly.sv",
            ROOT / "rtl" / "common" / "ram_dual_clock.sv",
            ROOT / "rtl" / "common" / "promise.sv",
        ],
        hdl_toplevel="tb_prim_assembly",
        build_dir=build_dir,
        build_args=["--timing", "-Wall", "-Wno-fatal"],
        always=True,
    )
    sim.test(hdl_toplevel="tb_prim_assembly", test_module="test_rast_prim_assembly", build_dir=build_dir, test_dir=build_dir)
