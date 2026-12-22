"""cocotb test for rtl/rast/rast_edge_setup.sv: a triangle's edge parameters
worked out from its three vertex positions.

Top level is sim/cocotb/tb_edge_setup.sv, which keeps the words the module
writes in a list, as the register block will. What must come out is the
reference model's `edge_setup_words` (sim/models/raster_model.py), word for
word: that function is checked against the library's own edges, row by row,
in test_raster_model.py. So this test is "the hardware is the model", for

  - triangles around a surface, over the whole range of the numbers, with a
    flat top or bottom, thinner than a pixel, on one line, between two rows,
    and any six 16-bit words at all (vertices out of order among them);
  - rejected triangles: then no word may be written;
  - the vertex positions and the height changing while the module works: it
    must have kept its own;
  - one triangle started in the clock the one before is done;
  - a reset in the middle.

And how long it takes, which the design (docs/edge-setup.md) had as an
estimate.
"""

import random
import sys
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge
from cocotb_tools.runner import get_runner

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "sim" / "models"))

import raster_model as rm  # noqa: E402

M16 = 0xFFFF
LOW, HIGH = -32768, 32767          # what 16 bits hold, in sixteenths of a pixel
ALL_19 = (1 << 19) - 1
MOST_CLOCKS = 160                  # edge setup may not take longer (seen: see the test's own report)
CULLED_CLOCKS = 12          # from `go` to `done` for a triangle that is culled: the rows, two products, the sum


async def reset(dut):
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    dut.go.value = 0
    dut.verts.value = 0
    dut.height.value = 0
    dut.cull.value = 0
    dut.cull_left.value = 0
    dut.rst.value = 1
    for _ in range(3):
        await FallingEdge(dut.clk)
    dut.rst.value = 0
    await FallingEdge(dut.clk)
    assert not int(dut.busy.value) and not int(dut.done.value)


def packed(words):
    return sum(word << (16 * place) for place, word in enumerate(words))


def cases(rng, count):
    """Six words of vertex positions and a height. Mostly from top to bottom,
    as the list asks for; one in ten in any order."""
    for _ in range(count):
        kind = rng.choice(["near", "near", "far", "ends", "flat", "thin", "line", "between rows", "any"])
        if kind == "near":
            tri = [(rng.randint(-200, 1200), rng.randint(-200, 900)) for _ in range(3)]
        elif kind == "far":
            tri = [(rng.randint(LOW, HIGH), rng.randint(LOW, HIGH)) for _ in range(3)]
        elif kind == "ends":
            tri = [(rng.choice([LOW, HIGH, 0, 8, -8]), rng.choice([LOW, HIGH, 0, 8, 7, 9, -8, 16 * 1024 + 8])) for _ in range(3)]
        elif kind == "flat":
            y = rng.randint(-100, 900)
            tri = [(rng.randint(-200, 1200), y), (rng.randint(-200, 1200), y), (rng.randint(-200, 1200), rng.randint(-100, 900))]
        elif kind == "thin":
            p, q = [(rng.randint(-30000, 30000), rng.randint(-2000, 3000)) for _ in range(2)]
            t = rng.random()
            tri = [p, q, (round(p[0] + t * (q[0] - p[0])) + rng.randint(-2, 2), round(p[1] + t * (q[1] - p[1])) + rng.randint(-2, 2))]
        elif kind == "line":
            p, d, k = (rng.randint(-300, 300), rng.randint(-300, 300)), (rng.randint(-9, 9), rng.randint(-9, 9)), rng.randint(2, 30)
            tri = [p, (p[0] + d[0], p[1] + d[1]), (p[0] + k * d[0], p[1] + k * d[1])]
        elif kind == "between rows":
            y = 16 * rng.randint(0, 40) + rng.randint(9, 23)       # all three between two rows' centres
            tri = [(rng.randint(-200, 1200), y + rng.randint(-1, 0)) for _ in range(3)]
        else:
            tri = [(rng.randint(LOW, HIGH), rng.randint(LOW, HIGH)) for _ in range(3)]
        rng.shuffle(tri)
        if kind == "any" or rng.random() < 0.9:
            if kind != "any":
                tri.sort(key=lambda vert: vert[1])
        words = [part & M16 for vert in tri for part in vert]
        yield words, rng.choice([0, 1, 30, 48, 240, 480, 1024])


