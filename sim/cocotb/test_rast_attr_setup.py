"""cocotb test for rtl/rast/rast_attr_setup.sv: a triangle's interpolants
worked out from what its attributes are at its three vertices.

Top level is sim/cocotb/tb_attr_setup.sv: edge setup (rast_edge_setup) and
attribute setup one after the other on one list of 80 words, as the register
block will have them. What must be in the list at the end is what the
reference model makes of the same list (sim/models/raster_model.py:
`edge_setup_words`, then `attr_setup_words` for every attribute the
mode has), word for word; and a place that belongs to no attribute of the
mode must be as it was sent. `attr_setup_words` is checked against
exact arithmetic in test_raster_model.py. So this test is "the hardware is
the model", for

  - the triangles of test_rast_edge_setup.py (around a surface, over the whole
    range, flat, thin, any six words), each with depth only, with colour,
    with alpha, with texture, with perspective, with two textures, with colour in perspective, in every combination;
  - attributes as a picture has them, attributes at the ends of what 32 bits
    hold, and any words at all: among them many whose quotients do not fit
    32 bits, of which the low 32 must be right;
  - rejected triangles: then no word may be written;
  - the list, the height and the mode changing while the modules work;
  - one triangle started in the clock the one before is done;
  - the reciprocal of the area not there yet when attribute setup is
    started (the bench begins it a second time, late): the same words, later;
  - a reset in the middle.

And how long it takes, which the design (docs/attribute-reciprocal.md) had
as an estimate.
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
from test_rast_edge_setup import cases  # noqa: E402

M16, M32 = 0xFFFF, 0xFFFFFFFF
LOW, HIGH = -32768, 32767
MOST_CLOCKS = 160 + 140            # edge and attribute setup may not take longer (seen: see the test's own report)
AGAIN_AFTER = 6                    # the bench's: clocks from the second `area_known` to attribute setup's start
ENDS_32 = [0, 1, M32, 0x7FFFFFFF, 0x80000000, 0x80000001, 0x7FFFFFFE, 0x00010000, 0xFFFF0000]


async def reset(dut):
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    dut.go.value = 0
    dut.first.value = 0
    dut.height.value = 0
    dut.shade.value = dut.texture.value = dut.persp.value = dut.two.value = dut.with_alpha.value = dut.persp_color.value = 0
    dut.again.value = 0
    dut.rst.value = 1
    for _ in range(3):
        await FallingEdge(dut.clk)
    dut.rst.value = 0
    await FallingEdge(dut.clk)
    assert not int(dut.busy.value) and not int(dut.done.value)


def packed(words):
    return sum(word << (16 * place) for place, word in enumerate(words))


def drive(dut, flags):
    (dut.shade.value, dut.texture.value, dut.persp.value, dut.two.value, dut.with_alpha.value, dut.persp_color.value) = flags


def mode_of(shade, texture, persp, two, alpha, color):
    return (rm.MODE_SETUP | (rm.MODE_SHADE if shade else 0)
            | (rm.MODE_TEXTURE if texture else 0) | (rm.MODE_PERSP if persp else 0)
            | (rm.MODE_TWO_TEXTURES if two else 0) | (rm.MODE_VERTEX_ALPHA if alpha else 0) | (rm.MODE_PERSP_COLOR if color else 0))


def a_list(rng, verts, kind):
    """80 words as the PC might send them: the vertex positions, and in
    every other place something, of `kind`. (Places that the mode does not
    use hold something too: it must still be there afterwards.)"""
    words = [rng.getrandbits(16) for _ in range(rm.PLACES)]
    words[:6] = verts
    if kind == "picture":
        # Depth anywhere; S, T, Q as for a texture of 256 texels seen from
        # two to twenty times as far at one vertex as at another.
        for place in (rm.P_U, rm.P_V, rm.P_Q, rm.P_U2, rm.P_V2):
            for vert in range(3):
                q = rng.randint(1 << 26, 1 << 31)
                number = q if place == rm.P_Q else (rng.randint(-64, 320) * q) >> 8
                number = min(number, M32) if place == rm.P_Q else max(-(1 << 31), min(number, (1 << 31) - 1))
                words[place + 2 * vert], words[place + 2 * vert + 1] = number & M16, (number >> 16) & M16
    elif kind == "ends":
        for place in range(rm.P_Z, rm.PLACES):
            words[place] = rng.choice([0, M16, 0x8000, 0x7FFF, 1, 0xFF00, 0x00FF])
        for place in (rm.P_U, rm.P_V, rm.P_Q, rm.P_U2, rm.P_V2):
            if rng.random() < 0.7:
                for vert in range(3):
                    number = rng.choice(ENDS_32)
                    words[place + 2 * vert], words[place + 2 * vert + 1] = number & M16, number >> 16
    elif kind == "level":
        # The same at all three vertices: every gradient is 0.
        for place, count, stride in ((rm.P_Z, 3, 1), (rm.P_R, 3, 2), (rm.P_R + 1, 3, 2)):
            for vert in range(1, count):
                words[place + stride * vert] = words[place]
        for place in (rm.P_U, rm.P_V, rm.P_Q, rm.P_U2, rm.P_V2):
            for vert in range(1, 3):
                words[place + 2 * vert:place + 2 * vert + 2] = words[place:place + 2]
    return words


def wanted(words, height, mode):
    """What the model makes of the list: (the list, the places written), or
    (None, none) for a rejected triangle."""
    head = rm.edge_setup_words(words[:6], height)
    if head is None:
        return None, 0, 0
    params, written, far = list(words), (1 << rm.P_Z) - 1, 0
    params[:rm.P_Z] = head
    for place, values, half in rm.vertex_attrs(words, mode, rm.persp_color_on(mode)):
        params[place:place + 6] = rm.attr_setup_words(words[:6], head, values, half)
        written |= 0b111111 << place
        far += quotient_outside_32_bits(words[:6], values)
    return params, written, far


def quotient_outside_32_bits(verts, values):
    """Whether an attribute's gradient per pixel, before it is cut to 32
    bits, is a number that 32 bits do not hold (the model's sums, for the
    count only)."""
    (ax, ay), (bx, by), (cx, cy) = ((rm.signed16(verts[i]), rm.signed16(verts[i + 1])) for i in (0, 2, 4))
    va, vb, vc = values
    area = (bx - ax) * (cy - ay) - (cx - ax) * (by - ay)
    across = (vb - va) * (cy - ay) - (vc - va) * (by - ay)
    per_px = (32 * abs(across) + abs(area)) // (2 * abs(area))
    return per_px >= 1 << 31


async def set_up(dut, rng, words, height, flags, then=None, again=False):
    """One triangle, from `go` to `done`, against the model. `then`: the next
    one's (words, height, flags, again), to start in the clock of `done`.
    `again`: the reciprocal is begun a second time, late. Returns whether
    the triangle was not rejected, how many of its attributes had a quotient
    outside 32 bits, and the clocks of attribute setup."""
    want, places, far = wanted(words, height, mode_of(*flags))
    if not int(dut.go.value):                          # (else: started with the `done` before)
        dut.go.value = 1
        dut.first.value = packed(words)
        dut.height.value = height
        drive(dut, flags)
        dut.again.value = int(again)
        await FallingEdge(dut.clk)
    dut.go.value = 0
    dut.first.value = rng.getrandbits(16 * rm.PLACES)  # the bench has taken them: these must not matter
    dut.height.value = rng.getrandbits(11)
    drive(dut, [rng.getrandbits(1) for _ in range(6)])
    dut.again.value = rng.getrandbits(1)
    assert int(dut.busy.value) and not int(dut.done.value), f"{words}: not busy after `go`"
    await with_timeout(RisingEdge(dut.done), 10 * MOST_CLOCKS, "ns")
    await FallingEdge(dut.clk)
    assert int(dut.done.value) and not int(dut.busy.value), f"{words}: busy with `done`"
    assert not int(dut.bad_write.value), f"{words}: a place written twice, or with a `done`"
    written, got = int(dut.written.value), int(dut.list.value)
    name = f"{words}, height {height}, shade/texture/perspective/two/alpha/colour in perspective {flags}"
    if want is None:
        assert int(dut.reject.value), f"{name}: rejected, but `reject` is low"
        assert written == 0, f"{name}: rejected, but words written: {written:080b}"
    else:
        assert not int(dut.reject.value), f"{name}: `reject`, but the model has words"
        assert written == places, f"{name}: places written:\n  module {written:080b}\n  model  {places:080b}"
        have = [(got >> (16 * place)) & M16 for place in range(rm.PLACES)]
        wrong = [place for place in range(rm.PLACES) if have[place] != want[place]]
        assert not wrong, f"{name}: places {wrong}\n  module {[have[p] for p in wrong]}\n  model  {[want[p] for p in wrong]}"
    clocks = int(dut.attr_clocks.value)
    if then is not None:
        dut.go.value = 1
        dut.first.value = packed(then[0])
        dut.height.value = then[1]
        drive(dut, then[2])
        dut.again.value = int(then[3])
        await FallingEdge(dut.clk)
    return want is not None, far, clocks


def triangles(rng, count):
    """Lists, heights and modes: the triangles of edge setup's test, mostly
    in order from the top (the others are rejected), with attributes of
    every kind."""
    for verts, height in cases(rng, count):
        kind = rng.choice(["picture", "picture", "ends", "level", "any"])
        flags = [rng.getrandbits(1) for _ in range(6)]
        flags[5] &= flags[0] & flags[2]                  # (colour in perspective: only with shading and perspective)
        flags = tuple(flags)
        yield a_list(rng, verts, kind), height, flags, rng.random() < 0.1


@cocotb.test()
async def the_model_s_words(dut):
    """Many triangles of every kind, with attributes of every kind: the list
    as the model's, or nothing."""
    await reset(dut)
    rng = random.Random(51)
    drawn = nothing = values = far = waited = 0
    seen, wait_least, wait_most = set(), 1000, 0
    todo = list(triangles(rng, 20000))
    for n, (words, height, flags, again) in enumerate(todo):
        together = rng.random() < 0.3 and n + 1 < len(todo)
        some, outside, clocks = await set_up(dut, rng, words, height, flags, then=todo[n + 1] if together else None, again=again)
        if some:
            drawn += 1
            count = 1 + ((4 if flags[4] else 3) if flags[0] else 0) + (((3 if flags[2] else 2) + (2 if flags[3] else 0)) if flags[1] else flags[5])
            values += count
            far += outside
            seen.add(count)
            # The clocks: 28 for the first value and 6 for each one more.
            # With the reciprocal begun again AGAIN_AFTER clocks before the
            # start, the wait for it on top: it takes 38 to 69 clocks.
            if again:
                waited += 1
                wait = clocks - (22 + 6 * count)
                assert 38 - AGAIN_AFTER <= wait <= 69 - AGAIN_AFTER, f"{count} values, the reciprocal late: {clocks} clocks"
                wait_least, wait_most = min(wait_least, wait), max(wait_most, wait)
            else:
                assert clocks == 22 + 6 * count, f"{count} values: {clocks} clocks"
        else:
            nothing += 1
            assert clocks == 0, "attribute setup ran for a rejected triangle"
        if not together:
            for _ in range(rng.choice([0, 0, 1, 3])):
                await FallingEdge(dut.clk)
                assert not int(dut.busy.value) and not int(dut.done.value)
                assert not int(dut.bad_write.value), "a word written after `done`"
    assert drawn > 8000 and nothing > 3000, (drawn, nothing)
    # Depth; + S, T; + colour or S, T, Q; + colour, alpha or S, T, S2, T2; ...; all ten. (Without texture and with colour in
    # perspective: depth, colour, Q, and alpha or not.)
    assert seen == {1, 3, 4, 5, 6, 7, 8, 9, 10}, seen
    assert waited > 500 and wait_least < 40 and wait_most > 55, (waited, wait_least, wait_most)
    assert far > values // 40, f"only {far} of {values} values with a quotient outside 32 bits"
    dut._log.info(f"{drawn} triangles with {values} values ({far} of them with a change per pixel outside 32 bits), "
                  f"{nothing} rejected; clocks of attribute setup: 28 with one value, 6 more for each value more, 64 with seven, 82 with ten; "
                  f"{waited} triangles waited for the reciprocal, {wait_least} to {wait_most} clocks")


