"""cocotb test for rtl/rast/rast_triangle_lod.sv: the triangle LOD, compared
with `triangle_lod_word` in the reference model, bit for bit.

The list's words are written as the register block writes them, one a clock,
the last in the clock of `go`; words for the list's other places come between
them. The area is there as late as edge setup may have it."""

import math
import os
import random
import sys
from pathlib import Path

import cocotb
import pytest
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge
from cocotb_tools.runner import get_runner

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "sim" / "models"))

import raster_model as rm  # noqa: E402

ST_AT = int(os.environ.get("LOD_ST_AT", 43))      # where the list has S and T: 43, or 62 for the second texture
CLOCKS = 114              # from `go` to `wr`: always
AREA_BY = 80              # edge setup has the area after about ten clocks; it is not looked at before the LOGS
SETUP = 111 + 40          # what edge setup (of a triangle with a flat side) and attribute setup take, with a texture


def area_of(verts):
    ax, ay, bx, by, cx, cy = (rm.signed16(v) for v in verts)
    return abs((bx - ax) * (cy - ay) - (cx - ax) * (by - ay))


def pack(words, bits=16):
    return sum((word & (1 << bits) - 1) << bits * n for n, word in enumerate(words))


def at_the_limit(rng):
    """One whose only m that are not 0 are as large as rounding can make them,
    one more or one less: S_a * Q_b - S_b * Q_a is that, and c is a again
    (in S and Q), so the pair (b, c) has the same with the other sign."""
    while True:
        qa, qb = (rng.getrandbits(rng.randint(20, 31)) | 1 << 19 for _ in range(2))
        if math.gcd(qa, qb) == 1:
            break
    m = rng.choice([-1, 1]) * (((qa + qb + 1) >> 1) + rng.choice([-1, 0, 0, 1, 1]))
    sa = m * pow(qb, -1, qa) % qa
    sb = (sa * qb - m) // qa
    s, none = [sa, sb & 0xFFFFFFFF, sa], [0, 0, 0]
    verts = [0, 0, rng.randrange(1, 999), 16 * rng.randrange(1, 99), 0xFFFF & -rng.randrange(1, 999), 16 * rng.randrange(100, 999)]
    return verts, [s, none, [qa, qb, qa]] if rng.random() < 0.5 else [none, s, [qa, qb, qa]], True


def a_triangle(rng):
    """(verts, stq, persp): six words, and S, T and Q at the three vertices, 32 bits each."""
    if rng.random() < 0.1:
        return at_the_limit(rng)
    kind = rng.choice(["surface", "surface", "magnified", "one texel", "wild", "ends", "small"])
    persp = rng.random() < 0.7
    while True:
        if kind in ("wild", "ends"):
            verts = [rng.choice([0x8000, 0x7FFF, 0, 1, 0xFFFF]) if kind == "ends" else rng.getrandbits(16) for _ in range(6)]
        else:
            size = 16 * 2 ** (rng.uniform(-3, 2) if kind == "small" else rng.uniform(1, 9))
            verts = [round(rng.uniform(-size, size)) & 0xFFFF for _ in range(6)]
        if area_of(verts):
            break
        kind = rng.choice([kind, "wild"])
    if kind == "wild":
        return verts, [[rng.getrandbits(rng.randint(1, 32)) for _ in range(3)] for _ in range(3)], persp
    if kind == "ends":
        return verts, [[rng.choice([0, 1, 0x7FFFFFFF, 0x80000000, 0xFFFFFFFF, 0x80000001, 1 << 28]) for _ in range(3)] for _ in range(3)], persp
    ws = [2 ** rng.uniform(0, rng.choice([0.01, 2, 6])) for _ in range(3)]
    q = [round(2**31 / 1.01 * min(ws) / w) for w in ws] if persp else [rm.Q_ONE] * 3
    at = [rng.uniform(-2000, 2000) for _ in range(2)]
    spread = 0 if kind == "one texel" else 2 ** rng.uniform(-9, 0 if kind == "magnified" else 9)
    uvs = [[a + rng.uniform(-spread, spread) for _ in range(3)] for a in at]
    return verts, [[round(u * 65536 * k / 2**28) & 0xFFFFFFFF for u, k in zip(us, q)] for us in uvs] + [q], persp