async def set_up(dut, rng, words, height, then=None, cull_left=None):
    """One triangle, from `go` to `done`, against the model. `then`: the next
    one's words and height, to start in the clock of `done`. `cull_left`:
    with back-face culling, and this the direction that is not wanted.
    Returns what the model has for this one (None: rejected or culled) and
    the clocks it took."""
    want = rm.edge_setup_words(words, height)
    culled = want is not None and cull_left is not None and (want[0] & 1) == cull_left
    if culled:
        want = None
    if not int(dut.go.value):                          # (else: started with the `done` before)
        dut.go.value = 1
        dut.verts.value = packed(words)
        dut.height.value = height
        dut.cull.value = cull_left is not None
        dut.cull_left.value = cull_left or 0
        await FallingEdge(dut.clk)
    else:
        assert cull_left is None, "a triangle started with the `done` before is started without culling"
    dut.go.value = 0
    clocks = 0
    while not int(dut.done.value):
        assert int(dut.busy.value), f"{words}: neither busy nor done"
        dut.verts.value = rng.getrandbits(96)        # the module has taken them: these must not matter
        dut.height.value = rng.getrandbits(11)
        dut.cull.value = rng.getrandbits(1)
        dut.cull_left.value = rng.getrandbits(1)
        await FallingEdge(dut.clk)
        clocks += 1
        assert clocks <= MOST_CLOCKS, f"{words}: no `done` after {clocks} clocks"
    assert not int(dut.busy.value), f"{words}: busy with `done`"
    assert clocks == int(dut.clocks.value), f"{words}: {clocks} clocks here, {int(dut.clocks.value)} counted in the bench"
    assert not int(dut.bad_write.value), f"{words}: a place written twice, or past 18, or with `done`"
    assert not culled or clocks <= CULLED_CLOCKS, f"{words}: culled, but only after {clocks} clocks"
    written, got = int(dut.written.value), int(dut.list.value)
    if want is None:
        assert int(dut.reject.value), f"{words}, height {height}: rejected, but `reject` is low"
        assert written == 0, f"{words}, height {height}: rejected, but words written: {written:019b}"
    else:
        assert not int(dut.reject.value), f"{words}, height {height}: `reject`, but the model has {want}"
        assert written == ALL_19, f"{words}, height {height}: words written: {written:019b}"
        have = [(got >> (16 * place)) & M16 for place in range(19)]
        assert have == want, f"{words}, height {height}:\n  module {have}\n  model  {want}"
    if then is not None:
        dut.go.value = 1
        dut.verts.value = packed(then[0])
        dut.height.value = then[1]
        dut.cull.value = 0
        dut.cull_left.value = 0
        await FallingEdge(dut.clk)
    return want, clocks


@cocotb.test()
async def the_model_s_words(dut):
    """Many triangles of every kind: the words, or nothing, as the model."""
    await reset(dut)
    rng = random.Random(41)
    drawn = nothing = 0
    least, most = {}, {}
    todo = list(cases(rng, 6000))
    for n, (words, height) in enumerate(todo):
        together = rng.random() < 0.3 and n + 1 < len(todo)
        want, clocks = await set_up(dut, rng, words, height, then=todo[n + 1] if together else None)
        if want is None:
            nothing += 1
            kind = "nothing"
        else:
            drawn += 1
            kind = f"{sum(1 for rows in want[2:4] if rows)} short edges"
        least[kind], most[kind] = min(least.get(kind, clocks), clocks), max(most.get(kind, clocks), clocks)
        if not together:
            none = int(dut.reject.value)
            for _ in range(rng.choice([0, 0, 1, 3])):
                await FallingEdge(dut.clk)
                assert not int(dut.busy.value) and not int(dut.done.value)
                assert int(dut.reject.value) == none, "`reject` did not stay"
                assert int(dut.written.value) in (0, ALL_19) and not int(dut.bad_write.value), "a word written after `done`"
    assert drawn > 2500 and nothing > 1000, (drawn, nothing)
    assert set(most) == {"nothing", "1 short edges", "2 short edges"}, most      # (rows at all: one short edge has some)
    dut._log.info(f"{drawn} triangles with words, {nothing} rejected; clocks from `go` to `done`: "
                  + ", ".join(f"{kind} {least[kind]} to {most[kind]}" for kind in sorted(most)))