def by_hand(tri, depth, colour=None, s=None, t=None, q=None, s2=None, t2=None, junk=0x5A5A):
    """A list from numbers: `tri` three vertex positions; `depth` three words;
    `colour` three (red, green, blue) or (red, green, blue, alpha); `s`, `t`, `q`, `s2`, `t2` three numbers each."""
    words = [junk] * rm.PLACES
    words[:6] = [part & M16 for vert in tri for part in vert]
    words[rm.P_Z:rm.P_Z + 3] = depth
    for vert, (red, green, blue, *alpha) in enumerate(colour or []):
        words[rm.P_R + 2 * vert], words[rm.P_R + 2 * vert + 1] = red << 8 | green, (alpha or [0xA5])[0] << 8 | blue
    for place, numbers in ((rm.P_U, s), (rm.P_V, t), (rm.P_Q, q), (rm.P_U2, s2), (rm.P_V2, t2)):
        for vert, number in enumerate(numbers or []):
            words[place + 2 * vert], words[place + 2 * vert + 1] = number & M16, (number >> 16) & M16
    return words, (colour is not None, s is not None, q is not None, s2 is not None,
                   colour is not None and len(colour[0]) == 4, 0)


@cocotb.test()
async def the_examples_of_the_design(dut):
    """Triangles picked by hand, each with what it is there for."""
    await reset(dut)
    rng = random.Random(52)
    big, three = [(0, 0), (16 * 300, 16 * 20), (16 * 40, 16 * 200)], [(1, 2, 3), (250, 128, 0), (0, 255, 77)]
    q_one = 1 << 31
    examples = [
        ("depth only, level", 48, by_hand(big, [700, 700, 700])),
        ("depth only, a slope", 240, by_hand(big, [0, 65535, 30000])),
        ("the other way round", 240, by_hand([(16 * 300, 0), (0, 16 * 20), (16 * 200, 16 * 200)], [0, 65535, 30000])),
        ("colour", 240, by_hand(big, [100, 200, 300], three)),
        ("colour and alpha", 240, by_hand(big, [100, 200, 300], [(1, 2, 3, 255), (250, 128, 0, 0), (0, 255, 77, 128)])),
        ("all ten", 240, by_hand(big, [9, 8, 7], [(1, 2, 3, 0), (250, 128, 0, 255), (0, 255, 77, 254)], [0, q_one - 1, 0],
                                 [-q_one, 0, q_one - 1], [q_one, 1 << 28, M32], [q_one - 1, 5, -q_one], [-5, q_one - 1, 0])),
        ("texture without perspective", 240, by_hand(big, [9, 8, 7], None, [0, 255 << 16, 0], [0, 0, 255 << 16])),
        ("everything", 240, by_hand(big, [9, 8, 7], three, [0, q_one - 1, 0], [-q_one, 0, q_one - 1], [q_one, 1 << 28, M32])),
        ("two textures without perspective", 240, by_hand(big, [9, 8, 7], None, [0, 255 << 16, 0], [0, 0, 255 << 16],
                                                          s2=[0, 15 << 16, 1 << 16], t2=[31 << 16, 0, 5])),
        ("all nine", 240, by_hand(big, [9, 8, 7], three, [0, q_one - 1, 0], [-q_one, 0, q_one - 1], [q_one, 1 << 28, M32],
                                  [q_one - 1, 5, -q_one], [-5, q_one - 1, 0])),
        ("texture below 0", 240, by_hand(big, [9, 8, 7], None, [-(5 << 16), -1, -q_one], [-1, -2, -3])),
        ("above the surface by the whole range", 48, by_hand([(50, LOW), (900, -300), (400, 300)], [0, 65535, 1], three,
                                                              [q_one - 1, -q_one, 5], [0, 1, 2], [M32, 0, 1])),
        ("the whole range, the steepest values", 1024, by_hand([(LOW, LOW), (HIGH, 0), (LOW, HIGH)], [0, 65535, 0], three,
                                                               [-q_one, q_one - 1, -q_one], [q_one - 1, -q_one, q_one - 1],
                                                               [0, M32, 0])),
        ("the whole range, mirrored", 1024, by_hand([(HIGH, LOW), (LOW, 0), (HIGH, HIGH)], [65535, 0, 65535], three,
                                                    [q_one - 1, -q_one, q_one - 1], [-q_one, q_one - 1, -q_one],
                                                    [M32, 0, M32])),
        ("the smallest area there is, the largest quotients", 48, by_hand([(0, 8), (1, 8), (0, 9)], [0, 65535, 65535], three,
                                                                         [-q_one, q_one - 1, q_one - 1], [q_one - 1, -q_one, 5],
                                                                         [0, M32, M32])),
        ("a step of 17 bits: one row, a sixteenth high", 48, by_hand([(HIGH, 8), (0, 8), (LOW, 9)], [0, 65535, 9], three,
                                                                     [1, 2, 3], [-q_one, q_one - 1, 0], [M32, 0, 7])),
        ("the same to the right", 48, by_hand([(LOW, 8), (0, 8), (HIGH, 9)], [0, 65535, 9], three,
                                              [1, 2, 3], [-q_one, q_one - 1, 0], [M32, 0, 7])),
        ("the far corner of the first pixel", 48, by_hand([(HIGH, 9), (LOW, 24), (HIGH, 40)], [65535, 0, 65535], three,
                                                           [-q_one, q_one - 1, -q_one], [0, 0, 0], [M32, M32, 0])),
        ("on one line: nothing", 48, by_hand([(0, 0), (160, 160), (320, 320)], [1, 2, 3], three)),
        ("out of order: nothing", 48, by_hand([(0, 100), (160, 0), (320, 320)], [1, 2, 3], three)),
    ]
    for name, height, (words, flags) in examples:
        some, _far, clocks = await set_up(dut, rng, words, height, flags)
        assert some != name.endswith("nothing"), name
        await FallingEdge(dut.clk)
        # The same with the reciprocal late: the longest wait there is for
        # the smallest area (moved left 31 places), the shortest for the
        # largest (not moved).
        if some:
            _some, _far, late = await set_up(dut, rng, words, height, flags, again=True)
            wait = late - clocks
            assert 38 - AGAIN_AFTER <= wait <= 69 - AGAIN_AFTER, (name, wait)
            assert not name.startswith("the smallest area") or wait == 69 - AGAIN_AFTER, (name, wait)
            assert not name.startswith("the whole range") or wait == 38 - AGAIN_AFTER, (name, wait)
            await FallingEdge(dut.clk)

    # The first of them by its numbers: a level attribute starts half a unit
    # up and has no gradients.
    words, flags = by_hand(big, [700, 700, 700])
    await set_up(dut, rng, words, 48, flags)
    got = int(dut.list.value)
    assert [(got >> (16 * place)) & M16 for place in range(rm.P_Z, rm.P_Z + 6)] == [0x8000, 700, 0, 0, 0, 0]