class Bench:
    def __init__(self, dut):
        self.dut = dut
        self.half = 0

    async def start(self):
        dut = self.dut
        for name in ("go", "stop", "persp", "nearest", "bias", "verts", "area", "vert_we", "vert_half", "vert_at", "vert_word", "half"):
            getattr(dut, name).value = 0
        dut.rst.value = 1
        cocotb.start_soon(Clock(dut.clk, 12, unit="ns").start())
        for _ in range(3):
            await FallingEdge(dut.clk)
        dut.rst.value = 0

    async def give(self, tri, nearest, bias, rng):
        """The vertices' words, in any order, into the half that the triangle before did not have, and `go` with the last;
        the triangle's other numbers are there from the clock after it, the area later."""
        verts, stq, persp = tri
        dut = self.dut
        self.half ^= 1
        self.rng = rng
        dut.vert_half.value = self.half
        words = [((ST_AT + 6 * n if n < 2 else 55) + 2 * k + half, stq[n][k] >> 16 * half & 0xFFFF) for n in range(3) for k in range(3) for half in (0, 1)]
        if not persp:               # (then those places are not looked at: anything)
            words[12:] = [(place, rng.getrandbits(16)) for place, _ in words[12:]]
        words += [(place, rng.getrandbits(16)) for place in (0, 11, 19, 27, 42, 61)]
        words += [(place, rng.getrandbits(16)) for place in range(43, 74) if not (ST_AT <= place < ST_AT + 12 or 55 <= place < 61)]
        rng.shuffle(words)
        words.sort(key=lambda word: word[0] in (ST_AT, 57))      # these two are read first: not the last
        words.reverse()
        for n, (place, word) in enumerate(words):
            dut.vert_we.value, dut.vert_at.value, dut.vert_word.value = 1, place, word
            if n == len(words) - 1:
                dut.go.value, dut.half.value = 1, self.half
            await FallingEdge(dut.clk)
        dut.go.value, dut.vert_we.value, dut.vert_word.value = 0, 0, rng.getrandbits(16)
        dut.verts.value, dut.area.value = pack(verts), rng.getrandbits(32)
        dut.persp.value, dut.nearest.value, dut.bias.value = persp, nearest, bias & 0xFFF
        self.area = area_of(verts)

    async def word(self):
        """The clocks until `wr`, and the word. Meanwhile words of the next triangle come, for the other half."""
        for n in range(1, 400):
            dut, rng = self.dut, self.rng
            dut.vert_we.value, dut.vert_half.value = rng.random() < 0.7, self.half ^ 1
            dut.vert_at.value, dut.vert_word.value = rng.randrange(80), rng.getrandbits(16)
            if n == AREA_BY:
                self.dut.area.value = self.area
            if self.dut.wr.value == 1:
                word = int(self.dut.word.value)
                assert self.dut.busy.value == 0
                dut.vert_we.value = 0
                await FallingEdge(self.dut.clk)
                assert self.dut.wr.value == 0
                return n, word
            assert self.dut.busy.value == 1
            await FallingEdge(self.dut.clk)
        raise AssertionError("no word")


def right(tri, nearest, bias):
    verts, stq, persp = tri
    return rm.triangle_lod_word(verts, stq if persp else [*stq[:2], [rm.Q_ONE] * 3], nearest, bias & 0xFFF)


@cocotb.test()
async def words(dut):
    """Triangles of every kind, one after the other."""
    rng = random.Random(1)
    bench = Bench(dut)
    await bench.start()
    seen, lowest = set(), 0
    for n in range(4000):
        tri, nearest, bias = a_triangle(rng), rng.random() < 0.5, rng.choice([0, 0, rng.randrange(-2048, 2048)])
        await bench.give(tri, nearest, bias, rng)
        clocks, word = await bench.word()
        assert word == right(tri, nearest, bias), (n, tri, nearest, bias, hex(word))
        assert clocks == CLOCKS < SETUP, clocks
        seen.add(rm.signed16(word) >> 4)
        lowest += word == 0x8000
    dut._log.info(f"{len(seen)} different levels; {lowest} times the lowest word")
    assert len(seen) > 100 and 300 < lowest < 2000


@cocotb.test()
async def ended_early(dut):
    """Stopped, begun anew, or reset, at any clock: no word comes of it, and
    the next triangle's is right."""
    rng = random.Random(2)
    bench = Bench(dut)
    await bench.start()
    for n in range(3 * CLOCKS):
        await bench.give(a_triangle(rng), True, 0, rng)
        for _ in range(n // 3):
            assert dut.wr.value == 0
            await FallingEdge(dut.clk)
        how = ("stop", "rst", "go")[n % 3]
        if how != "go":
            getattr(dut, how).value = 1
            await FallingEdge(dut.clk)
            getattr(dut, how).value = 0
            for _ in range(rng.choice([0, 1, 5])):
                assert dut.wr.value == 0 and dut.busy.value == 0
                await FallingEdge(dut.clk)
        tri = a_triangle(rng)
        await bench.give(tri, False, 7, rng)
        clocks, word = await bench.word()
        assert (clocks, word) == (CLOCKS, right(tri, False, 7)), (n, how)


@pytest.mark.parametrize("st_at", [43, 62])
def test_rast_triangle_lod(st_at):
    sim = get_runner("verilator")
    build_dir = ROOT / "build" / "cocotb" / f"rast_triangle_lod_{st_at}"
    sim.build(
        sources=[ROOT / "rtl" / "rast" / "rast_triangle_lod.sv"],
        hdl_toplevel="rast_triangle_lod",
        parameters={"ST_AT": st_at},
        build_dir=build_dir,
        build_args=["--timing", "-Wall", "-Wno-fatal"],
        always=True,
    )
    sim.test(hdl_toplevel="rast_triangle_lod", test_module="test_rast_triangle_lod", build_dir=build_dir, test_dir=build_dir,
             extra_env={"LOD_ST_AT": str(st_at)})