@cocotb.test()
async def the_examples_of_the_design(dut):
    """Triangles picked by hand, each with what it is there for."""
    await reset(dut)
    rng = random.Random(42)
    examples = [
        ("one pixel's worth", [(0, 0), (32, 0), (0, 32)], 48),
        ("the other way round", [(32, 0), (0, 0), (32, 32)], 48),
        ("a flat bottom", [(100, 10), (10, 200), (300, 200)], 48),
        ("the whole range", [(LOW, LOW), (HIGH, 0), (LOW, HIGH)], 1024),
        ("the whole range, mirrored", [(HIGH, LOW), (LOW, 0), (HIGH, HIGH)], 1024),
        ("the steepest step there is", [(LOW, 8), (HIGH, 9), (LOW, 40)], 48),
        ("the steepest the other way", [(HIGH, 8), (LOW, 9), (HIGH, 40)], 48),
        ("above the surface, reaching in", [(50, LOW), (900, -300), (400, 300)], 48),
        ("below the surface: nothing", [(50, 16 * 48 + 8), (900, 900), (400, 1000)], 48),
        ("on one line: nothing", [(0, 0), (160, 160), (320, 320)], 48),
        ("out of order: nothing", [(0, 100), (160, 0), (320, 320)], 48),
        ("between two rows: nothing", [(0, 9), (160, 12), (320, 23)], 48),
        ("a surface of no rows: nothing", [(0, 0), (160, 160), (0, 320)], 0),
        ("the last row of the largest surface", [(0, 16 * 1023), (HIGH, 16 * 1023 + 8), (0, HIGH)], 1024),
    ]
    for name, tri, height in examples:
        words = [part & M16 for vert in tri for part in vert]
        want, _clocks = await set_up(dut, rng, words, height)
        assert (want is None) == name.endswith("nothing"), name
        await FallingEdge(dut.clk)


@cocotb.test()
async def culled_by_winding(dut):
    """With `cull`, a triangle whose direction is `cull_left` ends as a
    rejected one does, without a word written, as soon as the direction is
    known; one with the other direction gets all its words, and so does any
    triangle without `cull`."""
    await reset(dut)
    rng = random.Random(44)
    counts = {"culled": 0, "kept": 0, "nothing": 0}
    for words, height in cases(rng, 3000):
        cull_left = rng.choice([None, 0, 1, 0, 1])
        model = rm.edge_setup_words(words, height)
        want, clocks = await set_up(dut, rng, words, height, cull_left=cull_left)
        if model is None:
            counts["nothing"] += 1
        elif want is None:
            counts["culled"] += 1
        elif cull_left is not None:
            counts["kept"] += 1
        await FallingEdge(dut.clk)
    assert counts["culled"] > 500 and counts["kept"] > 500, counts
    dut._log.info(f"with culling: {counts}")


@cocotb.test()
async def reset_in_the_middle(dut):
    """A reset at any clock of edge setup: idle after it, no `done`, and the
    next triangle is right."""
    await reset(dut)
    rng = random.Random(43)
    words = [part & M16 for vert in [(100, 10), (10, 200), (300, 400)] for part in vert]
    for at in range(0, 150, 7):
        dut.go.value = 1
        dut.verts.value = packed(words)
        dut.height.value = 48
        await FallingEdge(dut.clk)
        dut.go.value = 0
        for _ in range(at):
            await FallingEdge(dut.clk)
        dut.rst.value = 1
        await FallingEdge(dut.clk)
        dut.rst.value = 0
        for _ in range(3):
            assert not int(dut.busy.value) and not int(dut.done.value), f"reset after {at} clocks"
            await FallingEdge(dut.clk)
        other, height = next(cases(rng, 1))
        await set_up(dut, rng, other, height)
        await FallingEdge(dut.clk)


def test_rast_edge_setup():
    sim = get_runner("verilator")
    build_dir = ROOT / "build" / "cocotb" / "rast_edge_setup"
    sim.build(
        sources=[
            ROOT / "sim" / "cocotb" / "tb_edge_setup.sv",
            ROOT / "rtl" / "rast" / "rast_edge_setup.sv",
            ROOT / "rtl" / "common" / "div_serial.sv",
            ROOT / "rtl" / "common" / "promise.sv",
        ],
        hdl_toplevel="tb_edge_setup",
        build_dir=build_dir,
        build_args=["--timing", "-Wall", "-Wno-fatal"],
        always=True,
    )
    sim.test(hdl_toplevel="tb_edge_setup", test_module="test_rast_edge_setup", build_dir=build_dir, test_dir=build_dir)