@cocotb.test()
async def reset_in_the_middle(dut):
    """A reset at any clock of edge setup and attribute setup: idle after
    it, no `done`, no word written, and the next triangle is right. At every
    clock for a triangle with depth only and for one with everything (about
    180 and 240 clocks), and for one that waits for the reciprocal."""
    await reset(dut)
    rng = random.Random(53)
    tri = [(100, 10), (10, 200), (300, 400)]
    depth_only = by_hand(tri, [5, 60000, 700])
    everything = by_hand(tri, [5, 60000, 700], [(1, 2, 3, 4), (250, 128, 0, 255), (0, 255, 77, 0)],
                         [0, 1 << 30, -5], [7, 8, 1 << 20], [1 << 31, 1 << 29, 1 << 30], [3, 1 << 28, -9], [1 << 27, 6, 0])
    runs = [(depth_only, at, False) for at in range(0, 190)] + [(everything, at, False) for at in range(0, 246)]
    runs += [(everything, at, True) for at in range(100, 311)]
    for (words, flags), at, again in runs:
        dut.go.value = 1
        dut.first.value = packed(words)
        dut.height.value = 48
        drive(dut, flags)
        dut.again.value = int(again)
        await FallingEdge(dut.clk)
        dut.go.value = 0
        for _ in range(at):
            await FallingEdge(dut.clk)
        dut.rst.value = 1
        await FallingEdge(dut.clk)
        dut.rst.value = 0
        for _ in range(3):
            assert not int(dut.busy.value) and not int(dut.done.value), f"reset after {at} clocks"
            assert not int(dut.u_attr_setup.busy.value) and not int(dut.u_attr_setup.wr.value), f"reset after {at} clocks"
            await FallingEdge(dut.clk)
        other, height, other_flags, other_again = next(triangles(rng, 1))
        await set_up(dut, rng, other, height, other_flags, again=other_again)
        await FallingEdge(dut.clk)


def test_rast_attr_setup():
    sim = get_runner("verilator")
    build_dir = ROOT / "build" / "cocotb" / "rast_attr_setup"
    sim.build(
        sources=[
            ROOT / "sim" / "cocotb" / "tb_attr_setup.sv",
            ROOT / "rtl" / "rast" / "rast_attr_setup.sv",
            ROOT / "rtl" / "rast" / "rast_attr_recip.sv",
            ROOT / "rtl" / "rast" / "rast_edge_setup.sv",
            ROOT / "rtl" / "common" / "div_serial.sv",
            ROOT / "rtl" / "common" / "promise.sv",
        ],
        hdl_toplevel="tb_attr_setup",
        build_dir=build_dir,
        build_args=["--timing", "-Wall", "-Wno-fatal"],
        always=True,
    )
    sim.test(hdl_toplevel="tb_attr_setup", test_module="test_rast_attr_setup", build_dir=build_dir, test_dir=build_dir)
