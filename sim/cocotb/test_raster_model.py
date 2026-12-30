"""Tests of the rasteriser's reference model and of the PC-side triangle
setup, without any simulator.

The model (sim/models/raster_model.py) steps along edges with whole numbers
and remainders, and interpolates depth and colour with constant gradients;
the setup (sw/host/raster.py) works those numbers out. Here the two together
are compared with the plainest statement of what a triangle is: for every
pixel, is its centre inside, by the three edge equations, and what is the
value of the plane through the vertices there, in exact arithmetic.
"""

import math
import random
import time
import sys
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "sim" / "models"))
sys.path.insert(0, str(ROOT / "sw" / "host"))

import pytest  # noqa: E402

import raster  # noqa: E402
import raster_model as rm  # noqa: E402
from vertex_buffer import BufferRaster  # noqa: E402

SUB, HALF = raster.SUB, raster.HALF
# Every mode bit that is about what is drawn with one texture and in every submission format.
FEATURES = rm.MODE_MASK & ~(rm.MODE_SETUP | rm.MODE_TWO_TEXTURES | rm.MODE_VERTEX_ALPHA)

# Every test here runs three times, once in each submission format: with a
# triangle sent as its edge parameters and its attributes' gradients, all
# ready to rasterise with ("pc_setup", the first list there was; obsolete,
# and tested as long as it is there); with its three vertices, the model
# doing the triangle setup as the FPGA does ("unindexed", docs/edge-setup.md
# and docs/attribute-setup.md); and with its three vertices written into the
# model's vertex buffer and drawn by their indices
# ("indexed", docs/vertex-buffer.md). setup() below makes the model and the
# library for the format of the moment. A test that is about one format's
# words, or goes through all formats by itself, says so with @once.
FORMATS = raster.FORMATS
assert FORMATS == ("pc_setup", "unindexed", "indexed")
FORMAT = "pc_setup"


@pytest.fixture(autouse=True)
def each_format(request):
    global FORMAT
    FORMAT = request.param
    yield
    FORMAT = "pc_setup"


def pytest_generate_tests(metafunc):
    ways = FORMATS[:1] if metafunc.definition.get_closest_marker("once") else FORMATS
    metafunc.parametrize("each_format", ways, ids=ways, indirect=True)


once = pytest.mark.once


class CountingMemory(dict):
    """Word-addressed memory that keeps count of the writes to each word, and
    lists of the writes and of the reads (mem[address]; a word that was never
    written is not there)."""

    def __init__(self):
        super().__init__()
        self.count = {}
        self.log = []
        self.reads = []

    def __getitem__(self, addr):
        self.reads.append(addr)
        return super().__getitem__(addr)

    def __setitem__(self, addr, value):
        self.count[addr] = self.count.get(addr, 0) + 1
        self.log.append((addr, value))
        super().__setitem__(addr, value)


class ModelLink:
    """Stands in for the serial link: register writes go to the model."""

    def __init__(self, model):
        self.model = model
        self.sent = []       # (offset, value), for replaying to the hardware

    def write(self, addr, value):
        if raster.RAST <= addr < raster.RAST + 0x100:
            self.sent.append((addr - raster.RAST, value))
            self.model.write(addr - raster.RAST, value)

    def write_block(self, addr, values):
        for value in values:
            self.write(addr, value)

    def read(self, addr):
        return self.model.read(addr - raster.RAST) if raster.RAST <= addr < raster.RAST + 0x100 else 0

    def mem_write(self, addr, words):
        """As the PC writes to the memory: not counted as drawing."""
        self.uploaded = True
        for n, word in enumerate(words):
            dict.__setitem__(self.model.mem, addr + n, word)


def setup(width=64, height=48, base=0, depth_words=rm.DEPTH_WORDS, tex_bits=rm.TEX_BITS):
    mem = CountingMemory()
    model = rm.RasterModel(mem, depth_words, tex_bits)
    link = ModelLink(model)
    r = raster.Raster(link, base, width, height)
    r.send_as(FORMAT)
    return mem, model, link, r


def sub(vertex):
    """A vertex in sub-pixels, as raster.Raster.triangle rounds it."""
    return round(vertex[0] * SUB), round(vertex[1] * SUB), round(vertex[2])


def inside(a, b, c, px, py):
    """Is the centre of pixel (px, py) in the triangle, by the top-left rule?
    Vertices in sub-pixels."""
    area2 = (b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1])
    if area2 == 0:
        return False
    s = 1 if area2 > 0 else -1
    cx, cy = SUB * px + HALF, SUB * py + HALF
    for p, q in ((a, b), (b, c), (c, a)):
        dx, dy = s * (q[0] - p[0]), s * (q[1] - p[1])
        side = dx * (cy - p[1]) - dy * (cx - p[0])   # > 0 on the inner side
        if side < 0:
            return False
        if side == 0:
            # On the edge: counts for a left edge (going up, the inside to
            # its right) and for a top edge (going right, the inside below).
            if not (dy < 0 or (dy == 0 and dx > 0)):
                return False
    return True


def area2(a, b, c):
    return (b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1])


def plane_at(a, b, c, values, px, py):
    """The exact value at a pixel's centre of the plane that has `values` at
    the three vertices."""
    va, vb, vc = values
    per_x = Fraction((vb - va) * (c[1] - a[1]) - (vc - va) * (b[1] - a[1]), area2(a, b, c))
    per_y = Fraction((vc - va) * (b[0] - a[0]) - (vb - va) * (c[0] - a[0]), area2(a, b, c))
    return va + per_x * (SUB * px + HALF - a[0]) + per_y * (SUB * py + HALF - a[1])


def depth_at(a, b, c, px, py):
    return plane_at(a, b, c, (a[2], b[2], c[2]), px, py)


def random_colours(rng):
    return [[rng.choice([0, 255, rng.randrange(256)]) for _ in range(3)] for _ in range(3)]


def covered(a, b, c, width, height):
    return {(x, y) for y in range(height) for x in range(width) if inside(a, b, c, x, y)}


def random_vertex(rng, width, height, kind):
    """Vertices of several kinds: on whole pixels, on pixel centres (where
    ties happen), anywhere, and well outside the surface."""
    z = rng.choice([0, 65535, rng.randrange(65536)])
    if kind == "whole":
        return rng.randint(-4, width + 4), rng.randint(-4, height + 4), z
    if kind == "centres":
        return rng.randint(-4, width + 4) + 0.5, rng.randint(-4, height + 4) + 0.5, z
    if kind == "far":
        return rng.uniform(-3 * width, 4 * width), rng.uniform(-3 * height, 4 * height), z
    return rng.uniform(-6, width + 6), rng.uniform(-6, height + 6), z


def random_triangle(rng, width, height):
    kind = rng.choice(["whole", "centres", "any", "any", "far"])
    tri = [random_vertex(rng, width, height, kind) for _ in range(3)]
    if rng.random() < 0.15:     # a flat top or bottom
        tri[1] = (tri[1][0], tri[0][1], tri[1][2])
    if rng.random() < 0.1:      # a thin one
        tri[2] = (tri[0][0] + rng.uniform(-1, 1), tri[2][1], tri[2][2])
    return tri


def test_pixels_are_those_with_centres_inside():
    rng = random.Random(1)
    width, height = 40, 30
    for n in range(400):
        mem, model, link, r = setup(width, height, base=1000)
        r.depth(test=False, write=False)
        tri = random_triangle(rng, width, height)
        r.triangle(*tri, color=0x1234)
        want = covered(*(sub(v) for v in tri), width, height)
        got = {((addr - 1000) % width, (addr - 1000) // width) for addr in mem}
        assert got == want, f"triangle {n} {tri}: extra {sorted(got - want)[:5]}, missing {sorted(want - got)[:5]}"
        assert all(count == 1 for count in mem.count.values()), f"triangle {n}: a pixel drawn twice"
        assert all(value == 0x1234 for value in mem.values())


def test_triangles_sharing_edges_share_no_pixels():
    """A sheet of triangles over the whole surface: every pixel exactly once."""
    rng = random.Random(2)
    width, height = 48, 36
    for n in range(12):
        mem, model, link, r = setup(width, height)
        r.depth(test=False, write=False)
        step = rng.choice([5, 9, 17])
        cols, rows = width // step + 4, height // step + 4    # reaches past every side of the surface
        snap = rng.choice([1, 2, 16])   # some sheets with vertices on pixel centres
        grid = [[((i - 1) * step + round(rng.uniform(-0.45, 0.45) * step * snap) / snap + 0.5 * (snap == 1),
                  (j - 1) * step + round(rng.uniform(-0.45, 0.45) * step * snap) / snap + 0.5 * (snap == 1), 0)
                 for i in range(cols)] for j in range(rows)]
        triangles = []
        for j in range(rows - 1):
            for i in range(cols - 1):
                p, q, s, t = grid[j][i], grid[j][i + 1], grid[j + 1][i], grid[j + 1][i + 1]
                # Cut the four-sided cell along either diagonal; if moving its
                # vertices about has dented it, only one of them is inside.
                cuts = [[(p, q, s), (q, t, s)], [(p, q, t), (p, t, s)]]
                rng.shuffle(cuts)
                triangles += next(cut for cut in cuts if all(area2(*tri) > 0 for tri in cut))
        rng.shuffle(triangles)
        for tri in triangles:
            tri = list(tri)
            rng.shuffle(tri)             # the order of the vertices must not matter
            if n % 2:
                r.triangle(*tri, color=rng.randrange(65536))
            else:                        # nor whether the colour changes across it
                r.triangle(*tri, colors=random_colours(rng))
        counts = [mem.count.get(y * width + x, 0) for y in range(height) for x in range(width)]
        assert set(counts) == {1}, f"sheet {n}: {counts.count(0)} pixels left out, {sum(c > 1 for c in counts)} drawn twice"
        assert all(0 <= addr < width * height for addr in mem)   # and nothing outside the surface


def test_depth_follows_the_plane():
    rng = random.Random(3)
    width, height = 40, 30
    worst = 0
    for n in range(300):
        mem, model, link, r = setup(width, height)
        r.clear_depth()
        tri = random_triangle(rng, width, height)
        r.triangle(*tri, color=1)
        a, b, c = (sub(v) for v in tri)
        for addr in mem:
            exact = depth_at(a, b, c, addr % width, addr // width)
            error = abs(model.depth[addr] - exact)
            worst = max(worst, error)
            assert error <= Fraction(3, 4), f"triangle {n} {tri}: depth {model.depth[addr]} at {addr}, exactly {float(exact)}"
        untouched = [d for at, d in enumerate(model.depth[:width * height]) if at not in mem]
        assert all(d == rm.FAR for d in untouched)
    assert worst > Fraction(1, 4)   # the test did see depths that needed rounding


def test_the_nearer_triangle_shows():
    """Two triangles through each other, drawn in either order: each pixel
    ends up with the colour of the one that is nearer there."""
    rng = random.Random(4)
    width, height = 40, 30
    for n in range(150):
        first, second = random_triangle(rng, width, height), random_triangle(rng, width, height)
        pictures = []
        for order in ((first, second), (second, first)):
            mem, model, link, r = setup(width, height)
            r.clear_depth()
            for tri in order:
                r.triangle(*tri, color=1 if tri is first else 2)
            pictures.append(dict(mem))
        a = [sub(v) for v in first]
        b = [sub(v) for v in second]
        for y in range(height):
            for x in range(width):
                in_a, in_b = inside(*a, x, y), inside(*b, x, y)
                at = y * width + x
                if in_a and in_b:
                    za, zb = depth_at(*a, x, y), depth_at(*b, x, y)
                    if abs(za - zb) > 2 and max(za, zb) < 65534:   # clearly one in front, and both in front of "far"
                        want = 1 if za < zb else 2
                        assert pictures[0][at] == want and pictures[1][at] == want, f"pair {n}, pixel {x},{y}"
                elif in_a or in_b:
                    want = 1 if in_a else 2
                    z = depth_at(*(a if in_a else b), x, y)
                    if z < 65534:
                        assert pictures[0][at] == want and pictures[1][at] == want, f"pair {n}, pixel {x},{y}"
                else:
                    assert at not in pictures[0] and at not in pictures[1]


def test_depth_modes():
    width, height = 16, 12
    mem, model, link, r = setup(width, height)
    square = [((2, 2, 100), (10, 2, 100), (2, 10, 100)), ((10, 2, 100), (10, 10, 100), (2, 10, 100))]

    # Before the depth buffer is cleared it holds zeros: nothing is nearer.
    for tri in square:
        r.triangle(*tri, color=1)
    assert not mem

    r.clear_depth()
    for tri in square:
        r.triangle(*tri, color=1)
    assert len(mem) == 64 and model.depth[2 * width + 2] == 100

    # The same depth again is not nearer.
    for tri in square:
        r.triangle(*tri, color=2)
    assert set(mem.values()) == {1}

    # Without the test everything is drawn; without writing, the buffer stays.
    r.depth(test=False, write=False)
    far = [tuple((x, y, 5000) for x, y, _ in tri) for tri in square]
    for tri in far:
        r.triangle(*tri, color=3)
    assert set(mem.values()) == {3} and model.depth[2 * width + 2] == 100

    # Test without writing: drawn where nearer, and the buffer stays.
    r.depth(test=True, write=False)
    near = [tuple((x, y, 50) for x, y, _ in tri) for tri in square]
    for tri in near:
        r.triangle(*tri, color=4)
    assert set(mem.values()) == {4} and model.depth[2 * width + 2] == 100


def test_depth_compare_functions():
    """Each depth compare function against a depth buffer that holds 1000
    everywhere: a triangle nearer than that, one at the same depth and one
    farther, with depth write off so that the buffer stays as it is."""
    width, height = 16, 12
    passes = {"never": "", "less": "n", "equal": "e", "lequal": "ne",
              "greater": "f", "notequal": "nf", "gequal": "ef", "always": "nef"}
    assert tuple(passes) == raster.DEPTH_FUNCS
    for func, drawn in passes.items():
        mem, model, link, r = setup(width, height)
        r.clear_depth(1000)
        assert set(model.depth) == {1000}
        r.depth(write=False, func=func)
        assert model.read(rm.DEPTH) == raster.DEPTH_FUNCS.index(func) << 16 | 1000
        for name, z in (("n", 999), ("e", 1000), ("f", 1001)):
            before = len(mem.log)
            r.triangle((2, 2, z), (10, 2, z), (2, 10, z), color=z)
            assert len(mem.log) - before == (28 if name in drawn else 0), (func, name)
        assert set(model.depth) == {1000}
        assert model.counters[rm.PIXELS] == 3 * 28 and model.counters[rm.WRITTEN] == 28 * len(drawn)

    with pytest.raises(ValueError):
        r.depth(func="nearer")
    with pytest.raises(ValueError):
        r.clear_depth(65536)


def test_depth_state_stays_unless_given():
    mem, model, link, r = setup(16, 12)
    assert model.read(rm.DEPTH) == rm.DEPTH_RESET == 0x1FFFF
    r.depth(func="gequal", only=True)
    r.depth(test=False)                    # the function and "only" are not touched
    r.clear_depth(7)
    assert model.read(rm.DEPTH) == rm.DEPTH_ONLY | rm.DEPTH_GEQUAL << 16 | 7
    r.clear_depth()
    r.depth(func="less", only=False)
    assert model.read(rm.DEPTH) == rm.DEPTH_RESET
    # A new Raster puts the register back to what it is after a reset.
    model.write(rm.DEPTH, 0xFFFFFFFF)
    assert model.read(rm.DEPTH) == rm.DEPTH_MASK
    raster.Raster(link, 0, 16, 12)
    assert model.read(rm.DEPTH) == rm.DEPTH_RESET
    assert raster.has_depth_state(link) and model.read(rm.DEPTH) == rm.DEPTH_RESET


def test_depth_only():
    """A depth-only pass: depths are written and the surface is not. What
    is drawn after it with "equal" is drawn exactly where it was."""
    width, height = 16, 12
    mem, model, link, r = setup(width, height)
    r.clear_depth()
    r.depth(only=True)
    r.triangle((2, 2, 500), (10, 2, 500), (2, 10, 500), color=1)
    assert not mem.log and sorted(model.depth).count(500) == 28
    assert model.counters[rm.PIXELS] == 28 and model.counters[rm.WRITTEN] == 0
    where = {at for at, depth in enumerate(model.depth) if depth == 500}

    r.depth(func="equal", only=False)
    r.triangle((0, 0, 500), (64, 0, 500), (0, 48, 500), color=2)      # the whole surface
    assert set(mem) == where and set(mem.values()) == {2}

    # With depth write off as well, a triangle does nothing at all.
    r.depth(write=False, func="always", only=True)
    before = list(model.depth)
    r.triangle((0, 0, 9), (64, 0, 9), (0, 48, 9), color=3)
    assert set(mem.values()) == {2} and model.depth == before

    # The mip levels of a drawn texture are drawn all the same, and "depth
    # only" is on again afterwards.
    textures = raster.Textures(r, 0x8000)
    drawn_texture = textures.room(4)
    r.target(drawn_texture)
    r.depth(test=False, write=False, only=False)
    r.triangle((0, 0, 0), (8, 0, 0), (0, 8, 0), color=raster_color(8, 8, 8))
    r.depth(only=True)
    r.make_levels(drawn_texture)
    assert set(mem[drawn_texture.base + n] for n in range(21)) == {raster_color(8, 8, 8)}
    assert model.read(rm.DEPTH) & rm.DEPTH_ONLY and model.mode & rm.MODE_DEPTH_TEST


def test_the_farther_wins_with_greater():
    """The depth buffer the other way round: cleared to the nearest depth,
    and a pixel drawn if it is farther."""
    width, height = 16, 12
    mem, model, link, r = setup(width, height)
    r.clear_depth(0)
    r.depth(func="greater")
    r.triangle((0, 0, 300), (64, 0, 300), (0, 48, 300), color=1)
    r.triangle((2, 2, 200), (10, 2, 200), (2, 10, 200), color=2)      # nearer: not drawn
    assert set(mem.values()) == {1}
    r.triangle((2, 2, 400), (10, 2, 400), (2, 10, 400), color=3)      # farther: drawn
    assert sorted(mem.values()).count(3) == 28 and sorted(model.depth).count(400) == 28
    r.triangle((0, 0, 0), (64, 0, 0), (0, 48, 0), color=4)            # depth 0 is not farther than anything
    assert 4 not in mem.values()


def test_surface_larger_than_the_depth_buffer():
    width, height = 16, 12
    mem, model, link, r = setup(width, height, depth_words=100)    # 6 rows and 4 pixels
    r.clear_depth()
    whole = ((0, 0, 7), (32, 0, 7), (0, 24, 7))
    r.triangle(*whole, color=1)
    assert set(mem) == set(range(100))            # with the test on: only where there is a depth
    r.depth(test=False)
    r.triangle(*whole, color=2)
    assert set(mem) == set(range(width * height))  # without: everywhere
    assert len(model.depth) == 100


def test_colours_follow_the_plane():
    rng = random.Random(7)
    width, height = 40, 30
    seen = set()
    for n in range(300):
        mem, model, link, r = setup(width, height)
        r.depth(test=False, write=False)
        tri, colours = random_triangle(rng, width, height), random_colours(rng)
        r.triangle(*tri, colors=colours)
        a, b, c = (sub(v) for v in tri)
        for addr, value in mem.items():
            got = value >> 11, (value >> 5) & 0x3F, value & 0x1F
            for part, shift in enumerate((3, 2, 3)):
                exact = plane_at(a, b, c, [colour[part] for colour in colours], addr % width, addr // width)
                # The 8-bit value is the exact one rounded, give or take the
                # gradients' rounding; the memory gets its upper bits.
                low, high = math.floor(exact + Fraction(1, 4)), math.floor(exact + Fraction(3, 4))
                assert low >> shift <= got[part] <= high >> shift, \
                    f"triangle {n} {tri} {colours}: part {part} is {got[part]} at {addr}, exactly {float(exact)}"
            seen.add(value)
    assert len(seen) > 3000   # the test did see many colours


def test_dither():
    """An area of one 8-bit colour: without dithering every pixel gets the
    16-bit colour below it; with dithering a mix of two neighbours among the
    memory's colours, in every 4x4 pixels, whose average is the 8-bit colour
    on the memory's scale exactly: 255 is the memory's largest, 31 (or, for
    green, 63), so a part is worth its value less a 32nd (a 64th) of it."""
    width = height = 16
    square = [((0, 0, 0), (16, 0, 0), (0, 16, 0)), ((16, 0, 0), (16, 16, 0), (0, 16, 0))]
    for level in (0, 1, 7, 100, 137, 201, 248, 250, 253, 255):
        for dither in (False, True):
            mem, model, link, r = setup(width, height)
            r.depth(test=False, write=False)
            r.dither(dither)
            for tri in square:
                r.triangle(*tri, colors=[(level, level, 255 - level)] * 3)
            assert len(mem) == 256
            for ty in range(0, height, 4):
                for tx in range(0, width, 4):
                    tile = [mem[(ty + y) * width + tx + x] for y in range(4) for x in range(4)]
                    reds, greens = [v >> 11 for v in tile], [(v >> 5) & 0x3F for v in tile]
                    if dither:
                        scaled_red, scaled_green = level - level // 32, level - level // 64
                        assert sum(reds) * 8 == 16 * scaled_red and sum(greens) * 4 == 16 * scaled_green
                        assert set(reds) <= {scaled_red >> 3, (scaled_red >> 3) + 1}
                        assert set(greens) <= {scaled_green >> 2, (scaled_green >> 2) + 1}
                        # That scale is right to within a level's worth of rounding: 31 for 255.
                        assert abs(Fraction(sum(reds), 16) - Fraction(level * 31, 255)) < Fraction(1, 8)
                        assert abs(Fraction(sum(greens), 16) - Fraction(level * 63, 255)) < Fraction(1, 4)
                    else:
                        assert set(reds) == {level >> 3} and set(greens) == {level >> 2}
    # The brightest colour is the memory's brightest in every pixel: nothing goes past it.
    mem, model, link, r = setup(width, height)
    r.depth(test=False, write=False)
    r.dither(True)
    r.triangle(*square[0], colors=[(255, 255, 255)] * 3)
    assert set(mem.values()) == {0xFFFF}


def test_dither_pattern():
    """Which pixels go up a step. The pattern is the 4x4 "ordered dither"
    matrix, made here the usual way from the 2x2 one: every number 0..15
    once, and neighbours far apart. Red and blue (on the memory's scale: see
    test_dither) lose 3 bits and go up where their lost bits plus half the
    pattern's number reach 8; green loses 2 and goes up where its lost bits
    plus a quarter of the number reach 4."""
    two = [[0, 2], [3, 1]]
    pattern = [[4 * two[y % 2][x % 2] + two[y // 2][x // 2] for x in range(4)] for y in range(4)]
    assert sorted(sum(pattern, [])) == list(range(16))
    width, height = 12, 8
    for level in range(256):
        mem, model, link, r = setup(width, height)
        r.depth(test=False, write=False)
        r.dither()
        r.triangle((0, 0, 0), (24, 0, 0), (0, 16, 0), colors=[(level, level, level)] * 3)
        assert len(mem) == width * height
        red, green = level - level // 32, level - level // 64
        for at, value in mem.items():
            t = pattern[at // width % 4][at % width % 4]
            want_red = (red >> 3) + ((red & 7) + (t >> 1) >= 8)
            want_green = (green >> 2) + ((green & 3) + (t >> 2) >= 4)
            assert want_red <= 31 and want_green <= 63
            assert value == want_red << 11 | want_green << 5 | want_red, f"level {level} at {at % width}, {at // width}"


def test_dither_of_one_colour():
    """A colour that the memory has stays as it is in every pixel, with
    dithering on: a triangle of one colour is not speckled. (Its 8 bits a
    part are its 5 or 6 with the upper ones repeated below, so that 0 stays
    0 and the largest becomes 255. Until the review of December 2026 the
    repeated bits were dithered like any other, and half the pixels of
    0x8410 came out as 0x8C31.)"""
    for color in range(0x10000):                      # every colour, at every place of the pattern
        parts = rm.expand565(color)
        assert all(rm.to565(*parts, x, y, True) == color for y in range(4) for x in range(4)), hex(color)
    width = height = 8
    for color in (0x8410, 0x1234, 0xF81F, 0x0000, 0xFFFF, 0x7BEF, 0xE000):
        mem, model, link, r = setup(width, height)
        r.depth(test=False, write=False)
        r.dither()
        r.triangle((0, 0, 0), (16, 0, 0), (0, 16, 0), color=color)
        assert len(mem) == width * height and set(mem.values()) == {color}


def test_a_program_stopped_halfway_through_a_triangle():
    """What a program before this one left in the parameter list (it was
    stopped in the middle of a triangle, say) is not the start of this
    one's first triangle: a new Raster starts the list afresh."""
    tri = ((2, 2, 0), (30, 4, 0), (6, 28, 0))
    mem, model, link, r = setup(32, 32)
    r.depth(test=False, write=False)
    r.triangle(*tri, color=0x1234)
    whole = dict(mem)
    assert len(whole) > 300

    mem, model, link, r = setup(32, 32)
    for word in (5, 0, 3, 9, 1, 0, 0, 7, 2, 4):          # ten words of somebody's triangle, and no more
        link.write(raster.RAST_PARAM, word)
    r = raster.Raster(link, 0, 32, 32)                    # the next program
    r.depth(test=False, write=False)
    r.triangle(*tri, color=0x1234)
    assert dict(mem) == whole and model.counters[rm.TRIANGLES] == 1


def test_flat_colour():
    """One colour for the whole triangle comes out as it was given."""
    mem, model, link, r = setup(16, 12)
    r.depth(test=False, write=False)
    for color in (0x0000, 0xFFFF, 0x1234, 0xF81F, 0x07E0, 0x8410):
        r.triangle((0, 0, 0), (8, 0, 0), (0, 8, 0), color=color)
        assert set(mem.values()) == {color}
    # Also after a triangle with a colour per vertex.
    r.triangle((0, 0, 0), (8, 0, 0), (0, 8, 0), colors=[(255, 0, 0), (0, 255, 0), (0, 0, 255)])
    assert len(set(mem.values())) > 10
    r.triangle((0, 0, 0), (8, 0, 0), (0, 8, 0), color=0x4321)
    assert set(mem.values()) == {0x4321} and len(mem) == 28


@once
def test_parameter_list():
    mem, model, link, r = setup(16, 12)
    r.depth(test=False, write=False)
    words = raster.triangle_words((0, 0, 0), (16 * 8, 0, 0), (0, 16 * 8, 0))
    assert len(words) == 25 == rm.list_length(0)
    link.write(raster.RAST_COLOR, 9)
    for word in words[:7]:
        link.write(raster.RAST_PARAM, word)
    assert link.read(raster.RAST_PARAM) == 7
    link.write(raster.RAST_CTRL, 0)               # starts the list afresh
    assert link.read(raster.RAST_PARAM) == 0
    r.send(words)
    assert link.read(raster.RAST_PARAM) == 0 and len(mem) == 28    # rows of 7, 6, ... 1 pixels
    assert set(mem.values()) == {9}
    assert link.read(raster.RAST_DST_SIZE) == 12 << 16 | 16 and link.read(raster.RAST_MODE) == 0

    # With shading on the list is longer: three more attributes of six words each.
    shaded = raster.triangle_words((0, 0, 0), (16 * 8, 0, 0), (0, 16 * 8, 0), colors=[(255, 255, 255)] * 3)
    assert len(shaded) == 43 == rm.list_length(rm.MODE_SHADE) and shaded[:25] == words
    mem.clear()
    link.write(raster.RAST_MODE, rm.MODE_SHADE)
    for word in shaded[:25]:
        link.write(raster.RAST_PARAM, word)
    assert link.read(raster.RAST_PARAM) == 25 and not mem
    for word in shaded[25:]:
        link.write(raster.RAST_PARAM, word)
    assert link.read(raster.RAST_PARAM) == 0 and set(mem.values()) == {0xFFFF} and len(mem) == 28

    # With texture on and shading off, the colours' 18 words are left out:
    # after word 24 comes word 43.
    uvs = [(0, 0), (8, 0), (0, 8)]
    textured = raster.triangle_words((0, 0, 0), (16 * 8, 0, 0), (0, 16 * 8, 0), uvs=uvs)
    assert len(textured) == 37 == rm.list_length(rm.MODE_TEXTURE) and textured[:25] == words
    mem.clear()
    link.write(raster.RAST_MODE, rm.MODE_TEXTURE)
    for word in textured[:25]:
        link.write(raster.RAST_PARAM, word)
    assert link.read(raster.RAST_PARAM) == 43 and not mem
    for n, word in enumerate(textured[25:]):
        assert link.read(raster.RAST_PARAM) == 43 + n
        link.write(raster.RAST_PARAM, word)
    assert link.read(raster.RAST_PARAM) == 0 and len(mem) == 28
    # With both, all 55.
    both = raster.triangle_words((0, 0, 0), (16 * 8, 0, 0), (0, 16 * 8, 0), colors=[(255, 255, 255)] * 3, uvs=uvs)
    assert len(both) == 55 == rm.list_length(rm.MODE_TEXTURE | rm.MODE_SHADE)
    assert both[:43] == shaded and both[43:] == textured[25:]
    mem.clear()
    link.write(raster.RAST_MODE, rm.MODE_TEXTURE | rm.MODE_SHADE)
    for n, word in enumerate(both):
        assert link.read(raster.RAST_PARAM) == n and not mem
        link.write(raster.RAST_PARAM, word)
    assert link.read(raster.RAST_PARAM) == 0 and len(mem) == 28

    # With perspective, six more words after the texture's: 43 or 61 in all.
    # Without texture the perspective bit adds none.
    deep = raster.triangle_words((0, 0, 0), (16 * 8, 0, 0), (0, 16 * 8, 0), uvs=uvs, ws=[2, 3, 4])
    assert len(deep) == 43 == rm.list_length(rm.MODE_TEXTURE | rm.MODE_PERSP) and deep[:25] == words
    mem.clear()
    link.write(raster.RAST_MODE, rm.MODE_TEXTURE | rm.MODE_PERSP)
    for n, word in enumerate(deep):
        assert link.read(raster.RAST_PARAM) == (n if n < 25 else n + 18) and not mem
        link.write(raster.RAST_PARAM, word)
    assert link.read(raster.RAST_PARAM) == 0 and len(mem) == 28
    all_of_it = raster.triangle_words((0, 0, 0), (16 * 8, 0, 0), (0, 16 * 8, 0), colors=[(255, 255, 255)] * 3,
                                      uvs=uvs, ws=[2, 3, 4])
    assert len(all_of_it) == 61 == rm.list_length(FEATURES & ~rm.MODE_MIP)
    assert all_of_it[:43] == shaded and all_of_it[43:] == deep[25:]
    mem.clear()
    link.write(raster.RAST_MODE, rm.MODE_TEXTURE | rm.MODE_SHADE | rm.MODE_PERSP)
    for n, word in enumerate(all_of_it):
        assert link.read(raster.RAST_PARAM) == n and not mem
        link.write(raster.RAST_PARAM, word)
    assert link.read(raster.RAST_PARAM) == 0 and len(mem) == 28
    assert rm.list_length(rm.MODE_PERSP) == 25 and rm.list_length(rm.MODE_PERSP | rm.MODE_SHADE) == 43
    mem.clear()
    link.write(raster.RAST_MODE, rm.MODE_PERSP)
    r.send(words)
    assert len(mem) == 28

    # With mip levels, one more word at the very end, word 61: after word 54
    # if there is no perspective. Without texture the bit adds none.
    small = raster.triangle_words((0, 0, 0), (16 * 8, 0, 0), (0, 16 * 8, 0), uvs=uvs, mip=0)
    assert len(small) == 38 == rm.list_length(rm.MODE_TEXTURE | rm.MODE_MIP) and small[:37] == textured
    mem.clear()
    link.write(raster.RAST_MODE, rm.MODE_TEXTURE | rm.MODE_MIP)
    for n, word in enumerate(small):
        assert link.read(raster.RAST_PARAM) == (n if n < 25 else 61 if n == 37 else n + 18) and not mem
        link.write(raster.RAST_PARAM, word)
    assert link.read(raster.RAST_PARAM) == 0 and len(mem) == 28
    everything = raster.triangle_words((0, 0, 0), (16 * 8, 0, 0), (0, 16 * 8, 0), colors=[(255, 255, 255)] * 3,
                                       uvs=uvs, ws=[2, 3, 4], mip=0)
    assert len(everything) == 62 == rm.list_length(FEATURES) == rm.PARAMS and everything[:61] == all_of_it
    mem.clear()
    link.write(raster.RAST_MODE, FEATURES & ~(rm.MODE_DEPTH_TEST | rm.MODE_DEPTH_WRITE | rm.MODE_DITHER))
    for n, word in enumerate(everything):
        assert link.read(raster.RAST_PARAM) == n and not mem
        link.write(raster.RAST_PARAM, word)
    assert link.read(raster.RAST_PARAM) == 0 and len(mem) == 28
    assert rm.list_length(rm.MODE_MIP) == 25 and rm.list_length(rm.MODE_MIP | rm.MODE_PERSP | rm.MODE_SHADE) == 43
    mem.clear()
    link.write(raster.RAST_MODE, rm.MODE_MIP)
    r.send(words)
    assert len(mem) == 28


@once
def test_words_fit_for_the_largest_triangles():
    rng = random.Random(5)
    limit = raster.MAX_COORD
    for n in range(2000):
        tri = [(rng.choice([-limit, limit, rng.randint(-limit, limit)]),
                rng.choice([-limit, limit, rng.randint(-limit, limit)]), rng.randrange(65536)) for _ in range(3)]
        words = raster.triangle_words(*tri, colors=random_colours(rng), height=1024)
        if words is None:
            continue
        assert all(0 <= word <= 0xFFFF for word in words)
        for edge, rows in ((rm.P_MAJOR, 1), (rm.P_MINOR1, words[rm.P_ROWS1]), (rm.P_MINOR2, words[rm.P_ROWS2])):
            _x, _step, e, num, d = words[edge:edge + 5]
            assert rows == 0 or (e < d and num < d), f"triangle {tri}: remainder {e}, fraction {num}/{d}"


def edge_walk(words, rows):
    """An edge's x in each of `rows` rows, stepped as the hardware steps it."""
    x, step, e, n, d = words
    out = []
    for _ in range(rows):
        out.append(x)
        x, e, _extra = rm.edge_step(x, e, step, n, d)
    return out


def corner_cases(rng, count):
    """Triangles in sub-pixels for edge setup: around a small surface,
    over the whole range of the coordinates, with flat tops and bottoms,
    thin ones, degenerate ones (without area) and ones without a row."""
    limit = raster.MAX_COORD
    for n in range(count):
        kind = rng.choice(["near", "near", "far", "ends", "flat", "thin", "line", "between rows"])
        if kind == "near":
            tri = [(rng.randint(-200, 1200), rng.randint(-200, 900)) for _ in range(3)]
        elif kind == "far":
            tri = [(rng.randint(-limit, limit), rng.randint(-limit, limit)) for _ in range(3)]
        elif kind == "ends":
            tri = [(rng.choice([-limit, limit, 0, 8, -8]), rng.choice([-limit, limit, 0, 8, 7, 9, -8])) for _ in range(3)]
        elif kind == "flat":
            y = rng.randint(-100, 900)
            tri = [(rng.randint(-200, 1200), y), (rng.randint(-200, 1200), y), (rng.randint(-200, 1200), rng.randint(-100, 900))]
        elif kind == "thin":
            p, q = [(rng.randint(-limit, limit), rng.randint(-2000, 3000)) for _ in range(2)]
            t = rng.random()
            tri = [p, q, (round(p[0] + t * (q[0] - p[0])) + rng.randint(-2, 2), round(p[1] + t * (q[1] - p[1])) + rng.randint(-2, 2))]
        elif kind == "line":
            p, d, k = (rng.randint(-300, 300), rng.randint(-300, 300)), (rng.randint(-9, 9), rng.randint(-9, 9)), rng.randint(2, 30)
            tri = [p, (p[0] + d[0], p[1] + d[1]), (p[0] + k * d[0], p[1] + k * d[1])]
        else:
            y = 16 * rng.randint(0, 40) + rng.randint(9, 23)       # all three between two rows' centres
            tri = [(rng.randint(-200, 1200), y + rng.randint(-1, 0)) for _ in range(3)]
        rng.shuffle(tri)
        yield tri, rng.choice([1, 30, 48, 240, 1024])


@once
def test_edge_setup_gives_the_library_s_edges():
    """Edge parameters worked out from the vertex positions, as the FPGA is
    to do it (the model's edge_setup_words), against the library's words:
    the same direction, rows and steps, and each edge at the same pixel in
    every row. (The remainders are other numbers: the library divides them
    by what they have in common, the FPGA counts in 1/dy of a pixel.)"""
    rng = random.Random(17)
    drawn = nothing = rows_walked = 0
    for tri, height in corner_cases(rng, 30000):
        ordered = sorted(tri, key=lambda v: (v[1], v[0]))
        verts = [part & 0xFFFF for v in ordered for part in v]
        got = rm.edge_setup_words(verts, height)
        words = raster.triangle_words(*[(x, y, 0) for x, y in tri], height=height)
        assert (got is None) == (words is None), (tri, height)
        if got is None:
            nothing += 1
            continue
        drawn += 1
        assert got[:4] == words[:4], (tri, height)
        assert all(0 <= word <= 0xFFFF for word in got)
        for edge, rows in ((rm.P_MAJOR, got[rm.P_ROWS1] + got[rm.P_ROWS2]), (rm.P_MINOR1, got[rm.P_ROWS1]), (rm.P_MINOR2, got[rm.P_ROWS2])):
            mine, theirs = got[edge:edge + 5], words[edge:edge + 5]
            if rows == 0:
                assert mine == [0] * 5 == theirs
                continue
            x, step, e, n, d = mine
            assert (x, step) == (theirs[0], theirs[1]) and e < d and n < d, (tri, height)      # what rast_edge asks of its user
            assert edge_walk(mine, rows) == edge_walk(theirs, rows), (tri, height)
            rows_walked += rows
        # Two vertices with one y may come in either order: the same rows,
        # and in each row the same two ends (which of them is the long
        # edge's changes, and the direction with it).
        if ordered[0][1] == ordered[1][1] or ordered[1][1] == ordered[2][1]:
            i = 0 if ordered[0][1] == ordered[1][1] else 1
            other = ordered[:i] + [ordered[i + 1], ordered[i]] + ordered[i + 2:]
            swapped = rm.edge_setup_words([part & 0xFFFF for v in other for part in v], height)

            def ends(w):
                long_edge = edge_walk(w[4:9], w[2] + w[3])
                short_edges = edge_walk(w[9:14], w[2]) + edge_walk(w[14:19], w[3])
                return [sorted(pair) for pair in zip(long_edge, short_edges)]
            assert swapped[1] == got[1] and swapped[2] + swapped[3] == got[2] + got[3] and ends(swapped) == ends(got), (tri, height)
    assert drawn > 15000 and nothing > 3000 and rows_walked > 500000, (drawn, nothing, rows_walked)      # the test did see both


def in_the_list(words, mode):
    """Parameter words put where the list's count puts them: the list's 62
    places, and the places in the order they were filled."""
    params, places, at = [0] * rm.PARAMS, [], 0
    for word in words:
        assert not places or places[-1] < rm.last_word(mode)        # no word after the last
        params[at] = word
        places.append(at)
        at = rm.next_place(at, mode)
    assert places[-1] == rm.last_word(mode)
    return params, places


def exact_six(verts, height, values, half):
    """An interpolant's six words in whole numbers of any size (class
    Whole of the study, the reference of the rule of precision), for
    `values` in 1/65536 at the vertices, which are in order from the top."""
    import setup_study
    a, b, c = verts
    top = max(raster.first_row(a[1]), 0)
    major = raster.Edge(a, c)
    x_first = major.at_row(top)[0] - (1 if area2(a, b, c) < 0 else 0)
    return setup_study.Whole().plane(a, b, c, (list(values), 65536), x_first, top, major.dx // major.dy, 1 if half else 0)


def words_apart(ours, theirs):
    """Two interpolants' six words: how far apart the start, the gradient
    per row and the gradient per pixel are, as numbers of 32 bits that wrap
    around."""
    import setup_study
    return [(setup_study.signed(ours[i], ours[i + 1]) - setup_study.signed(theirs[i], theirs[i + 1]) + (1 << 31)) % (1 << 32) - (1 << 31)
            for i in (0, 2, 4)]


@once
def test_vertex_attributes_give_words_within_the_rule():
    """An interpolant's six words worked out from what the attribute is at
    the three vertices, as the FPGA does it (the model's attr_setup_words:
    with a reciprocal of the area), against the exact arithmetic on the same
    per-vertex values: the start and the gradient per pixel within 1, the
    gradient per row within 1 and what the long edge's step makes of the 1
    of the gradient per pixel (it is a quotient plus the step times that
    gradient). For every attribute whose gradients fit their 32 bits: for a
    triangle thinner than a pixel nothing is promised. (The quotients
    themselves, and attributes of any size, are in the test after this
    one.) And what the library puts into the list is each attribute as it
    was given: depth and colour as they are, the texture coordinates
    rounded to 2**-16."""
    import setup_study

    seen = {"triangles": 0, "vertices": 0, "nothing": 0, "wrap": 0, "differ": 0}

    def check(a, b, c, colors=None, uvs=None, height=1024, ws=None, wrap=None, mip=None):
        args = (a, b, c, colors, uvs, height, ws, wrap, mip)
        sent, plain = raster.triangle_words(*args, fpga_setup=True), raster.triangle_words(*args)
        assert (sent is None) == (plain is None), args
        if sent is None:
            seen["nothing"] += 1
            return
        mode = rm.MODE_SETUP | (rm.MODE_SHADE if colors else 0) | (rm.MODE_TEXTURE if uvs else 0) | (
            rm.MODE_PERSP if uvs and ws else 0) | (rm.MODE_MIP if uvs and mip is not None else 0)
        assert len(sent) == rm.list_length(mode) and all(0 <= word <= 0xFFFF for word in sent), args
        params, _places = in_the_list(sent, mode)
        head = rm.edge_setup_words(params[:6], height)
        assert head[:4] == plain[:4]

        # What was given, vertex by vertex from the top, as it should have arrived.
        order = sorted(range(3), key=lambda i: ((a, b, c)[i][1], (a, b, c)[i][0]))
        verts = [(a, b, c)[i] for i in order]
        given = [(rm.P_Z, [vert[2] << 16 for vert in verts], True)]
        if colors:
            given += [(place, [colors[i][part] << 16 for i in order], True) for part, place in enumerate((rm.P_R, rm.P_G, rm.P_B))]
        if uvs:
            stepped = raster.perspective_values(uvs, ws, wrap) if ws else list(zip(*uvs))
            given += [(place, [math.floor(part[i] * 65536 + 0.5) for i in order], False)
                      for part, place in zip(stepped, (rm.P_U, rm.P_V, rm.P_Q))]
        assert rm.vertex_attrs(params, mode) == given, args

        step = abs((verts[2][0] - verts[0][0]) // (verts[2][1] - verts[0][1]))
        for place, values, half in given:
            got = rm.attr_setup_words(params[:6], head, values, half)
            seen["vertices"] += 1
            if not steps_fit(verts, values):
                seen["wrap"] += 1
                continue
            start, per_row, per_px = words_apart(got, exact_six(verts, height, values, half))
            assert abs(start) <= 1 and abs(per_px) <= 1 and abs(per_row) <= 1 + step * abs(per_px), f"the value at {place}: {args}"
            seen["differ"] += (start, per_row, per_px) != (0, 0, 0)
            # Depth and colour: the words of the list that has the gradients
            # (the library's own, which are the exact ones here) are as near.
            if place < rm.P_U:
                start, per_row, per_px = words_apart(got, plain[place:place + 6])
                assert abs(start) <= 1 and abs(per_px) <= 1 and abs(per_row) <= 1 + step * abs(per_px), f"the value at {place}: {args}"
        seen["triangles"] += 1

    def steps_fit(verts, values):
        """Whether an attribute's gradients per pixel and straight down fit
        32 bits. (Not so for a steep attribute on a narrow triangle: the
        words are then the low 32 bits, as the exact ones are.)"""
        a, b, c = verts
        area = abs(area2(a, b, c))
        across = (values[1] - values[0]) * (c[1] - a[1]) - (values[2] - values[0]) * (b[1] - a[1])
        down = (values[2] - values[0]) * (b[0] - a[0]) - (values[1] - values[0]) * (c[0] - a[0])
        return all(-(1 << 31) <= (2 * SUB * abs(part) + area) // (2 * area) < 1 << 31 for part in (across, down))

    rng = random.Random(29)
    for kind in ("on screen", "extreme"):       # each with depth, colours, a texture in perspective, mip levels
        for args in setup_study.random_triangles(rng, 1500, kind):
            check(*args)
    # Without shading, texture or perspective, and with each alone; triangles with no pixels too.
    for n in range(1500):
        tri = [(rng.randint(-40 * SUB, 360 * SUB), rng.randint(-40 * SUB, 280 * SUB), rng.choice([0, 65535, rng.randrange(65536)])) for _ in range(3)]
        if n % 10 == 0:
            tri[2] = (tri[2][0], tri[0][1] + rng.randint(-3, 3), tri[2][2])
        uvs = [(rng.randint(-50000, 50000) / 256, rng.randint(-50000, 50000) / 256) for _ in range(3)]
        for more in ({}, {"colors": random_colours(rng)}, {"uvs": uvs}, {"uvs": uvs, "mip": 0}, {"uvs": uvs, "ws": [rng.uniform(1, 30) for _ in range(3)]}):
            check(*tri, height=240, **more)
    assert seen["triangles"] > 9000 and seen["vertices"] > 40000 and seen["nothing"] > 10 and seen["wrap"] > 100, seen
    assert 0 < seen["differ"] < seen["vertices"] // 50, seen           # a word in a few hundred is another one


@once
def test_the_reciprocal_s_words_are_within_the_rule():
    """Attribute setup with a reciprocal (docs/attribute-reciprocal.md; the
    model's attr_setup_words, which is the hardware's arithmetic). The
    rule: each of an attribute's three quotients (per pixel; per row before
    the step's product is added; the start before the value at the vertex
    is) is within 1 of the exact quotient, rounded to the nearest. Here for
    every quotient below 2**32 either way, which is more than every one
    that fits its 32 bits; and never away from 0. What the reciprocal is.
    And that the words are those of the arithmetic that was measured
    (recip_study.py, way `design`)."""
    import recip_study
    import setup_study

    # The reciprocal: 34 bits with the top one set, and the largest number
    # that times the moved area is below 2**65.
    rng = random.Random(31)
    areas = [1, 2, 3, 0xFFFFFFFF, 0xFFFFFFFE, 0x80000000, 0x80000001, 0x7FFFFFFF, 65535 * 65535]
    areas += [1 << k for k in range(32)] + [(1 << k) - 1 for k in range(2, 32)] + [rng.getrandbits(rng.randint(1, 32)) | 1 for _ in range(2000)]
    for area in areas:
        inverse, n = rm.attr_reciprocal(area)
        moved = area << n
        assert 0 <= n <= 31 and 1 << 31 <= moved < 1 << 32 and 1 << 33 <= inverse < 1 << 34, area
        assert inverse * moved < 1 << 65 <= (inverse + 1) * moved + 1, area
        # A quotient: exact where the area goes into the dividend, 0 for 0.
        for times in (0, 1, -1, 5, -5, (1 << 31) - 1, -(1 << 31), rng.randint(-(1 << 31), 1 << 31)):
            assert rm.attr_quotient(times * area, inverse, n) == times, (area, times)

    seen = {"values": 0, "apart": 0, "far": 0, "level": 0}
    design = recip_study.Design()

    def quotients(verts, head, values):
        """The three, exact and by the reciprocal, from the model's sums."""
        (ax, ay), (bx, by), (cx, cy) = verts
        va, vb, vc = values
        area = (bx - ax) * (cy - ay) - (cx - ax) * (by - ay)
        across = (vb - va) * (cy - ay) - (vc - va) * (by - ay)
        down = (vc - va) * (bx - ax) - (vb - va) * (cx - ax)
        left = area < 0
        if left:
            area, across, down = -area, -across, -down
        along = across * (16 * (rm.signed16(head[rm.P_MAJOR]) - left) + 8 - ax) + down * (16 * head[rm.P_Y] + 8 - ay)
        inverse, n = rm.attr_reciprocal(area)
        return [(setup_study.rdiv(d, area), rm.attr_quotient(d, inverse, n)) for d in (16 * across, 16 * down, along)], (cx - ax) // (cy - ay)

    def check(verts, height, values, half):
        words = [part & 0xFFFF for v in verts for part in v]
        head = rm.edge_setup_words(words, height)
        if head is None:
            return
        got = rm.attr_setup_words(words, head, values, half)
        pairs, step = quotients(verts, head, values)
        fits = all(abs(exact) < 1 << 32 for exact, _ in pairs)
        for exact, ours in pairs:
            if abs(exact) < 1 << 32:
                assert ours in (exact, exact - 1 if exact > 0 else exact + 1 if exact < 0 else 0), (verts, values, exact, ours)
                seen["apart"] += ours != exact
        # The six words are those quotients put together, whatever their size.
        (_, per_px), (_, down), (_, along) = pairs
        assert got == setup_study.six(values[0] + along + (0x8000 if half else 0), down + step * per_px, per_px), (verts, values)
        seen["values"] += 1
        seen["far"] += not fits
        if values[0] == values[1] == values[2]:
            assert got == setup_study.six(values[0] + (0x8000 if half else 0), 0, 0), (verts, values)
            seen["level"] += 1

    # Triangles as a picture has them and extreme ones, with the library's
    # own per-vertex values: the measured arithmetic gives the same words.
    for kind in ("on screen", "extreme"):
        for a, b, c, colors, uvs, height, ws, wrap, mip in setup_study.random_triangles(rng, 1500, kind):
            sent = raster.triangle_words(a, b, c, colors, uvs, height, ws, wrap, mip, fpga_setup=True)
            if sent is None:
                continue
            mode = rm.MODE_SETUP | (rm.MODE_SHADE if colors else 0) | (rm.MODE_TEXTURE if uvs else 0) | (
                rm.MODE_PERSP if uvs and ws else 0) | (rm.MODE_MIP if uvs and mip is not None else 0)
            params, _places = in_the_list(sent, mode)
            head = rm.edge_setup_words(params[:6], height)
            verts = [(rm.signed16(params[i]), rm.signed16(params[i + 1])) for i in (0, 2, 4)]
            major = raster.Edge(verts[0], verts[2])
            top = max(raster.first_row(verts[0][1]), 0)
            x_first = major.at_row(top)[0] - (1 if area2(*verts) < 0 else 0)
            for _place, values, half in rm.vertex_attrs(params, mode):
                check(verts, height, values, half)
                assert rm.attr_setup_words(params[:6], head, values, half) == design.plane(
                    *verts, (list(values), 65536), x_first, top, major.dx // major.dy, 1 if half else 0), (verts, values)

    # Any vertex positions and any words for the attributes.
    ends = [0, 1, 0x7FFFFFFF, 0x80000000, 0xFFFFFFFF]
    for tri, height in corner_cases(rng, 12000):
        verts = sorted(tri, key=lambda v: (v[1], v[0]))
        whole = [rng.choice(ends + [rng.getrandbits(32)] * 5) for _ in range(3)]
        if rng.random() < 0.1:
            whole = [whole[0]] * 3
        for values, half in ((whole, False), ([rm.signed32(value) for value in whole], False), ([(value & 0xFFFF) << 16 for value in whole], True)):
            check(verts, height, values, half)
    assert seen["values"] > 30000 and seen["apart"] > 100 and seen["far"] > 1000 and seen["level"] > 1000, seen


@once
def test_the_list_of_vertices():
    """The list that has the three vertices, their positions and then each
    attribute as it is at them: its length, its count, what the mode register
    keeps, what is not drawn, and the same picture as the list of edge
    parameters and gradients, and as vertices in the vertex buffer drawn by
    their indices."""
    shade, texture, persp, mip = rm.MODE_SHADE, rm.MODE_TEXTURE, rm.MODE_PERSP, rm.MODE_MIP
    assert [rm.list_length(rm.MODE_SETUP | mode) for mode in (0, shade, texture, texture | persp, shade | texture | persp | mip)] == [9, 15, 21, 27, 33]
    # Triangle setup changes a list's last place for depth and colour alone.
    for mode in range(0, 256, 4):
        assert rm.last_word(rm.MODE_SETUP | mode) == (rm.last_word(mode & ~mip) if mode & texture else 30 if mode & shade else 21)
        # The count goes up and stays in the list, whatever the mode is at each word.
        for way in (0, rm.MODE_SETUP):
            for count in range(rm.last_word(mode | way)):
                assert count < rm.next_place(count, mode | way) < rm.PARAMS

    def made(way, width=64, height=48):
        mem = CountingMemory()
        model = rm.RasterModel(mem)
        r = raster.Raster(ModelLink(model), 0, width, height)
        r.send_as(way)
        r.clear_depth()
        return mem, model, r

    # The mode register keeps bit 11.
    (_, plain, _), (mem, model, r) = made("pc_setup"), made("unindexed")
    assert not plain.read(rm.MODE) & rm.MODE_SETUP and model.read(rm.MODE) & rm.MODE_SETUP
    r.send_as("pc_setup")
    assert not model.read(rm.MODE) & rm.MODE_SETUP
    r.send_as("indexed")
    assert model.read(rm.MODE) & rm.MODE_SETUP
    with pytest.raises(ValueError):
        r.send_as("positions")
    model.write(rm.MODE, 0xFFFFFFFF)
    assert model.read(rm.MODE) == rm.MODE_MASK == 0x7FFF

    # The count, in each kind of list.
    tri = ((16, 16, 5), (16 * 30, 16 * 2, 7), (16 * 3, 16 * 40, 9))
    colors, uvs, ws = [(255, 0, 9), (0, 255, 8), (1, 2, 3)], [(0, 0), (8, 0), (0, 8)], [2, 3, 4]
    for more, mode, places in (({}, 0, [19, 20, 21]),
                               ({"colors": colors}, shade, [19, 20, 21, *range(25, 31)]),
                               ({"uvs": uvs}, texture, [19, 20, 21, *range(43, 55)]),
                               ({"uvs": uvs, "mip": 0}, texture | mip, [19, 20, 21, *range(43, 55)]),
                               ({"uvs": uvs, "ws": ws}, texture | persp, [19, 20, 21, *range(43, 61)]),
                               ({"colors": colors, "uvs": uvs, "ws": ws, "mip": 0}, shade | texture | persp | mip, [19, 20, 21, *range(25, 31), *range(43, 61)])):
        words = raster.triangle_words(*tri, **more, fpga_setup=True)
        assert in_the_list(words, rm.MODE_SETUP | mode)[1] == [*range(6), *places], more
        mem.clear()
        model.write(rm.CTRL, rm.CTRL_ZERO | rm.CTRL_CLEAR_DEPTH)
        model.write(rm.MODE, rm.MODE_SETUP | mode | rm.MODE_DEPTH_TEST | rm.MODE_DEPTH_WRITE)
        for place, word in zip([*range(6), *places], words):
            assert model.read(rm.PARAM) == place and not mem
            model.write(rm.PARAM, word)
        assert model.read(rm.PARAM) == 0 and len(mem) > 300 and model.read(rm.TRIANGLES) == 1
        # What the list holds afterwards: the words that the PC's own setup gives.
        today = raster.triangle_words(*tri, **more)
        assert model.params[:4] == today[:4] and model.params[rm.P_Z:rm.P_Z + 6] == today[19:25]
        if "colors" in more:
            assert model.params[rm.P_R:rm.P_R + 18] == today[25:43]
        if "mip" in more:                                                             # the triangle LOD too, to a sixteenth
            assert abs(rm.signed16(model.params[61]) - rm.signed16(today[-1])) <= 1
        if "uvs" in more and "ws" not in more:                                        # (u and v here are whole numbers of texels)
            assert model.params[rm.P_U:rm.P_U + 12] == today[-13:-1] if "mip" in more else model.params[rm.P_U:rm.P_U + 12] == today[-12:]
    assert words[:6] == [16, 16, 16 * 30, 16 * 2, 16 * 3, 16 * 40]                            # (the vertices are in order as given)
    assert words[6:9] == [5, 7, 9] and words[9:15] == [255 << 8, 9, 255, 8, 1 << 8 | 2, 3]

    # Not drawn and not counted: vertices out of order, on one line, between two rows, off the surface.
    mem.clear()
    model.write(rm.MODE, rm.MODE_SETUP)
    words = raster.triangle_words(*tri, fpga_setup=True)
    for verts in ([16, 16 * 9, 16 * 30, 16 * 2, 16 * 3, 16 * 40],                    # the first is below the second
                  [16, 16, 16 * 30, 16 * 20, 16 * 3, 16 * 4],                        # the second is below the third
                  [0, 0, 160, 160, 320, 320],                                        # on one line
                  [0, 9, 300, 10, 100, 23],                                          # no row's centre between
                  [0, -900, 300, -400, 100, -8],                                     # above the surface
                  [0, 16 * 48, 300, 16 * 60, 100, 16 * 70]):                         # below it
        for word in [part & 0xFFFF for part in verts] + words[6:]:
            model.write(rm.PARAM, word)
        assert model.read(rm.PARAM) == 0 and not mem and model.read(rm.TRIANGLES) == 1, verts
    assert model.rejected == 6
    # The height is the surface's when the list is complete: one row more, and the last of these has a row.
    model.write(rm.DST_SIZE, 49 << 16 | 64)
    for word in [0, 16 * 48, 300, 16 * 60, 100, 16 * 70] + words[6:]:
        model.write(rm.PARAM, word)
    assert mem and all(addr // 64 == 48 for addr in mem) and model.read(rm.TRIANGLES) == 2

    # The same picture in all three formats: memory, the order of the writes,
    # depths, counters. Depth, colour, and a texture without perspective
    # whose u and v are what the list can carry (the library rounds them to
    # 1/256 of a texel): there the per-vertex values as sent are the values
    # as given. (In perspective S, T and Q are rounded at the vertices, and
    # a pixel may get another texel than it gets from the PC's own setup: so
    # with `ws` only the pixels, their order and their depths are compared.
    # The other tests of this file say what a pixel must show, and run with
    # this list too.)
    #
    # The same for these 600 triangles, that is. The two formats in which the
    # FPGA does the setup do it with a reciprocal of the area
    # (docs/attribute-reciprocal.md), and a word of theirs can be 1 away
    # from the PC's: about one pixel in a million gets a depth one step
    # away then. No pixel here is such a one. (Between those two formats
    # the picture is the same always.)
    picture = raster.texture_crate(32)
    for in_perspective in (False, True):
        rng = random.Random(31)
        all_formats = [made(way) for way in FORMATS]
        for mem_x, _, r_x in all_formats:
            for n, word in enumerate(raster.texture_words(picture)):
                dict.__setitem__(mem_x, 0x10000 + n, word)
            r_x.texture(0x10000, 32, levels=True)
            r_x.mip(level=1.5)            # (the triangle LOD of the PC and that of the FPGA can be 1/16 of a level apart)
            r_x.dither(True)
        sent = [0] * len(FORMATS)
        for n in range(600):
            tri = random_triangle(rng, 64, 48)
            more = {}
            if rng.random() < 0.6:
                more["colors"] = random_colours(rng)
            if rng.random() < 0.6:
                more["uvs"] = [(rng.uniform(-40, 80), rng.uniform(-40, 80)) for _ in range(3)]
                if in_perspective:
                    more["ws"] = [rng.uniform(1, 9) for _ in range(3)]
            if n % 50 == 0:
                for _, _, r_x in all_formats:
                    r_x.filter(n % 100 == 0)
                    r_x.trilinear(n % 150 == 0)
                    r_x.depth(test=n % 200 != 0)
            color = rng.randrange(65536)
            for i, (_, _, r_x) in enumerate(all_formats):
                before = len(r_x.link.sent)
                r_x.triangle(*tri, color=color, **more)
                sent[i] += len(r_x.link.sent) - before
        (mem_a, model_a, _) = all_formats[0]
        for mem_x, model_x, _ in all_formats[1:]:
            assert model_x.depth == model_a.depth and model_x.counters == model_a.counters
            if in_perspective:
                assert [addr for addr, _word in mem_x.log] == [addr for addr, _word in mem_a.log]
            else:
                assert mem_x == mem_a and mem_x.log == mem_a.log
        # (Indexed triangles with nothing shared are a few words more than the list of vertices: the three indices.)
        assert len(mem_a.log) > 20000 and model_a.counters[rm.TRIANGLES] > 400 and sent[0] > sent[2] > sent[1]


@once
def test_mode_bit_11_alone_is_triangle_setup():
    """What version 2 of the registers changed: bit 11 turns on all of the
    triangle setup, and bit 12 has nothing to do with it: a design without
    vertex alpha does not keep it, and it does nothing, with bit 11 or
    without."""
    assert (rm.MODE_SETUP, raster.MODE_SETUP, raster.VERSION, rm.VERSION) == (2048, 2048, 2, 2)
    tri = ((16, 16, 5), (16 * 30, 16 * 2, 7), (16 * 3, 16 * 40, 9))
    colors = [(255, 0, 9), (0, 255, 8), (1, 2, 3)]
    drawn = {}
    for bits in (0, 4096, 2048, 2048 | 4096):
        mem = CountingMemory()
        model = rm.RasterModel(mem, vertex_alpha=False)
        model.write(rm.MODE, bits | rm.MODE_SHADE)
        assert model.read(rm.MODE) == bits & 2048 | rm.MODE_SHADE
        for word in raster.triangle_words(*tri, colors=colors, fpga_setup=bool(bits & 2048)):
            model.write(rm.PARAM, word)
        assert model.read(rm.PARAM) == 0 and model.read(rm.TRIANGLES) == 1 and len(mem.log) > 300
        drawn[bits] = mem.log
    assert drawn[0] == drawn[4096] == drawn[2048] == drawn[2048 | 4096]

    for way, bits in (("pc_setup", 0), ("unindexed", 2048), ("indexed", 2048)):
        r = raster.Raster(ModelLink(rm.RasterModel(CountingMemory())), 0, 64, 48)
        r.send_as(way)
        del r.link.sent[:]
        r.dither()
        r.triangle((2, 2, 1), (38, 2, 1), (2, 28, 1), colors=colors)
        r.triangle((2, 2, 1), (38, 2, 1), (2, 28, 1), color=9)
        modes = [value for addr, value in r.link.sent if addr == rm.MODE]
        assert len(modes) >= 3 and all(mode & (2048 | 4096) == bits for mode in modes), (way, modes)

    # A new Raster asks the design, unless it is told.
    for fmt, want in ((None, "indexed"), ("pc_setup", "pc_setup"), ("unindexed", "unindexed")):
        model = rm.RasterModel(CountingMemory())
        r = raster.Raster(ModelLink(model), 0, 64, 48, fmt)
        assert r.indexed == (want == "indexed") and bool(model.read(rm.MODE) & rm.MODE_SETUP) == (want != "pc_setup")
        r.triangle((2, 2, 1), (38, 2, 1), (2, 28, 1), color=9)
        assert model.read(rm.TRIANGLES) == 1 and any(addr == rm.INDEX for addr, _ in r.link.sent) == (want == "indexed")
    with pytest.raises(ValueError):
        raster.Raster(ModelLink(rm.RasterModel(CountingMemory())), fmt="gradients")

    # A design of another version, or one from before the register: refused, with nothing sent, unless told what to send.
    class Having(ModelLink):
        def __init__(self, caps):
            super().__init__(rm.RasterModel({}))
            self.caps = caps

        def read(self, addr):
            return self.caps if addr == raster.RAST_CAPS else super().read(addr)

    for caps in (0, 0x010003FF, 0x030003FF):
        with pytest.raises(RuntimeError, match=f"version {caps >> 24} "):
            raster.format_of(Having(caps))
        with pytest.raises(RuntimeError):
            raster.Raster(Having(caps), 0, 64, 48)
        assert raster.wrong_version(raster.capabilities(Having(caps)))
        raster.Raster(Having(caps), 0, 64, 48, fmt="unindexed")
    assert raster.format_of(Having(0x020003FF)) == "indexed" and raster.format_of(Having(0x020003FB)) == "unindexed"


def thinner_than_a_pixel(a, b, c):
    """A triangle's height over its longest side is under one pixel."""
    area2 = abs((b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1]))
    longest = max((q[0] - p[0]) ** 2 + (q[1] - p[1]) ** 2 for p, q in ((a, b), (b, c), (c, a)))
    return area2 * area2 < SUB * SUB * longest


@once
def test_setup_keeps_to_the_rule_of_precision():
    """The rule (sw/host/raster.py, "How precise"): the edges' words are
    exact, always; an interpolant's words are within 1 in the last bit of
    the exact ones; for a triangle thinner than a pixel nothing is promised
    about the interpolants. Exact is the arithmetic in whole numbers of
    any size (sim/models/setup_study.py, class Whole; until 2026-12-20 the
    library did it so itself, in fractions).

    The library does better than the rule today: the same words for every
    triangle here, the thin ones too. So that a change for the worse within
    the rule does not pass unseen, 1 triangle in 1000 may differ at all."""
    import setup_study      # also its random triangles: each with depth, colours, a texture in perspective, mip levels

    seen = {"held to the rule": 0, "thin": 0, "differ": 0}

    def check(*args, **more):
        got, exact = raster.triangle_words(*args, **more), setup_study.exact_words(*args, **more)
        if got is None or exact is None:        # no pixels: both must say so
            assert got is None and exact is None, f"{args} {more}"
            return
        assert got[:19] == exact[:19], f"the edges differ: {args} {more}"
        assert len(got) == len(exact) and all(0 <= word <= 0xFFFF for word in got)
        if thinner_than_a_pixel(*args[:3]):
            seen["thin"] += 1
            return
        seen["held to the rule"] += 1
        stepped = (len(exact) - 19) // 6
        for i in range(19, 19 + 6 * stepped, 2):
            apart = (setup_study.signed(got[i], got[i + 1]) - setup_study.signed(exact[i], exact[i + 1]) + (1 << 31)) % (1 << 32) - (1 << 31)
            assert abs(apart) <= 1, f"word {i} is {apart} from the exact one: {args} {more}"
        if len(exact) > 19 + 6 * stepped:
            assert abs(got[-1] - exact[-1]) <= 1, f"the triangle LOD: {args} {more}"      # sixteenths of a level
        seen["differ"] += got != exact

    rng = random.Random(11)
    for kind in ("on screen", "extreme"):       # extreme: huge, slivers, smaller than a pixel, nearly flat, w up to 4096 times apart
        for args in setup_study.random_triangles(rng, 3000, kind):
            check(*args)
    # Without shading, texture or perspective, and with each alone.
    for n in range(2000):
        tri = [(rng.randint(-40 * SUB, 360 * SUB), rng.randint(-40 * SUB, 280 * SUB), rng.randrange(65536)) for _ in range(3)]
        uvs = [(rng.randint(-50000, 50000) / 256, rng.randint(-50000, 50000) / 256) for _ in range(3)]
        for more in ({}, {"colors": random_colours(rng)}, {"uvs": uvs}, {"uvs": uvs, "mip": 0}, {"uvs": uvs, "mip": 1}):
            check(*tri, height=240, **more)
    assert seen["held to the rule"] > 10000 and seen["thin"] > 1000, seen      # the test did see both kinds
    assert 1000 * seen["differ"] <= seen["held to the rule"], seen

    # A texture that does not move across the triangle: one texel all over.
    # Its gradients are 0; in floating point, in perspective, something is
    # left over, and the library must not take the triangle LOD from that.
    tri = [(3 * SUB, 2 * SUB, 100), (200 * SUB, 40 * SUB, 200), (60 * SUB, 180 * SUB, 300)]
    for ws in (None, [1.0, 2.7, 13.1]):
        for place in ((5, 9), (0.33203125, 47.125)):
            words = raster.triangle_words(*tri, uvs=[place] * 3, ws=ws, mip=0)
            assert words[-1] == 0x8000 and words == setup_study.exact_words(*tri, uvs=[place] * 3, ws=ws, mip=0)


# ---- textures ------------------------------------------------------------------
TEX_AT = 0x200000     # where the tests keep a texture in the memory


def where_in(width, height, u, v):
    """Where texel u, v of a width x height picture is kept, said another
    way than the model says it: the picture is a row of squares if it is
    wider than high (a column, if higher than wide), one square after the
    other and each in Morton order."""
    side = min(width, height)
    return (u // side + v // side) * side * side + rm.morton(u % side, v % side)


def put_texture(mem, texels, base=TEX_AT):
    """Put a texture's words into the memory, where the rasteriser looks
    for them, without the memory counting them as drawing. `texels` is a
    list of rows."""
    for v, row in enumerate(texels):
        for u, word in enumerate(row):
            dict.__setitem__(mem, base + where_in(len(row), len(texels), u, v), word)


def both(size):
    """A size's width and height: one number is a square."""
    return (size, size) if isinstance(size, int) else size


def random_texture(rng, size):
    width, height = both(size)
    return [[rng.getrandbits(16) for _ in range(width)] for _ in range(height)]


def parts(word):
    """A 16-bit colour's red, green, blue as 8 bits each, as the model says:
    the upper bits repeated below."""
    r, g, b = word >> 11, (word >> 5) & 0x3F, word & 0x1F
    return r << 3 | r >> 2, g << 2 | g >> 4, b << 3 | b >> 2


def stored(red, green, blue):
    return (red >> 3) << 11 | (green >> 2) << 5 | (blue >> 3)


def quad(r, x0, y0, x1, y1, u0, v0, u1, v1, w=None, **more):
    """A rectangle of two triangles, with the texture's u0, v0 at its upper
    left corner and u1, v1 at its lower right. `w`: drawn with perspective,
    every vertex that far from the eye (which must change nothing: it is a
    rectangle facing the viewer)."""
    if w is not None:
        more["ws"] = [w] * 3
    r.triangle((x0, y0, 0), (x1, y0, 0), (x0, y1, 0), uvs=[(u0, v0), (u1, v0), (u0, v1)], **more)
    r.triangle((x1, y0, 0), (x1, y1, 0), (x0, y1, 0), uvs=[(u1, v0), (u1, v1), (u0, v1)], **more)


# Distances from the eye for the tests that say exactly what must come out:
# none (no perspective), and a few that all vertices share.
FACING = [None, 1, 3, 0.37, 1000]


def test_texture_pixel_for_texel():
    """A texture drawn at its own size: every pixel is its texel, filtered or
    not (a pixel's centre is then a texel's centre, and the bilinear weights
    are all on that one texel)."""
    rng = random.Random(1)
    for size in (1, 2, 4, 16, 64):
        texels = random_texture(rng, size)
        for filtered in (False, True):
            for w in FACING:
                mem, model, link, r = setup(size, size)
                put_texture(mem, texels)
                r.depth(test=False, write=False)
                r.texture(TEX_AT, size, filter=filtered)
                assert link.read(raster.RAST_TEX_SIZE) == (size.bit_length() - 1) * 0x11
                assert link.read(raster.RAST_TEX_BASE) == TEX_AT
                quad(r, 0, 0, size, size, 0, 0, size, size, w=w)
                assert sorted(mem.log) == [(y * size + x, texels[y][x]) for y in range(size) for x in range(size)]


def test_texture_repeats():
    """Beyond its sides the texture starts again, in all four directions; and
    with filtering the texels at its sides mix with those of the other side."""
    rng = random.Random(2)
    for size in (1, 2, 8):
        texels = random_texture(rng, size)
        width = 5 * size
        for w in FACING:
            mem, model, link, r = setup(width, width)
            put_texture(mem, texels)
            r.depth(test=False, write=False)
            r.texture(TEX_AT, size)
            quad(r, 0, 0, width, width, -2 * size, -3 * size, 3 * size, 2 * size, w=w)
            assert len(mem.log) == width * width
            for at, value in mem.log:
                assert value == texels[(at // width) % size][(at % width) % size]

    # At twice the size, a pixel's centre is a quarter of a texel from its
    # texel's centre, to one side: it is 3/4 that texel and 1/4 the neighbour
    # on that side, and the same up or down. For the first column the
    # neighbour is the texture's last column.
    size, texels = 4, random_texture(rng, 4)
    for w in FACING:
        mem, model, link, r = setup(2 * size, 2 * size)
        put_texture(mem, texels)
        r.depth(test=False, write=False)
        r.texture(TEX_AT, size, filter=True)
        quad(r, 0, 0, 2 * size, 2 * size, 0, 0, size, size, w=w)
        assert len(mem.log) == 4 * size * size
        for at, value in mem.log:
            x, y = at % (2 * size), at // (2 * size)
            near_x, near_y = x // 2, y // 2
            far_x, far_y = (near_x + (1 if x % 2 else -1)) % size, (near_y + (1 if y % 2 else -1)) % size
            mix = [(9 * a + 3 * b + 3 * c + d + 8) // 16 for a, b, c, d in zip(
                parts(texels[near_y][near_x]), parts(texels[near_y][far_x]),
                parts(texels[far_y][near_x]), parts(texels[far_y][far_x]))]
            assert value == stored(*mix), f"pixel {x}, {y}"


def test_texture_enlarged():
    """Four, then eight pixels to a texel. Without filtering: blocks of
    pixels. With it: bilinear filtering, the weighted mean of the four texels
    around, by the distances of the pixel's centre from theirs. At eight to
    a texel those distances are odd sixteenths of a texel, which is as fine
    as the weights go."""
    rng = random.Random(3)
    size = 8
    texels = random_texture(rng, size)
    for scale, w in ((4, None), (8, None), (4, 7), (8, 0.37)):
        width = size * scale
        mem, model, link, r = setup(width, width)
        put_texture(mem, texels)
        r.depth(test=False, write=False)
        r.texture(TEX_AT, size)
        for filtered in (True, False, True):       # on, off again, on again
            r.filter(filtered)
            mem.log.clear()
            quad(r, 0, 0, width, width, 0, 0, size, size, w=w)
            assert len(mem.log) == width * width
            for at, value in mem.log:
                x, y = at % width, at // width
                if not filtered:
                    assert value == texels[y // scale][x // scale]
                    continue
                # The pixel's centre, in parts of a texel from the centre of
                # texel (0, 0); there are `whole` parts to a texel.
                whole = 2 * scale
                cx, cy = (2 * x + 1) - scale, (2 * y + 1) - scale
                x0, y0, fx, fy = cx // whole, cy // whole, cx % whole, cy % whole
                verts = [parts(texels[(y0 + dy) % size][(x0 + dx) % size]) for dy in (0, 1) for dx in (0, 1)]
                weights = [(whole - fx) * (whole - fy), fx * (whole - fy), (whole - fx) * fy, fx * fy]
                mix = [(sum(w * vert[part] for w, vert in zip(weights, verts)) + whole * whole // 2)
                       // (whole * whole) for part in range(3)]
                assert value == stored(*mix), f"scale {scale}, pixel {x}, {y}"


def smooth_texture(size):
    """A texture without sharp steps, also across its sides."""
    wave = lambda at, phase: 0.5 + 0.45 * math.sin(2 * math.pi * (at / size + phase))  # noqa: E731
    return [[stored(int(255 * wave(x, 0)), int(255 * wave(y, 0.25)), int(255 * wave(x + y, 0.5)))
             for x in range(size)] for y in range(size)]


def test_texture_follows_the_plane():
    """Any triangle, any u and v at its vertices. Without filtering, a pixel
    whose exact u, v are not close to a texel's border has that texel. With
    filtering on a smooth texture, it is close to exact bilinear filtering."""
    rng = random.Random(4)
    width, height, size = 40, 30, 32
    texels = smooth_texture(size)
    checked = 0
    for n in range(200):
        filtered = bool(n % 2)
        mem, model, link, r = setup(width, height)
        put_texture(mem, texels)
        r.depth(test=False, write=False)
        r.texture(TEX_AT, size, filter=filtered)
        tri = random_triangle(rng, width, height)
        uvs = [(rng.randint(-80, 80), rng.randint(-80, 80)) for _ in range(3)]
        r.triangle(*tri, uvs=uvs)
        a, b, c = (sub(v) for v in tri)
        for at, value in mem.log:
            u, v = (plane_at(a, b, c, [uv[k] for uv in uvs], at % width, at // width) for k in (0, 1))
            if not filtered:
                if min(u % 1, -u % 1, v % 1, -v % 1) > Fraction(1, 8):
                    assert value == texels[math.floor(v) % size][math.floor(u) % size], f"triangle {n} {tri} {uvs}"
                    checked += 1
                continue
            u, v = u - Fraction(1, 2), v - Fraction(1, 2)
            x0, y0, fx, fy = math.floor(u), math.floor(v), u % 1, v % 1
            verts = [parts(texels[(y0 + dy) % size][(x0 + dx) % size]) for dy in (0, 1) for dx in (0, 1)]
            weights = [(1 - fx) * (1 - fy), fx * (1 - fy), (1 - fx) * fy, fx * fy]
            for part, shift in enumerate((3, 2, 3)):
                exact = sum(w * vert[part] for w, vert in zip(weights, verts))
                spread = max(vert[part] for vert in verts) - min(vert[part] for vert in verts)
                got = [value >> 11, (value >> 5) & 0x3F, value & 0x1F][part]
                # A fraction cut to sixteenths, and u, v a little off: a fifth of the way at most.
                low, high = exact - spread / 5 - 1, exact + spread / 5 + 1
                assert math.floor(low) >> shift <= got <= math.floor(high) >> shift, f"triangle {n} {tri} {uvs}"
            checked += 1
    assert checked > 20000


# ---- perspective -----------------------------------------------------------------
def exact_sixteenths(s, q):
    """16 * 4096 * S / Q: u in sixteenths of a texel, as a fraction."""
    return Fraction(65536 * s, q)


def test_division_by_one_changes_nothing():
    """Without perspective Q is 2**28, and u is S's bits 23..12 as it always
    was, whatever S's other bits are."""
    rng = random.Random(1)
    for n in range(20000):
        s, t = rng.getrandbits(32), rng.getrandbits(32)
        assert [part & 0xFFF for part in rm.perspective(s, t, rm.Q_ONE)] == [(s >> 12) & 0xFFF, (t >> 12) & 0xFFF]
    # And for any Q that is a power of two the division is exact.
    for bit in range(32):
        for n in range(500):
            s = rng.randint(-(1 << 31), (1 << 31) - 1)
            want = math.floor(exact_sixteenths(s, 1 << bit))
            if abs(want) < 1 << 16:              # u fits: below 4096 texels, and then all 20 bits are right
                assert rm.perspective(s, -s, 1 << bit) == [want, math.floor(exact_sixteenths(-s, 1 << bit))]


def test_reciprocal():
    """All 32768 of them: r * d + remainder = 2**31, the remainder below d."""
    for mantissa in range(1 << 15):
        d = 0x8000 | mantissa
        r = rm.reciprocal(mantissa)
        assert 0 <= (1 << 31) - r * d < d and 32768 <= r <= 65536
    assert rm.reciprocal(0) == 65536 and rm.reciprocal(1) == 65534 and rm.reciprocal(0x7FFF) == 32768


def test_division_is_close():
    """Any Q, and any S for which u fits: the result is the exact quotient,
    rounded down to a sixteenth, less up to one sixteenth more, give or take
    one part in 32768 of itself."""
    rng = random.Random(2)
    lowest, highest, largest = 0, 0, 0
    for n in range(100000):
        q = rng.getrandbits(rng.randint(1, 32)) or 1
        if rng.random() < 0.1:
            q = rng.choice([1, 2, 3, 0xFFFFFFFF, 0x80000000, 0x7FFFFFFF, 0x8000FFFF, 0xFFFF0000, 0x80010000])
        limit = min((q << 16) // 65536, (1 << 31) - 1)        # |S| for which |u| stays below 4096 texels
        s = rng.choice([rng.randint(-limit, limit), rng.randint(-limit, limit) >> rng.randint(0, 20), limit, -limit])
        exact = exact_sixteenths(s, q)
        got = rm.perspective(s, 0, q)[0]
        error = got - math.floor(exact)          # all 20 bits of it: the sign and the texels above 256 as well
        error += math.floor(exact) - exact
        slack = abs(exact) / 32768
        assert -2 - slack < error <= slack, f"S {s}, Q {q}: {got}, exactly {float(exact)}"
        lowest, highest, largest = min(lowest, error + slack), max(highest, error - slack), max(largest, abs(exact))
    assert lowest < Fraction(-3, 2) and highest > Fraction(-1, 10) and largest > 60000    # the test did reach the ends
    # A Q of 0 is taken as 1.
    assert rm.perspective(5, -5, 0) == rm.perspective(5, -5, 1)


def surface_at(a, b, c, values, ws, px, py):
    """The exact value at a pixel's centre of something given at the three
    vertices of a flat triangle in space, seen in perspective: value / w and
    1 / w lie on planes across the screen, and the value is their quotient."""
    over_w = plane_at(a, b, c, [Fraction(value) / Fraction(w) for value, w in zip(values, ws)], px, py)
    return over_w / plane_at(a, b, c, [1 / Fraction(w) for w in ws], px, py)


def test_perspective_far_end_is_squeezed():
    """A rectangle on the screen that is a floor seen from above its near
    end: the top edge twice as far from the eye as the bottom edge, the
    texture's top row at the top. Halfway down the screen is then not
    halfway down the texture but two thirds: v = 2f / (1 + f) of the
    texture at f of the way down. Every row shows one row of the texture,
    across both triangles. Without perspective it is the plain f."""
    size, width, height = 64, 16, 48
    texels = [[row] * size for row in range(size)]       # a texel's value is its row
    for ws in ((2, 2, 1, 1), None):
        mem, model, link, r = setup(width, height)
        put_texture(mem, texels)
        r.depth(test=False, write=False)
        r.texture(TEX_AT, size)
        verts = [(0, 0, 0), (width, 0, 0), (0, height, 0), (width, height, 0)]
        uvs = [(0, 0), (size, 0), (0, size), (size, size)]
        for i, j, k in ((0, 1, 2), (1, 3, 2)):
            more = {"ws": [ws[i], ws[j], ws[k]]} if ws else {}
            r.triangle(verts[i], verts[j], verts[k], uvs=[uvs[i], uvs[j], uvs[k]], **more)
        assert len(mem.log) == width * height
        checked = 0
        for y in range(height):
            f = Fraction(2 * y + 1, 2 * height)
            v = size * (2 * f / (1 + f) if ws else f)
            row = {mem[y * width + x] for x in range(width)}
            if min(v % 1, -v % 1) > Fraction(1, 8):
                assert row == {math.floor(v)}, f"row {y}"
                checked += 1
            assert len(row) == 1 or not ws
        assert checked > height // 2
        if ws:
            assert mem[(height // 2) * width] == 43      # two thirds of 64, and not 32


def test_perspective_follows_the_surface():
    """Any triangle, any u and v and any distance at its vertices. Without
    filtering, a pixel whose exact u, v are not close to a texel's border
    has that texel; with filtering on a smooth texture, it is close to exact
    bilinear filtering. The texture repeats, and u and v are sometimes far
    from 0."""
    rng = random.Random(8)
    width, height, size = 40, 30, 32
    texels = smooth_texture(size)
    checked = 0
    for n in range(300):
        filtered = bool(n % 2)
        mem, model, link, r = setup(width, height)
        put_texture(mem, texels)
        r.depth(test=False, write=False)
        r.texture(TEX_AT, size, filter=filtered)
        tri = random_triangle(rng, width, height)
        spread, off = rng.choice([20, 80, 300]), rng.choice([0, 0, 1000, -3000])
        uvs = [(off + rng.randint(-spread, spread), rng.randint(-spread, spread) - off) for _ in range(3)]
        far, unit = rng.choice([1.5, 4, 30, 500]), rng.choice([0.01, 1, 77])     # the unit must not matter
        ws = [unit * rng.uniform(1, far) for _ in range(3)]
        if rng.random() < 0.15:
            ws = [ws[0]] * 3
        r.triangle(*tri, uvs=uvs, ws=ws)
        a, b, c = (sub(v) for v in tri)
        for at, value in mem.log:
            u, v = (surface_at(a, b, c, [uv[k] for uv in uvs], ws, at % width, at // width) for k in (0, 1))
            if not filtered:
                if min(u % 1, -u % 1, v % 1, -v % 1) > Fraction(1, 8):
                    assert value == texels[math.floor(v) % size][math.floor(u) % size], f"triangle {n} {tri} {uvs} {ws}"
                    checked += 1
                continue
            u, v = u - Fraction(1, 2), v - Fraction(1, 2)
            x0, y0, fx, fy = math.floor(u), math.floor(v), u % 1, v % 1
            verts = [parts(texels[(y0 + dy) % size][(x0 + dx) % size]) for dy in (0, 1) for dx in (0, 1)]
            weights = [(1 - fx) * (1 - fy), fx * (1 - fy), (1 - fx) * fy, fx * fy]
            for part, shift in enumerate((3, 2, 3)):
                exact = sum(w * vert[part] for w, vert in zip(weights, verts))
                spread_ = max(vert[part] for vert in verts) - min(vert[part] for vert in verts)
                got = [value >> 11, (value >> 5) & 0x3F, value & 0x1F][part]
                # Fractions cut to sixteenths, and u, v a little off: a fifth of the way at most.
                low, high = exact - spread_ / 5 - 1, exact + spread_ / 5 + 1
                assert math.floor(low) >> shift <= got <= math.floor(high) >> shift, f"triangle {n} {tri} {uvs} {ws}"
            checked += 1
    assert checked > 20000


def test_perspective_limits():
    """What the library refuses, and that what it accepts fits the words."""
    words = lambda **more: raster.triangle_words((0, 0, 0), (160, 0, 0), (0, 160, 0), **more)  # noqa: E731
    uvs = [(0, 0), (8, 0), (0, 8)]
    import pytest
    for ws, why in (([1, 0, 1], "above 0"), ([1, -2, 1], "above 0"), ([1, 1, 5000], "too far apart")):
        with pytest.raises(ValueError, match=why):
            words(uvs=uvs, ws=ws)
    with pytest.raises(ValueError):
        words(uvs=[(0, 0), (5000, 0), (0, 8)], ws=[1, 1, 1])
    # Far from 0 but close together is fine if the texture's size is known: moved by a whole number of textures.
    assert raster.around_zero([1000, 1010, 990], 64) == [-24, -14, -34]
    assert raster.around_zero([Fraction(-7, 2), 100, 20], 16) == [Fraction(-103, 2), 52, -28]
    assert words(uvs=[(8000, -8000), (8010, -8000), (8000, -7990)], ws=[1, 2, 3], wrap=64) is not None
    with pytest.raises(ValueError):
        words(uvs=[(8000, -8000), (8010, -8000), (8000, -7990)], ws=[1, 2, 3])
    # The nearest vertex's Q is 2**31, the others' smaller in proportion.
    s, t, q = raster.perspective_values([(4, 8), (0, 0), (-16, 2)], [3, 1.5, 12])
    assert [value * 65536 for value in q] == [1 << 30, 1 << 31, 1 << 28]
    assert [value * 65536 for value in s] == [1 << 20, 0, -(1 << 20)] and t[2] * 65536 == 1 << 17
    rng = random.Random(9)
    for n in range(500):
        limit = raster.MAX_COORD
        tri = [(rng.randint(-limit, limit), rng.randint(-limit, limit), 0) for _ in range(3)]
        ws = [rng.choice([1, raster.MAX_W_RATIO, rng.uniform(1, raster.MAX_W_RATIO)]) for _ in range(3)]
        uvs = [(rng.choice([-2048, 2048, rng.randint(-2048 * 256, 2048 * 256) / Fraction(256)]),
                Fraction(rng.randint(-2048 * 256, 2048 * 256), 256)) for _ in range(3)]
        got = raster.triangle_words(*tri, uvs=uvs, ws=ws)
        assert got is None or (len(got) == 43 and all(0 <= word <= 0xFFFF for word in got))


def test_texture_times_colour():
    """The texture is multiplied by the triangle's colour, part by part:
    255 leaves it as it is, 0 makes it black, 127 halves it."""
    rng = random.Random(5)
    size = 8
    texels = random_texture(rng, size)
    for level in (255, 0, 127, 128, 1, 200):
        for shaded in (False, True):
            mem, model, link, r = setup(size, size)
            put_texture(mem, texels)
            r.depth(test=False, write=False)
            r.texture(TEX_AT, size)
            colour = (level, 255 - level, level)
            if shaded:
                quad(r, 0, 0, size, size, 0, 0, size, size, colors=[colour] * 3)
            elif level in (255, 0):     # the colours that 16 bits can say exactly
                quad(r, 0, 0, size, size, 0, 0, size, size, color=stored(*colour))
            else:
                continue
            for at, value in mem.log:
                texel = parts(texels[at // size][at % size])
                assert value == stored(*((t * (c + 1)) >> 8 for t, c in zip(texel, colour)))
    # Light that changes across the triangle: darker towards the black vertex.
    mem, model, link, r = setup(size, size)
    put_texture(mem, [[0xFFFF] * size] * size)
    r.depth(test=False, write=False)
    r.texture(TEX_AT, size)
    r.triangle((0, 0, 0), (size, 0, 0), (0, size, 0), uvs=[(0, 0), (size, 0), (0, size)],
               colors=[(0, 0, 0), (255, 255, 255), (255, 255, 255)])
    assert mem[0] < mem[size - 2] and len({value for _at, value in mem.log}) >= 6


def test_texture_in_the_memory():
    """A texture is read from the memory as it is when a pixel is drawn;
    another address is another texture; the lowest six bits of the address
    are not kept; a picture drawn by the rasteriser itself is a texture
    like any other, read in Morton order, as textures are stored; and a
    size above the largest is taken as the largest."""
    rng = random.Random(6)
    mem, model, link, r = setup(8, 8, tex_bits=5)
    r.depth(test=False, write=False)
    first, second = random_texture(rng, 8), random_texture(rng, 4)
    put_texture(mem, first)
    r.texture(TEX_AT, 8)
    quad(r, 0, 0, 8, 8, 0, 0, 8, 8)
    assert [mem[at] for at in range(64)] == sum(first, [])
    put_texture(mem, [[0x0F0F] * 8] * 8)                  # the memory changes, and so does what is drawn
    quad(r, 0, 0, 8, 8, 0, 0, 8, 8)
    assert [mem[at] for at in range(64)] == [0x0F0F] * 64

    put_texture(mem, second, TEX_AT + 512)
    r.texture(TEX_AT + 512, 4)
    quad(r, 0, 0, 8, 8, 0, 0, 8, 8)
    assert [mem[at] for at in range(64)] == [second[y % 4][x % 4] for y in range(8) for x in range(8)]
    link.write(raster.RAST_TEX_BASE, TEX_AT + 512 + 63)
    assert link.read(raster.RAST_TEX_BASE) == TEX_AT + 512
    import pytest
    with pytest.raises(ValueError):
        r.texture(TEX_AT + 32, 4)

    # A picture drawn at address 1024, used as a texture: its pixel number
    # m (row after row) is the texel whose place in Morton order is m.
    r.target(1024, 4, 4)
    r.triangle((0, 0, 0), (4, 0, 0), (0, 4, 0), color=0x1234)
    r.triangle((4, 0, 0), (4, 4, 0), (0, 4, 0), color=0x4321)
    r.target(0, 8, 8)
    r.texture(1024, 4)
    quad(r, 0, 0, 8, 8, 0, 0, 4, 4)
    drawn = lambda m: 0x1234 if m % 4 + m // 4 < 3 else 0x4321   # noqa: E731
    assert [mem[at] for at in range(64)] == [drawn(rm.morton(x // 2, y // 2)) for y in range(8) for x in range(8)]

    # This model's largest texture is 32 x 32.
    r.texture(TEX_AT, 64)
    assert link.read(raster.RAST_TEX_SIZE) == 0x55
    link.write(raster.RAST_TEX_SIZE, 0xFFFFE0FF)        # (all but "has mip levels", the texel format and the clamping)
    assert link.read(raster.RAST_TEX_SIZE) == 0x55
    link.write(raster.RAST_TEX_SIZE, 0x1F3)
    assert link.read(raster.RAST_TEX_SIZE) == 0x153
    link.write(raster.RAST_TEX_SIZE, 0x2E)
    assert link.read(raster.RAST_TEX_SIZE) == 0x25


# ---- mip levels ----------------------------------------------------------------
def test_clamped_texture():
    """A texture whose coordinates are clamped is there once: beyond its
    edges every pixel has the texel of the nearest edge. u and v each have
    their own bit; with perspective it is the same; and the library does
    not move a clamped coordinate by whole textures."""
    rng = random.Random(61)
    edge = lambda at, size: min(max(at, 0), size - 1)  # noqa: E731
    for size in (8, (16, 4), (2, 8), 1):
        width, height = both(size)
        texels = random_texture(rng, size)
        for w in FACING:
            for clamp_u, clamp_v in ((True, True), (True, False), (False, True), (False, False)):
                mem, model, link, r = setup(24, 24)
                r.depth(test=False, write=False)
                put_texture(mem, texels)
                r.texture(TEX_AT, size, clamp=(clamp_u, clamp_v))
                assert link.read(raster.RAST_TEX_SIZE) >> 11 == clamp_u | clamp_v << 1
                # The picture's texel 0, 0 at pixel 5, 7: one pixel a texel.
                quad(r, 0, 0, 24, 24, -5, -7, 19, 17, w=w)
                want = [texels[edge(y - 7, height) if clamp_v else (y - 7) % height]
                              [edge(x - 5, width) if clamp_u else (x - 5) % width] for y in range(24) for x in range(24)]
                assert [mem[at] for at in range(24 * 24)] == want, (size, w, clamp_u, clamp_v)

    # Far from 0: clamped, it is the edge's texel; not clamped, the texture
    # repeats there as anywhere (and the library may move it to 0).
    texels = random_texture(rng, 8)
    for w in FACING:
        for u0, column in ((1000, 7), (-1000, 0), (2040, 7), (-2040, 0)):
            mem, model, link, r = setup(8, 8)
            r.depth(test=False, write=False)
            put_texture(mem, texels)
            r.texture(TEX_AT, 8, clamp=(True, False))
            quad(r, 0, 0, 8, 8, u0, 16, u0 + 8, 24, w=w)
            assert [mem[at] for at in range(64)] == [texels[y][column] for y in range(8) for x in range(8)], (w, u0)
            r.texture(TEX_AT, 8)
            quad(r, 0, 0, 8, 8, u0, 16, u0 + 8, 24, w=w)
            assert [mem[at] for at in range(64)] == sum(texels, []), (w, u0)
    import pytest
    r.texture(TEX_AT, 8, clamp=(False, True))
    quad(r, 0, 0, 8, 8, 3000, 16, 3008, 24)             # u is not clamped: anywhere
    with pytest.raises(ValueError):
        quad(r, 0, 0, 8, 8, 16, 3000, 24, 3008)


def test_clamped_texture_filtered():
    """Bilinear filtering of a clamped texture: within half a texel of an
    edge a pixel is that edge's texel alone, where a repeating texture
    mixes in the opposite edge's; everywhere else the two are the same."""
    rng = random.Random(62)
    for size in (4, 8, (16, 4)):
        width, height = both(size)
        # Left column black, right column white, random between: at the
        # edges a mix with the opposite side cannot be missed.
        texels = [[0] + [rng.getrandbits(16) for _ in range(width - 2)] + [0xFFFF] for _ in range(height)]
        pictures = {}
        for clamp in (False, True):
            for w in FACING:
                mem, model, link, r = setup(4 * width, height)
                r.depth(test=False, write=False)
                put_texture(mem, texels)
                r.texture(TEX_AT, size, filter=True, clamp=(clamp, False))
                quad(r, 0, 0, 4 * width, height, 0, 0, width, height, w=w)        # four pixels a texel across
                picture = [[mem[y * 4 * width + x] for x in range(4 * width)] for y in range(height)]
                assert pictures.setdefault(clamp, picture) == picture, (size, w)
        wrapped, clamped = pictures[False], pictures[True]
        for y in range(height):
            # The first two pixels are left of texel 0's centre, the last two right of the last texel's.
            assert clamped[y][:2] == [0, 0] and clamped[y][-2:] == [0xFFFF, 0xFFFF]
            assert all(0 < word for word in wrapped[y][:2]) and all(word < 0xFFFF for word in wrapped[y][-2:])
            assert clamped[y][2:-2] == wrapped[y][2:-2]

    # With mip levels the edge is each level's own: the texture drawn at
    # half its size, from level 1.
    levels = random_levels(rng, 8)
    for filtered in (False, True):
        mem, model, link, r = setup(12, 12)
        r.depth(test=False, write=False)
        put_levels(mem, levels)
        r.texture(TEX_AT, 8, filter=filtered, levels=True, clamp=True)
        r.mip(True)
        quad(r, 0, 0, 12, 12, -8, -8, 16, 16)       # level 1's texel 0, 0 at pixel 4, 4
        near = lambda at: min(max(at - 4, 0), 3)  # noqa: E731
        assert [mem[at] for at in range(144)] == [levels[1][near(y)][near(x)] for y in range(12) for x in range(12)]


def test_scissor():
    """The scissor rectangle: what is drawn inside it is what is drawn
    without it, and nothing is drawn outside; it is cut off at the
    surface's sides; pixels outside are not counted; an empty one draws
    nothing; and the depth buffer's clear takes no notice."""
    rng = random.Random(63)
    texels = random_texture(rng, 16)
    width, height = 40, 30
    assert rm.RasterModel({}).read(rm.SCISSOR_MIN) == 0 and rm.RasterModel({}).read(rm.SCISSOR_MAX) == 1024 << 16 | 1024

    def scene(rectangle):
        mem, model, link, r = setup(width, height)
        put_texture(mem, texels)
        r.texture(TEX_AT, 16)
        r.clear_depth()
        if rectangle:
            r.scissor(*rectangle)
        scene_rng = random.Random(7)
        for n in range(40):
            point = lambda: (scene_rng.uniform(-10, width + 10), scene_rng.uniform(-10, height + 10), scene_rng.randrange(65536))  # noqa: E731
            has = scene_rng.randrange(8)
            r.triangle(point(), point(), point(), color=scene_rng.getrandbits(16),
                       colors=[[scene_rng.randrange(256) for _ in range(3)] for _ in range(3)] if has & 1 else None,
                       uvs=[(scene_rng.uniform(-40, 40), scene_rng.uniform(-40, 40)) for _ in range(3)] if has & 2 else None,
                       ws=[scene_rng.uniform(1, 4) for _ in range(3)] if has & 4 else None)
        return mem, model, r

    whole, whole_model, _ = scene(None)
    for x0, y0, x1, y1 in [(5, 3, 30, 20), (0, 0, width, height), (12, 0, 13, height), (0, 29, 1024, 1024), (39, 0, 40, 1),
                           (20, 10, 20, 25), (20, 10, 12, 25), (7, 9, 30, 9), (40, 0, 1024, 30), (0, 30, 40, 1024),
                           *[(rng.randint(0, 45), rng.randint(0, 35), rng.randint(0, 45), rng.randint(0, 35)) for _ in range(30)]]:
        mem, model, r = scene((x0, y0, x1, y1))
        inside = lambda x, y: x0 <= x < x1 and y0 <= y < y1  # noqa: E731,B023
        for y in range(height):
            for x in range(width):
                at = y * width + x
                assert mem.get(at) == (whole.get(at) if inside(x, y) else None), (x0, y0, x1, y1, x, y)
                # The depth buffer too: outside it is as the clear left it.
                assert model.depth[at] == (whole_model.depth[at] if inside(x, y) else rm.FAR)
        assert model.counters[rm.TRIANGLES] == whole_model.counters[rm.TRIANGLES]
        assert model.counters[rm.PIXELS] <= whole_model.counters[rm.PIXELS]
        assert (model.counters[rm.PIXELS] == 0) == (x0 >= min(x1, width) or y0 >= min(y1, height))
        if (x0, y0) == (0, 0) and x1 >= width and y1 >= height:
            assert model.counters == whole_model.counters
        # No rectangle again: everything is drawn.
        r.scissor()
        r.depth(test=False)
        r.triangle((0, 0, 0), (2 * width, 0, 0), (0, 2 * height, 0), color=0x1357)
        assert all(mem[at] == 0x1357 for at in range(width * height))

    # The clear of the depth buffer is not held to the rectangle.
    mem, model, r = scene((5, 3, 30, 20))
    r.clear_depth()
    assert model.depth[:width * height] == [rm.FAR] * (width * height)
    import pytest
    with pytest.raises(ValueError):
        r.scissor(0, 0, 1025, 10)


def test_blend_modes():
    """The multiplying and the premultiplied blend modes, by what they
    must give; and that a premultiplied pixel is not put in fog."""
    rng = random.Random(81)
    mem, model, link, r = setup()
    r.depth(test=False, write=False)
    r.dither(False)

    def drawn(there, colour, **more):
        """The pixel at 0, 0 alone, with a colour of 8 bits a part."""
        dict.__setitem__(mem, 0, there)
        r.triangle((0, 0, 0), (1, 0, 0), (0, 2, 0), colors=[colour] * 3, **more)
        return rm.expand565(mem[0])

    cut = lambda parts: rm.expand565(rm.to565(*parts, 0, 0, False))  # noqa: E731
    white, black = (255, 255, 255), (0, 0, 0)
    colours = [white, black, (100, 150, 200), (8, 252, 16), (128, 127, 129)] + [
        tuple(rng.randrange(256) for _ in range(3)) for _ in range(10)]
    words = [0xFFFF, 0, 0x8410] + [rng.getrandbits(16) for _ in range(10)]

    # Multiplying: what is there times the pixel, part by part; the alpha is not looked at.
    for alpha in (255, 0, 77):
        r.blend(True, alpha, mode="multiply")
        assert model.read(rm.BLEND) == rm.BLEND_ON | rm.BLEND_MULTIPLY << rm.BLEND_MODE_SHIFT | alpha == 0x500 | alpha
        for there in words:
            was = rm.expand565(there)
            assert drawn(there, white) == was and drawn(there, black) == black
            for colour in colours:
                want = [math.floor(d * Fraction(c + (c >> 7), 256)) for c, d in zip(colour, was)]
                assert drawn(there, colour) == cut(want)
                assert all(abs(part - d * c / 255) < 3 and part <= d for part, c, d in zip(want, colour, was))   # (as the alpha's weight)
    assert len(model.dst_reads) == 3 * len(words) * (len(colours) + 2)       # read like any blended pixel

    # Premultiplied: the pixel as it is, plus the rest of its alpha of what is there.
    r.blend(True, 255, mode="premultiplied")
    assert model.read(rm.BLEND) == 0x7FF
    assert all(drawn(there, colour) == cut(colour) for there in words for colour in colours)
    r.blend(alpha=0, mode="premultiplied")
    for there in words:
        assert drawn(there, black) == rm.expand565(there)                    # transparent and no colour: nothing
        for colour in colours:                                               # transparent with a colour: added
            assert drawn(there, colour) == cut([min(255, c + d) for c, d in zip(colour, rm.expand565(there))])
    for alpha in (128, 127, 1, 254, 64, 200):
        r.blend(alpha=alpha, mode="premultiplied")
        weight = Fraction(alpha + (alpha >> 7), 256)
        for there in words:
            for colour in colours:
                want = [min(255, c + d + math.floor(-d * weight)) for c, d in zip(colour, rm.expand565(there))]
                assert drawn(there, colour) == cut(want), (alpha, there, colour)
                # And it is alpha blending, for a colour multiplied by its alpha beforehand: the
                # same as "over" with the colour as it was, to within the rounding of the two.
                plain = tuple(min(255, round(c / weight)) for c in colour)
                if all(c <= 255 * weight for c in colour):
                    r.blend(alpha=alpha, mode="over")
                    over = drawn(there, plain)
                    r.blend(alpha=alpha, mode="premultiplied")
                    assert all(abs(a - b) <= 8 + 2 for a, b in zip(over, cut(want))), (alpha, there, colour)

    # In fog: every blend mode but the premultiplied one. (A white fog of half.)
    r.fog(True, 0xFFFF, [128] * 64)
    for mode in raster.BLEND_MODES:
        r.blend(True, 255, mode=mode)
        r.fog(True)
        fogged = drawn(0x8410, (40, 40, 40))        # (on a middle grey: no mode stops at white or at black there)
        r.fog(False)
        assert (drawn(0x8410, (40, 40, 40)) == fogged) == (mode == "premultiplied"), mode
    r.blend(False, 255, mode="premultiplied")       # off: the mode says nothing, and the fog is back
    assert model.read(rm.BLEND) == 255
    model.write(rm.BLEND, 0x6FF)                    # (the mode's bits without the blending)
    r.fog(True)
    fogged = drawn(0, (40, 40, 40))
    r.fog(False)
    assert drawn(0, (40, 40, 40)) != fogged == cut([40 + math.floor((255 - 40) * Fraction(129, 256))] * 3)
    model.write(rm.BLEND, 255)

    # The library's names.
    r.blend(True, 9, mode="add")
    assert model.read(rm.BLEND) == rm.BLEND_ON | rm.BLEND_ADD | 9
    r.blend(True, add=True)
    assert model.read(rm.BLEND) == rm.BLEND_ON | rm.BLEND_ADD | 9
    r.blend(True)
    assert model.read(rm.BLEND) == rm.BLEND_ON | 9
    for wrong in ({"mode": "screen"}, {"mode": "multiply", "add": True}):
        with pytest.raises(ValueError):
            r.blend(True, **wrong)

    # A texture's colours multiplied by their alpha, in every mip level.
    rows = [[raster.argb4444(255, 136, 0, 255), raster.argb4444(255, 136, 0, 136)],
            [raster.argb4444(255, 136, 0, 0), raster.argb4444(255, 136, 0, 136)]]
    plain, multiplied = raster.texture_words(rows, format="argb4444"), raster.texture_words(rows, format="argb4444",
                                                                                           premultiplied=True)
    assert plain[:4] == [rows[0][0], rows[0][1], rows[1][0], rows[1][1]]            # (Morton order: across, then down)
    assert multiplied[:4] == [0xFF80, 0x8840, 0x0000, 0x8840]                       # 15, 8, 0 times 15/15, 8/15, 0, 8/15
    assert plain[4] == 0x8F80 and multiplied[4] == 0x8840                           # the mean alpha 8/15; the same colour, times it
    cut_out = [[raster.argb1555(200, 100, 50, 255), raster.argb1555(200, 100, 50, 0)]] * 2
    assert raster.texture_words(cut_out, levels=False, format="argb1555", premultiplied=True)[:2] == [cut_out[0][0], 0]
    assert raster.texture_words([[0x1234, 0x5678]] * 2, levels=False, premultiplied=True) == [0x1234, 0x5678] * 2  # no alpha: as it is


def test_the_demo_s_shadow_and_lamp():
    """The demo's use of the two blend modes: a shadow (raster.draw_shadow,
    multiplying) darkens the floor most in its middle, not at all at its
    rim, and nowhere brightens it; the lamp's texture covers in its
    middle and is light with no alpha round it, and is kept as it is."""
    mem, model, link, r = setup(320, 240)
    r.depth(test=False, write=False)
    r.dither(False)
    floor = raster_color(200, 180, 160)
    for x, y in ((0, 0), (320, 240)):
        r.triangle((x, y, 0), (320, 0, 0), (0, 240, 0), color=floor)     # the whole target, in two halves
    assert all(mem[at] == floor for at in range(320 * 240))
    shadow = raster.Textures(r, TEX_AT).add(raster.texture_shadow(32))
    r.texture(shadow, clamp=True)
    r.blend(True, mode="multiply")
    mem.log.clear()
    assert raster.draw_shadow(r, shadow, 0.0, 6.5, 2.4) == 2
    drawn = dict(mem.log)
    assert len(drawn) > 2000
    was = rm.expand565(floor)
    assert all(part <= there for word in drawn.values() for part, there in zip(rm.expand565(word), was))
    assert floor in drawn.values()                                          # the rim: as it was
    x, y, _depth = raster.project((0.0, -2.57, 6.5), 320, 240)
    middle = rm.expand565(mem[round(x) + 320 * round(y)])
    assert all(0.33 * there < part < 0.5 * there for part, there in zip(middle, was))    # 0.4 of it, less two cuts to 565
    assert min(rm.expand565(word)[1] for word in drawn.values()) >= 0.33 * was[1]     # and nowhere darker than that

    lamp = raster.texture_lamp(32)
    nibbles = lambda word: tuple(word >> shift & 15 for shift in (12, 8, 4, 0))  # noqa: E731
    assert nibbles(lamp[16][16]) == (15, 15, 15, 13)                        # the ball: all there, nearly white
    alpha, red, green, blue = nibbles(lamp[16][24])                         # beside it: light, and no alpha
    assert alpha == 0 and red > green > blue >= 0 and red >= 3
    assert nibbles(lamp[0][0]) == (0, 0, 0, 0)                              # the corner: nothing
    words = raster.texture_words(lamp, format="argb4444", premultiplied="given")
    assert sorted(words[:32 * 32]) == sorted(word for row in lamp for word in row)   # kept as it is
    assert raster.texture_words(lamp, format="argb4444", premultiplied=True)[:32 * 32] != words[:32 * 32]
    # A mip level of colours that are multiplied already: their plain mean.
    pair = [[0xFF00, 0x00F0], [0x00F0, 0xFF00]]                             # red that covers, green that is added
    assert nibbles(raster.texture_words(pair, format="argb4444", premultiplied="given")[4])[1:3] == (8, 8)
    assert nibbles(raster.texture_words(pair, format="argb4444")[4])[1:3] == (15, 0)


def test_capabilities():
    """What the library learns of a design: from the three registers, with
    nothing written."""
    mem, model, link, r = setup()
    link.sent.clear()
    caps = raster.capabilities(link)
    assert link.sent == []                                          # nothing was written
    assert caps == raster.Capabilities(2, frozenset(raster.CAPABILITIES), 256, 1024, 256, 64, rm.DEPTH_WORDS)
    assert model.read(rm.CAPS) == 0x02007FFF and model.read(rm.LIMITS) == 0x6808 | rm.CACHE_SETS << 4
    for addr in (rm.CAPS, rm.LIMITS, rm.DEPTH_WORDS_REG):          # read only
        before = model.read(addr)
        model.write(addr, 0x5A5A5A5A)
        assert model.read(addr) == before
    small = rm.CachedRasterModel({}, 3000, 5, 4)
    assert raster.capabilities(ModelLink(small))[2:] == (32, 16, 256, 64, 3000)
    assert raster.format_of(link) == "indexed" and all(
        ask(link) for ask in (raster.has_depth_state, raster.has_blend, raster.has_alpha_test,
                              raster.has_scissor, raster.has_clamp, raster.has_blend_modes, raster.has_two_textures,
                              raster.has_second_levels, raster.has_vertex_alpha, raster.has_color_combine,
                              raster.has_texture_mix, raster.has_perspective_color))
    text = raster.capabilities_text(caps)
    assert "version 2" in text and text.count("yes") == 15 and "76800 words" in text and "NOT" not in text
    assert all("NOT this library's" in raster.capabilities_text(caps._replace(version=other)) for other in (0, 1, 3))


def test_the_demo_window():
    """The demo's window (raster.draw_window): whatever it draws is inside
    its outline, all of that is drawn, it leaves no scissor rectangle
    behind, and it goes through the four ways of clamping."""
    class Outline:
        """Stands in for the 2D unit: keeps what it is asked for."""
        def __init__(self):
            self.boxes, self.fills = [], []

        def box(self, *rect):
            self.boxes.append(rect)

        def fill(self, *rect):
            self.fills.append(rect)

    mem, model, link, r = setup(320, 240)
    texture = raster.Textures(r, TEX_AT).add(raster.texture_crate(64))
    seen = set()
    for tick in range(0, 600, 50):
        mem.log.clear()
        g = Outline()
        assert raster.draw_window(r, g, texture, tick) == 4
        (x, y, w, h, _colour), = g.boxes
        inside = {(y + 1 + row) * 320 + x + 1 + column for row in range(h - 2) for column in range(w - 2)}
        assert (w - 2, h - 2) == raster.WINDOW and {at for at, _word in mem.log} == inside
        assert link.read(raster.RAST_SCISSOR_MIN) == 0 and link.read(raster.RAST_SCISSOR_MAX) == raster.SCISSOR_ALL
        clamp = link.read(raster.RAST_TEX_SIZE) >> 11
        # The two marks: the left one lit while u is clamped, the right one while v is.
        import gfx
        (left, right), lit = [fill[-1] for fill in g.fills], gfx.rgb(255, 210, 60)
        assert (left == lit, right == lit) == (bool(clamp & 1), bool(clamp & 2))
        seen.add(clamp)
    assert seen == {0, 1, 2, 3}


def put_levels(mem, levels, base=TEX_AT):
    """Put a texture's mip levels into the memory, one after the other.
    `levels` is a list of pictures, each a list of rows."""
    for picture in levels:
        put_texture(mem, picture, base)
        base += len(picture) * len(picture[0])


def random_levels(rng, size):
    """A texture of random words, with mip levels that are random too
    (so nothing but the right texel of the right level gives the right word)."""
    return [random_texture(rng, sides) for sides in raster.level_sizes(size)]


def indexed_with_lod(size):
    """Level k is k + 1 all over: a pixel shows which level it came from."""
    return [[[level + 1] * width] * height for level, (width, height) in enumerate(raster.level_sizes(size))]


def test_where_texels_are():
    """Morton order, and the smaller mip levels after the texture: every texel
    of every level is where texel_place says, each word of the texture's
    part of the memory is one texel, and the library puts a picture's words
    in the same places. A run of 64 words from a multiple of 64 is an 8 x 8
    square of one level (or, at the end, the three smallest levels)."""
    assert [rm.morton(u, v) for v in range(2) for u in range(4)] == [0, 1, 4, 5, 2, 3, 6, 7]
    assert rm.morton(255, 0) == 0x5555 and rm.morton(0, 255) == 0xAAAA
    rng = random.Random(21)
    for size in (1, 2, 8, 32):
        n = size.bit_length() - 1
        mem, model, link, r = setup(8, 8, tex_bits=5)
        levels = random_levels(rng, size)
        put_levels(mem, levels)
        places = {}
        for level, picture in enumerate(levels):
            for v, row in enumerate(picture):
                for u, word in enumerate(row):
                    place = rm.texel_place(n, n, level, u, v)
                    assert dict.__getitem__(mem, TEX_AT + place) == word
                    places[place] = (level, u >> 3, v >> 3)
        assert sorted(places) == list(range(rm.pyramid_words(n)))
        for block in range(0, rm.pyramid_words(n), 64):
            squares = {places[at] for at in range(block, min(block + 64, rm.pyramid_words(n)))}
            assert len(squares) == 1 or {level for level, _u, _v in squares} <= {n - 2, n - 1, n}
        r.texture(TEX_AT, size, levels=True)
        assert link.read(raster.RAST_TEX_SIZE) == n * 0x11 | 256
    assert [rm.pyramid_words(n) for n in (0, 1, 2, 8)] == [1, 5, 21, 87381]
    # The library's words for a picture are those places' words, in order.
    picture = random_texture(rng, 16)
    words = raster.texture_words(picture, levels=False)
    assert words == [picture[v][u] for at in range(256) for v in range(16) for u in range(16) if rm.morton(u, v) == at]
    assert raster.texture_words(picture)[:256] == words and len(raster.texture_words(picture)) == rm.pyramid_words(4)
    assert raster.morton(5, 9) == rm.morton(5, 9)


def test_texture_words_levels():
    """The library's mip levels: each texel the mean of the four it
    covers. One colour stays that colour; a chessboard of single texels is
    grey from mip level 1 on; a picture of four quarters keeps them down
    to 2 x 2, and the last texel is their mean."""
    words = raster.texture_words([[0x1234] * 8] * 8)
    assert len(words) == 64 + 16 + 4 + 1 and set(words) == {0x1234}
    board = raster.texture_words([[0xFFFF if (x + y) % 2 else 0 for x in range(16)] for y in range(16)])
    assert len(board) == rm.pyramid_words(4)
    for word in board[256:]:
        assert [abs(part - 128) <= 4 for part in parts(word)] == [True] * 3
    quarters = [stored(255, 0, 0), stored(0, 255, 0), stored(0, 0, 255), stored(255, 255, 255)]
    picture = [[quarters[(y >= 4) * 2 + (x >= 4)] for x in range(8)] for y in range(8)]
    words = raster.texture_words(picture)
    # In Morton order a quarter of the picture is a quarter of the words.
    assert words[:64] == [quarter for quarter in quarters for _ in range(16)]
    assert words[64:80] == [quarter for quarter in quarters for _ in range(4)]
    assert words[80:84] == quarters
    assert [abs(part - 128) <= 4 for part in parts(words[84])] == [True] * 3
    # The same from a flat list; and what is not a square of the right size is refused.
    assert raster.texture_words(sum(picture, []), 8) == words
    assert raster.texture_words([[7]]) == [7]
    import pytest
    for wrong in ([[1, 2, 3]] * 3, [[1, 2], [1, 2, 3, 4]], [[1] * 512]):
        with pytest.raises(ValueError):
            raster.texture_words(wrong)
    with pytest.raises(ValueError):
        raster.texture_words([1] * 9, (4, 2))


def test_mip_level_from_q():
    """The LOD that the hardware works out from Q is minus twice Q's log2
    plus the triangle LOD: exact where Q is a power of two, at most a
    sixth of a level (and one sixteenth) too high in between, never too low.
    It stops at 0 and at the last level."""
    rng = random.Random(22)
    for n in range(32):
        assert rm.mip_lod(1 << (31 - n), 0) == 32 * n
    assert rm.mip_lod(0, 5) == rm.mip_lod(1, 5) == 32 * 31 + 5
    assert rm.mip_lod(1 << 28, 0xFFFF) == 95 and rm.mip_lod(1 << 28, 0x8000) == 96 - 32768
    worst = 0
    for _ in range(20000):
        q = rng.getrandbits(rng.randint(7, 32)) | 64
        exact = 32 * (31 - math.log2(q))
        got = rm.mip_lod(q, 0)
        assert -1e-9 <= got - exact <= 32 * 0.0861 + 1
        worst = max(worst, got - exact)
    assert worst > 3.5                       # and it does get that far off
    for base in (-40, 0, 17, 100, 3000):
        for q in (1 << 31, 3 << 29, 1 << 28, 12345):
            lod = rm.mip_lod(q, base & 0xFFFF)
            assert lod == base + rm.mip_lod(q, 0)
            for last in (0, 3, 8):
                assert rm.mip_level(q, base & 0xFFFF, last) == min(max(lod // 16, 0), last)


def scaled_quad(r, size, pixels, texels_u, texels_v=None, w=None):
    """A rectangle of pixels x pixels at the surface's upper left corner that
    shows texels_u x texels_v texels of the texture."""
    quad(r, 0, 0, pixels, pixels, 0, 0, texels_u, texels_u if texels_v is None else texels_v, w=w)


def test_mip_level_by_size():
    """A texture drawn at its own size or larger is drawn from mip level 0;
    at half its size from level 1; at a quarter from level 2: the level is the
    log2 of how many texels a pixel covers, to the nearest whole. Where it
    is squeezed more one way than the other, the way that is more counts.
    The same with perspective, for a rectangle that faces the viewer."""
    size, pixels = 64, 8
    for w in FACING:
        for filtered in (False, True):
            for scale, level in ((0.25, 0), (1, 0), (1.25, 0), (1.6, 1), (2, 1), (2.5, 1), (3.2, 2), (4, 2), (6.5, 3),
                                 (8, 3), (16, 4), (32, 5), (64, 6), (500, 6), ((4, 1), 2), ((1, 8), 3), ((0.5, 2), 1)):
                mem, model, link, r = setup(pixels, pixels)
                put_levels(mem, indexed_with_lod(size))
                r.depth(test=False, write=False)
                r.texture(TEX_AT, size, filter=filtered, levels=True)
                across, down = scale if isinstance(scale, tuple) else (scale, scale)
                scaled_quad(r, size, pixels, across * pixels, down * pixels, w=w)
                assert link.read(raster.RAST_MODE) & rm.MODE_MIP
                assert len(mem.log) == pixels * pixels
                assert {value for _at, value in mem.log} == {level + 1}, f"{scale} {w} {filtered}"


def test_mip_off_and_bias():
    """Mip level 0 when the texture came without its mip chain, whatever
    the mode says, and when the library is told not to use it; a level
    more or less with a bias."""
    size, pixels = 16, 8
    for w in (None, 2):
        mem, model, link, r = setup(pixels, pixels)
        put_levels(mem, indexed_with_lod(size))
        r.depth(test=False, write=False)

        def drawn(scale=4):
            del mem.log[:]
            scaled_quad(r, size, pixels, scale * pixels, w=w)
            assert len(mem.log) == pixels * pixels
            return {value - 1 for _at, value in mem.log}

        r.texture(TEX_AT, size, levels=True)
        assert drawn() == {2}
        r.mip(False)
        assert drawn() == {0} and not link.read(raster.RAST_MODE) & rm.MODE_MIP
        r.mip(bias=1)
        assert drawn() == {3}
        r.mip(bias=-1)
        assert drawn() == {1}
        r.mip(bias=-0.75)
        assert drawn(5.2) == {2} and drawn(4.4) == {1}        # 2.38 and 2.14, less 0.75, to the nearest
        r.mip()
        assert drawn(5.2) == {2} and drawn(100) == {4}
        # Loaded without the mip chain: the library sends no triangle LOD ...
        r.texture(TEX_AT, size)
        assert drawn() == {0} and not link.read(raster.RAST_MODE) & rm.MODE_MIP
        # ... and if the mode says so all the same, the level is still 0.
        words = raster.triangle_words((0, 0, 0), (16 * pixels, 0, 0), (0, 16 * pixels, 0),
                                      uvs=[(0, 0), (64, 0), (0, 64)], ws=[w] * 3 if w else None, mip=0)
        link.write(raster.RAST_MODE, rm.MODE_TEXTURE | rm.MODE_MIP | (rm.MODE_PERSP if w else 0))
        del mem.log[:]
        r.send(words)
        assert mem.log and {value for _at, value in mem.log} == {1}


def test_mip_pixel_for_texel():
    """A texture drawn at half its size: every pixel is a texel of its mip
    level 1, filtered or not, as every pixel was a texel of the texture
    itself at full size. At a quarter, of level 2; and so on. The mip levels
    repeat as the texture does."""
    rng = random.Random(23)
    for size in (2, 8, 64):
        levels = random_levels(rng, size)
        for level in range(size.bit_length()):
            side = size >> level                     # the level's size, and the picture's
            for filtered in (False, True):
                for w in (None, 3):
                    mem, model, link, r = setup(side, side)
                    put_levels(mem, levels)
                    r.depth(test=False, write=False)
                    r.texture(TEX_AT, size, filter=filtered, levels=True)
                    quad(r, 0, 0, side, side, 0, 0, size, size, w=w)
                    want = [(y * side + x, levels[level][y][x]) for y in range(side) for x in range(side)]
                    assert sorted(mem.log) == want, f"{size} level {level} {filtered} {w}"
    # Three times over in both directions, starting one texture to the left and above.
    size, level = 16, 2
    side = 3 * (size >> level)
    for filtered in (False, True):
        mem, model, link, r = setup(side, side)
        put_levels(mem, levels := random_levels(rng, size))
        r.depth(test=False, write=False)
        r.texture(TEX_AT, size, filter=filtered, levels=True)
        quad(r, 0, 0, side, side, -size, -size, 2 * size, 2 * size)
        assert sorted(mem.log) == [(y * side + x, levels[level][y % 4][x % 4]) for y in range(side) for x in range(side)]


def texels_per_pixel(a, b, c, uvs, ws, px, py):
    """How many texels a step of one pixel covers at a pixel's centre, to
    the right or down, whichever is more: exact, from the surface."""
    here = [surface_at(a, b, c, [uv[k] for uv in uvs], ws, px, py) for k in (0, 1)]
    most = 0.0
    for dx, dy in ((Fraction(1, 64), 0), (0, Fraction(1, 64))):
        there = [surface_at(a, b, c, [uv[k] for uv in uvs], ws, px + dx, py + dy) for k in (0, 1)]
        most = max(most, 64 * math.hypot(there[0] - here[0], there[1] - here[1]))
    return most


def test_mip_level_on_a_floor():
    """A floor from near the eye into the distance, in two triangles. Each
    pixel's mip level is compared with the exact one for that pixel: the
    log2 of the texels it covers. It is within a third of a level of it
    wherever the level is not stopped at its ends, and the floors run
    through at least six levels."""
    size, width, height, focal = 64, 64, 48, 32.0
    place = lambda x, y, z: (width / 2 + focal * x / z, height / 2 - focal * y / z, 0)  # noqa: E731
    seen = set()
    for near, far, per_unit in ((1.3, 14.0, 12), (2.0, 40.0, 30), (1.1, 5.0, 4)):
        space = [(-1.1 * near, -1.0, near), (1.1 * near, -1.0, near), (1.1 * far, -1.0, far), (-1.1 * far, -1.0, far)]
        uvs = [(x * per_unit, z * per_unit) for x, _y, z in space]
        mem, model, link, r = setup(width, height)
        put_levels(mem, indexed_with_lod(size))
        r.depth(test=False, write=False)
        r.texture(TEX_AT, size, levels=True)
        checked = 0
        for i, j, k in ((0, 1, 2), (0, 2, 3)):
            del mem.log[:]
            tri = [place(*space[m]) for m in (i, j, k)]
            r.triangle(*tri, uvs=[uvs[m] for m in (i, j, k)], ws=[space[m][2] for m in (i, j, k)])
            a, b, c = (sub(v) for v in tri)
            for at, value in mem.log:
                exact = math.log2(texels_per_pixel(a, b, c, [uvs[m] for m in (i, j, k)],
                                                   [space[m][2] for m in (i, j, k)], at % width, at // width)) + 0.5
                low, high = (min(max(math.floor(exact + off), 0), 6) for off in (-1 / 3, 1 / 3))
                assert low <= value - 1 <= high, f"{near} {far}: pixel {at % width}, {at // width}: {value - 1}, {exact}"
                seen.add(value - 1)
                checked += 1
        assert checked > 900
    assert len(seen) >= 6


def test_mip_base_is_right_at_the_middle():
    """Any triangle, any u and v and any distance at its vertices: at the
    triangle's middle, the LOD the hardware works out is the exact one to
    a fifth of a level (the library aims there; the hardware's log2 and the
    rounding of the word are what is left)."""
    rng = random.Random(24)
    worst, checked = 0.0, 0
    for n in range(400):
        tri = random_triangle(rng, 64, 48)
        a, b, c = (sub(v) for v in tri)
        if abs(area2(a, b, c)) < 16 * 16 * 20:
            continue
        spread = rng.choice([5, 60, 900])
        uvs = [(Fraction(rng.randint(-spread * 16, spread * 16), 16), Fraction(rng.randint(-spread * 16, spread * 16), 16))
               for _ in range(3)]
        ws = [Fraction(rng.randint(1000, rng.choice([1100, 3000, 100_000])), 1000) for _ in range(3)] if n % 3 else None
        words = raster.triangle_words(a, b, c, uvs=uvs, ws=ws, wrap=64, mip=0)
        if words is None:
            continue
        # The middle, as a pixel's place (it need not be a pixel's centre), and Q there.
        px, py = (Fraction(a[k] + b[k] + c[k], 3 * SUB) - Fraction(1, 2) for k in (0, 1))
        if ws:
            qs = raster.perspective_values(uvs, ws, 64)[2]
            q = round(sum(qs) / 3 * 65536)
        else:
            q = rm.Q_ONE
        covers = texels_per_pixel(a, b, c, uvs, ws or [1, 1, 1], px, py)
        if covers < 1e-6:
            continue
        exact = 16 * (math.log2(covers) + 0.5)
        got = rm.mip_lod(q, words[-1])
        assert abs(got - exact) <= 16 / 5, f"triangle {n}: {tri} {uvs} {ws}: {got} and {exact}"
        worst = max(worst, abs(got - exact))
        checked += 1
    assert checked > 250 and worst > 1.5


def test_mip_base_at_its_ends():
    """A triangle with one texel all over has no LOD to work out: the triangle
    LOD is the lowest there is, which is mip level 0 whatever the distance.
    And a bias too large to fit stops at the ends of the word and does not
    wrap round to the other end."""
    a, b, c = sub((2, 2, 0)), sub((30, 4, 0)), sub((10, 28, 0))
    same = [(Fraction(7), Fraction(9))] * 3
    for ws in (None, [1, 2, 5]):
        words = raster.triangle_words(a, b, c, uvs=same, ws=ws, wrap=64, mip=0)
        assert words[-1] == 0x8000
    assert all(rm.mip_level(q, 0x8000, 8) == 0 for q in (1 << 19, rm.Q_ONE, (1 << 32) - 1))
    uvs = [(Fraction(0), Fraction(0)), (Fraction(40), Fraction(0)), (Fraction(0), Fraction(40))]
    assert raster.triangle_words(a, b, c, uvs=uvs, wrap=64, mip=5000)[-1] == 0x7FFF
    assert raster.triangle_words(a, b, c, uvs=uvs, wrap=64, mip=-5000)[-1] == 0x8000
    assert rm.mip_level(rm.Q_ONE, 0x7FFF, 8) == 8


@once
def test_triangle_lod_in_whole_numbers():
    """The FPGA's triangle LOD (rm.triangle_lod_word) against the library's
    of the "pc_setup" format, which is floating point: within two sixteenths
    of a level, and the same for nine triangles in ten. Triangles of every
    kind; also large texels far from texture coordinate 0 with the distance
    very different at the vertices, where S_i * Q_j and S_j * Q_i are nearly
    the same (cut to 17 bits before they are taken from each other, some of
    these came out six levels off). And one texel all over: the lowest word."""
    rng = random.Random(27)
    apart, checked = {}, 0

    def both(points, uvs, ws, wrap=None):
        """The two words, from what the library sends in each of the formats."""
        tri = [(x, y, 0) for x, y in points]
        mine, theirs = (raster.triangle_words(*tri, uvs=uvs, ws=ws, wrap=wrap, mip=0, fpga_setup=way) for way in (True, False))
        if mine is None:
            return None
        at = [[mine[k] | mine[k + 1] << 16 for k in range(9 + 6 * n, 15 + 6 * n, 2)] for n in range(3 if ws else 2)]
        return mine[:6], at if ws else [*at, [rm.Q_ONE] * 3], rm.signed16(theirs[-1])

    for n in range(12000):
        size = 16 * 2 ** rng.uniform(1.5, 8.5)
        points = [(round(rng.uniform(0, size)), round(rng.uniform(0, size))) for _ in range(3)]
        hard = n % 3 == 0
        dense, off = 2 ** (rng.uniform(-10, -2) if hard else rng.uniform(-3, 5)) / 16, 1900 if hard else 100
        off = [rng.uniform(-off, off) for _ in range(2)]
        uvs = [(max(min(off[0] + dense * x, 2047), -2047), max(min(off[1] + dense * y, 2047), -2047)) for x, y in points]
        ws = [2 ** rng.uniform(0, 6 if hard else 3) for _ in range(3)] if hard or n % 3 == 1 else None
        got = both(points, uvs, ws)
        if got is None:
            continue
        verts, stq, theirs = got
        mine = rm.signed16(rm.triangle_lod_word(verts, stq, True, 0))
        nearest_pixel = max(32 * (31 - math.log2(q)) for q in stq[2])
        if mine + nearest_pixel < 0 and theirs + nearest_pixel < 0:       # level 0 all over by both
            continue
        assert abs(mine - theirs) <= 2, (points, uvs, ws, mine, theirs)
        apart[mine - theirs] = apart.get(mine - theirs, 0) + 1
        checked += 1
        # Half a level less without `nearest`; the bias is added, and a fixed level is not.
        assert rm.triangle_lod_word(verts, stq, False, 0) == mine - 8 & 0xFFFF
        bias = rng.randrange(-2048, 2048)
        assert rm.triangle_lod_word(verts, stq, True, bias & 0xFFF) == mine + bias & 0xFFFF
        assert rm.triangle_lod_word(verts, stq, True, bias & 0xFFF | rm.LOD_FIXED) == mine & 0xFFFF
    assert checked > 7000 and apart[0] > 0.9 * checked, (checked, apart)

    for n in range(2000):
        points = [(rng.randrange(4000), rng.randrange(3000)) for _ in range(3)]
        place = (rng.uniform(-2000, 2000), rng.uniform(-2000, 2000))
        got = both(points, [place] * 3, [2 ** rng.uniform(0, 6) for _ in range(3)] if n % 4 else None)
        assert got is None or got[2] == -32768 and rm.triangle_lod_word(*got[:2], True, 0x7FF) == 0x8000
    # Any words at all: a number that fits, and no exception.
    for n in range(3000):
        verts = [rng.getrandbits(16) for _ in range(6)]
        area = area2(*[(rm.signed16(verts[k]), rm.signed16(verts[k + 1])) for k in (0, 2, 4)])
        if area:
            word = rm.signed16(rm.triangle_lod_word(verts, [[rng.getrandbits(rng.randint(1, 32)) for _ in range(3)] for _ in range(3)], True, 0))
            assert word == -32768 or -2000 < word < 1000


@once
def test_lod_bias_and_fixed_level_register():
    """RAST_TEX_LOD: what it keeps, what the library writes there, and that a
    fixed level is every pixel's LOD in every format."""
    model = rm.RasterModel({})
    assert model.read(rm.TEX_LOD) == 0
    model.write(rm.TEX_LOD, 0xFFFFFFFF)
    assert model.read(rm.TEX_LOD) == 0x1FFF1FFF
    for way in FORMATS:
        mem = CountingMemory()
        model = rm.RasterModel(mem)
        model.write(rm.TEX_LOD, 0x1234)
        r = raster.Raster(ModelLink(model), 0, 64, 48, way)
        assert model.read(rm.TEX_LOD) == 0                                    # a new Raster puts it back
        for (args, word) in (({"bias": 1.5}, 24), ({"bias": -1}, 0xFF0), ({"level": 2.5}, 0x1028), ({"level": 0, "bias": 3}, 0x1000),
                             ({"bias2": -1.25, "level": 1}, 0x0FEC1010), ({"bias": 1, "level2": 3.5}, 0x10380010), ({}, 0)):
            r.mip(**args)
            assert model.read(rm.TEX_LOD) == word, args
        for wrong in ({"bias": 128}, {"bias": -129}, {"level": 200}, {"bias2": 128}, {"level2": -129}):
            with pytest.raises(ValueError):
                r.mip(**wrong)
        levels = [[[1000 * n + 7] * (16 >> n) for _ in range(16 >> n)] for n in range(5)]
        put_levels(mem, levels)
        r.texture(TEX_AT, 16, levels=True)
        for level, want in ((-3, 0), (0, 0), (2.5, 2), (3, 3), (9, 4)):
            for ws in (None, [1, 3, 20]):
                r.mip(level=level)
                r.clear_depth()
                mem.log.clear()
                r.triangle((0, 0, 0), (40, 0, 0), (0, 40, 0), uvs=[(0, 0), (90, 0), (0, 90)], ws=ws)
                assert {word for _at, word in mem.log} == {1000 * want + 7}, (way, level, ws)


def test_slow_waits_after_each_triangle():
    """With slow(), each triangle is followed by a question to the FPGA
    (whose answer comes when the triangle is drawn) and a pause; without, by
    neither. The picture is the same."""
    pictures = []
    for pause in (0.02, 0):
        mem, model, link, r = setup()
        asked = []
        read = link.read
        link.read = lambda addr: asked.append(len(link.sent)) or read(addr)
        r.clear_depth()
        r.slow(pause)
        started = time.perf_counter()
        for n in range(3):
            r.triangle((2 + n, 2, 100), (40, 6 + n, 100), (10, 40, 100), color=0x1234 + n)
        took = time.perf_counter() - started
        r.triangle((0, 0, 0), (5, 0, 0), (5, 0, 0))             # no pixels: not sent, no pause
        if pause:
            # Each question comes after the write that waits for the drawing, with all of its triangle sent.
            assert len(asked) == 3 and took >= 3 * pause
            assert all(link.sent[at - 1] == (raster.RAST_CTRL - raster.RAST, 0) for at in asked)
            words = [sum(1 for addr, _ in link.sent[a:b] if addr in (rm.PARAM, rm.INDEX))
                     for a, b in zip([0] + asked, asked)]
            assert words[0] > 0 and words == [words[0]] * 3                                  # one triangle before each
        else:
            assert asked == [] and took < 0.05
        pictures.append(dict(mem))
    assert pictures[0] == pictures[1] and pictures[0]


def test_large_triangles_on_a_large_surface():
    """Edges much longer than the surface, on the largest surface there is."""
    rng = random.Random(6)
    width = height = 1024
    for n in range(3):
        mem, model, link, r = setup(width, height)
        r.depth(test=False, write=False)
        tri = [(rng.uniform(-2000, 2000), rng.uniform(-2000, 2000), 0) for _ in range(3)]
        r.triangle(*tri, color=1)
        a, b, c = (sub(v) for v in tri)
        for y in rng.sample(range(height), 40):
            want = {x for x in range(width) if inside(a, b, c, x, y)}
            got = {addr - y * width for addr in mem if addr // width == y}
            assert got == want, f"triangle {n} {tri}, row {y}"


def test_texture_calls():
    """The library's calls for the FPGA's texture cache: an address that
    is not a multiple of 64 is refused before anything is sent;
    textures_changed() is one write, of the bit that flushes the texture
    cache; fetches() reads the count."""
    import pytest
    mem, model, link, r = setup()
    before = list(link.sent)
    for wrong in (1, 32, 0x40020, 63):
        with pytest.raises(ValueError, match="multiple of 64"):
            r.texture(wrong, 16)
    assert link.sent == before
    r.texture(0x40040, 16)
    assert model.tex1.base == 0x40040 and link.read(raster.RAST_TEX_BASE) == 0x40040
    del link.sent[:]
    r.textures_changed()
    assert link.sent == [(raster.RAST_CTRL - raster.RAST, raster.CTRL_FLUSH_TEX)] and raster.CTRL_FLUSH_TEX == rm.CTRL_FLUSH_TEX == 2
    asked = []
    link.read = lambda addr: asked.append(addr) or 123
    assert r.fetches() == 123 and asked == [raster.RAST + rm.TEX_FETCHES] and rm.TEX_FETCHES == 0x20
    # The model itself caches nothing: it reads the memory for every pixel,
    # and the count is 0.
    assert model.read(rm.TEX_FETCHES) == 0


# ---- where textures go, and textures that are drawn ---------------------------
def test_textures_one_after_the_other():
    """Textures puts textures into the memory one right after the other in
    whole blocks, in the order the FPGA wants the words, flushes the FPGA's
    texture cache each time, and knows when they are more than the cache
    holds. Blocks that follow each other have a place each there."""
    import pytest
    rng = random.Random(40)
    mem, model, link, r = setup()
    textures = raster.Textures(r, 0x25801)                  # not a multiple of 64: rounded up
    del link.sent[:]
    pictures = [random_texture(rng, size) for size in (16, 64, 8)]
    crate, tiles = textures.add(pictures[0]), textures.add(pictures[1], levels=False)
    small = textures.add(sum(pictures[2], []), 8)           # all the words in one list
    assert crate[:3] == (0x25840, 16, True) and tiles[:3] == (0x25840 + 384, 64, False) and small[:3] == (0x25840 + 384 + 4096, 8, True)
    assert {crate.format, tiles.format, small.format} == {"rgb565"}
    for texture, picture in zip((crate, tiles, small), pictures):
        words = raster.texture_words(picture, levels=texture.levels)
        assert [dict.__getitem__(mem, texture.base + n) for n in range(len(words))] == words
        assert texture.base % 64 == 0
    assert link.sent == [(raster.RAST_CTRL - raster.RAST, raster.CTRL_FLUSH_TEX)] * 3
    assert textures.blocks == 6 + 64 + 2 and not textures.crowded and textures.all == [crate, tiles, small]

    # Room for one that will be drawn: nothing is written, nothing is said.
    written = len(mem)
    drawn = textures.room(32)
    assert drawn == (small.base + 128, 32, True, "rgb565") and len(mem) == written and len(link.sent) == 3
    assert [raster.texture_room(size) for size in (1, 8, 16, 64, 256)] == [64, 128, 384, 5504, 87424]
    assert raster.texture_room(64, levels=False) == 4096
    for wrong in (0, 3, 512):
        with pytest.raises(ValueError):
            textures.room(wrong)

    # A Texture is taken where an address and a size were.
    r.texture(tiles, filter=True)
    assert (model.tex1.base, model.tex1.nu, model.tex1.nv, model.tex1.levels) == (tiles.base, 6, 6, False)
    assert model.mode & rm.MODE_FILTER
    r.texture(crate)
    assert (model.tex1.base, model.tex1.nu, model.tex1.nv, model.tex1.levels) == (crate.base, 4, 4, True)

    # As many 64 x 64 textures with their mip levels as the texture cache has
    # blocks for: 11 of 86 blocks fit with those above, the twelfth does not.
    # Until then every block has its own place.
    for n in range(11):
        textures.room(64)
        places = [block % raster.CACHE_BLOCKS for block in range(textures.start // 64, textures.next // 64)]
        assert (len(set(places)) == len(places)) == (not textures.crowded)
        assert textures.crowded == (n == 10)
    assert raster.CACHE_BLOCKS == 1 << rm.CACHE_SETS
    # Exactly as many blocks as the texture cache holds are not too many; one more is.
    full = raster.Textures(r, 0x100000)
    full.room(256, levels=False)
    assert full.blocks == raster.CACHE_BLOCKS and not full.crowded
    full.room(1)
    assert full.crowded


def test_textures_keep_out_of_each_others_way():
    """Eight textures on rectangles next to each other, drawn twice: placed
    by Textures, the second time not one block is fetched. At round
    addresses, as one would choose them by hand, every rectangle fetches."""
    rng = random.Random(41)
    fetched = {}
    for how in ("one after the other", "round addresses"):
        mem = CountingMemory()
        model = rm.CachedRasterModel(mem)
        link = ModelLink(model)
        r = raster.Raster(link, 0, 64, 64)
        r.depth(test=False, write=False)
        if how == "round addresses":
            used = [raster.Texture(0x40000 + n * 0x10000, 16, True) for n in range(8)]
            for texture in used:
                link.mem_write(texture.base, raster.texture_words(random_texture(rng, 16)))
        else:
            textures = raster.Textures(r, 0x40000)
            used = [textures.add(random_texture(rng, 16)) for _ in range(8)]
        counts = []
        for _ in range(2):
            before = len(model.fetched)
            for n, texture in enumerate(used):
                r.texture(texture, filter=True)
                quad(r, 8 * n, 0, 8 * n + 8, 64, 0, 0, 16, 128)
            counts.append(len(model.fetched) - before)
        fetched[how] = counts
    # (Two texels to a pixel: drawn from the 8 x 8 mip level, which is one block.)
    assert fetched["one after the other"] == [8, 0]
    assert fetched["round addresses"] == [8, 8]


def test_surface_in_morton_order():
    """With `morton` a surface is in Morton order: pixel (x, y) is at the
    surface's address + the bits of x and y in turn. Everything else is as
    on a surface that is row after row: the same triangles give the same
    pixel the same word, with depth test, shading and dithering."""
    import pytest
    for size, seed in ((16, 50), (64, 51), (1, 52), (2, 53), ((32, 8), 54), ((4, 64), 55), ((16, 1), 56), ((1, 8), 57),
                       ((2, 1), 58), ((64, 32), 59)):
        pictures = []
        width, height = both(size)
        for morton in (False, True):
            rng = random.Random(seed)
            mem, model, link, r = setup(width, height, 0x3000)
            r.target(0x3000, width, height, morton=morton)
            assert bool(model.mode & rm.MODE_MORTON) == morton
            r.clear_depth()
            r.dither()
            for _ in range(12):
                tri = random_triangle(rng, width, height)
                if rng.random() < 0.5:
                    r.triangle(*tri, colors=random_colours(rng))
                else:
                    r.triangle(*tri, color=rng.getrandbits(16))
            place = (lambda x, y: where_in(width, height, x, y)) if morton else (lambda x, y: y * width + x)
            assert all(0x3000 <= addr < 0x3000 + width * height for addr in mem)
            pictures.append([[mem.get(0x3000 + place(x, y)) for x in range(width)] for y in range(height)])
            written = len(mem)
        assert pictures[0] == pictures[1] and (written > width * height // 5 or width * height < 256)
    # How many bits take turns: the shorter side's logarithm, rounded up.
    assert [rm.surface_turns(*size) for size in ((16, 16), (32, 8), (8, 32), (1, 64), (320, 240), (0, 5), (1024, 1024),
                                                 (3, 8), (5, 4), (2, 2), (1000, 1024))] \
        == [4, 3, 3, 0, 8, 0, 10, 2, 2, 1, 10]
    assert rm.morton(5, 3) == 0b011011 and raster.MODE_MORTON == rm.MODE_MORTON == 256
    # The largest: 1024 a side, a few pixels in its far corner and where its halves meet.
    mem, model, link, r = setup(1024, 1024, 0x100000)
    r.target(0x100000, 1024, 1024, morton=True)
    r.depth(test=False, write=False)
    for x, y in ((1020, 1021), (510, 511), (767, 255), (0, 1022)):
        r.triangle((x, y, 0), (x + 3, y, 0), (x, y + 3, 0), color=x)
        assert all(mem[0x100000 + rm.morton(x + dx, y + dy)] == x for dx, dy in ((0, 0), (1, 0), (0, 1)))
    assert len(mem) == 4 * 3 and max(mem) == 0x100000 + rm.morton(1020, 1022) == 0x1FFFF8
    mem, model, link, r = setup(40, 30)
    for width, height in ((40, 30), (32, 24), (24, 24), (0, 16)):
        with pytest.raises(ValueError, match="powers of two"):
            r.target(0, width, height, morton=True)


def test_surface_in_morton_order_of_any_size():
    """Sides that are not powers of two (the library refuses them; the
    registers do not): the surface is then the corner of the next one up
    whose sides are, so every pixel still has an address of its own, and the
    depth test, which goes by the same numbers, works as on any surface.
    (As first built the bits that take turns were the shorter side's
    logarithm rounded down, and on a surface 3 wide x = 0 and x = 2 shared
    an address: the review of December 2026 found it.)"""
    def up(side):
        return 1 << (side - 1).bit_length()

    # Every size up to 40 each way, and some large ones: no two pixels at one place.
    rng = random.Random(77)
    sizes = [(w, h) for w in range(1, 41) for h in range(1, 41)]
    sizes += [(rng.randrange(1, 1025), rng.randrange(1, 1025)) for _ in range(12)] + [(1024, 1000), (1000, 1024), (513, 3)]
    for width, height in sizes:
        turns = rm.surface_turns(width, height)
        if width * height <= 1600:
            pixels = [(x, y) for y in range(height) for x in range(width)]
        else:
            pixels = [(rng.randrange(width), rng.randrange(height)) for _ in range(300)] + [(width - 1, height - 1)]
        places = {(x, y): rm.place_in(turns, x, y) for x, y in pixels}
        assert len(set(places.values())) == len(places), (width, height)
        assert all(place == where_in(up(width), up(height), x, y) for (x, y), place in places.items()), (width, height)
        assert max(places.values()) < up(width) * up(height)

    # Drawn with the depth test: the same picture as row after row.
    for (width, height), seed in (((3, 8), 1), ((8, 3), 2), ((5, 7), 3), ((6, 6), 4), ((40, 30), 5), ((33, 21), 6), ((100, 5), 7)):
        pictures = []
        for morton in (False, True):
            rng = random.Random(seed)
            mem, model, link, r = setup(width, height, 0x3000)
            r._set_mode((raster.MODE_MORTON,), (morton,))
            r.clear_depth()
            r.triangle((0, 0, 100), (2 * width, 0, 100), (0, 2 * height, 100), color=0x1234)     # all of it, at one depth,
            r.triangle((0, 0, 100), (2 * width, 0, 100), (0, 2 * height, 100), color=0x4321)     #   and nothing of this
            assert model.counters[rm.PIXELS] == 2 * width * height and model.counters[rm.WRITTEN] == width * height
            for _ in range(8):
                r.triangle(*random_triangle(rng, width, height), colors=random_colours(rng))
            place = (lambda x, y: where_in(up(width), up(height), x, y)) if morton else (lambda x, y: y * width + x)
            assert len(mem) == width * height
            pictures.append([[mem[0x3000 + place(x, y)] for x in range(width)] for y in range(height)])
        assert pictures[0] == pictures[1]


def mean565(words):
    """Four texels' mean as the FPGA's filter gives it, exactly between them."""
    parts = [rm.expand565(word) for word in words]
    return rm.to565(*[(sum(part[n] for part in parts) + 2) >> 2 for n in range(3)], 0, 0, False)


def test_a_drawn_texture_and_its_mip_levels():
    """A texture that is drawn. Its words are where a texture's are: one
    texture drawn into another, texel for pixel, makes a copy of it word
    for word. make_levels then draws the mip levels, each texel the mean of
    four of the level before; the texture cache is flushed whenever the
    drawing leaves one, and afterwards everything is as it was."""
    import pytest
    rng = random.Random(60)
    mem, model, link, r = setup(64, 48, 0)
    textures = raster.Textures(r, 0x8000)
    first = textures.add(random_texture(rng, 16), levels=False)
    drawn = textures.room(16)
    r.depth(test=False, write=False)
    r.dither()
    r.filter(False)
    r.texture(first)
    r.mip(bias=1.5)
    del link.sent[:]
    r.target(drawn)
    assert (model.dst_base, model.dst_w, model.dst_h, bool(model.mode & rm.MODE_MORTON)) == (drawn.base, 16, 16, True)
    r.dither(False)
    quad(r, 0, 0, 16, 16, 0, 0, 16, 16)
    r.dither()
    assert [mem[drawn.base + n] for n in range(256)] == [dict.__getitem__(mem, first.base + n) for n in range(256)]
    flush = (raster.RAST_CTRL - raster.RAST, raster.CTRL_FLUSH_TEX)
    assert flush not in link.sent

    # The mip levels are drawn whatever the depth buffer says (here it is as a
    # block RAM starts, all zeros: with the test on nothing would pass).
    r.depth()
    r.make_levels(drawn)
    assert link.sent.count(flush) == 5                    # before each level is drawn, and after the last
    at, level = drawn.base, [[mem[drawn.base + rm.morton(u, v)] for u in range(16)] for v in range(16)]
    for side in (8, 4, 2, 1):
        at += 4 * side * side
        level = [[mean565([level[2 * v + dv][2 * u + du] for dv in (0, 1) for du in (0, 1)]) for u in range(side)]
                 for v in range(side)]
        assert [[mem[at + rm.morton(u, v)] for u in range(side)] for v in range(side)] == level, f"the copy of {side}"
    assert at + 1 == drawn.base + rm.pyramid_words(4)
    # As it was: the surface, the texture, the modes, and the choice of mip level.
    assert (model.dst_base, model.dst_w, model.dst_h) == (drawn.base, 16, 16) and r.morton
    assert model.mode & (rm.MODE_DITHER | rm.MODE_MORTON) == rm.MODE_DITHER | rm.MODE_MORTON
    assert not model.mode & rm.MODE_FILTER and model.mode & rm.MODE_DEPTH_TEST and model.mode & rm.MODE_DEPTH_WRITE
    assert model.depth == [0] * len(model.depth)
    r.depth(test=False, write=False)
    assert (model.tex1.base, model.tex1.nu, model.tex1.nv, model.tex1.levels) == (first.base, 4, 4, False)
    assert (r._mip, r._level, r._tex_size, r._tex_levels) == (1.5, None, (16, 16), False)

    # Back to the screen: flushed once more only if something was drawn into a texture since.
    del link.sent[:]
    r.target(0, 64, 48)
    assert flush not in link.sent and not model.mode & rm.MODE_MORTON
    r.target(drawn)
    r.triangle((0, 0, 0), (16, 0, 0), (0, 16, 0), color=0x1234)
    r.target(0, 64, 48)
    assert link.sent.count(flush) == 1
    # The drawn texture on the screen, with its mip levels. Drawing on the
    # screen changes no texture: going on to another surface flushes nothing.
    r.texture(drawn, filter=True)
    r.mip()
    quad(r, 0, 0, 5, 5, 0, 0, 16, 16)
    assert all(addr in mem for addr in range(0, 5))
    r.target(0x2000, 64, 48)
    assert link.sent.count(flush) == 1
    with pytest.raises(ValueError, match="no room"):
        r.make_levels(first)


def test_a_copy_by_name():
    """mip(level=...) draws from that mip level whatever the size on the
    screen: each level texel for pixel, and then the smallest one all over."""
    rng = random.Random(61)
    mem, model, link, r = setup(64, 48)
    levels = random_levels(rng, 32)
    put_levels(mem, levels)
    r.depth(test=False, write=False)
    r.texture(TEX_AT, 32, levels=True)
    for level, picture in enumerate(levels):
        side = 32 >> level
        r.mip(level=level)
        quad(r, 0, 0, side, side, 0, 0, 32, 32)
        assert [[mem[y * 64 + x] for x in range(side)] for y in range(side)] == picture, f"level {level}"
    quad(r, 0, 0, 64, 48, 0, 0, 3, 3)                      # enlarged ten times, and still the one texel
    assert {mem[y * 64 + x] for x in range(64) for y in range(48)} == {levels[5][0][0]}
    r.mip()                                                # by size again: enlarged, so the texture itself
    quad(r, 0, 0, 32, 32, 0, 0, 32, 32)
    assert [[mem[y * 64 + x] for x in range(32)] for y in range(32)] == levels[0]
    # In perspective too, however far away a pixel is; and by size again, from more than one level.
    seen = []
    for level in (4, None):
        r.mip(level=level)
        r.triangle((0, 0, 0), (64, 0, 0), (0, 48, 0), uvs=[(0, 0), (300, 0), (0, 300)], ws=[1, 2, 9])
        seen.append({word for y in range(20) for word in [mem[y * 64 + x] for x in range(30)]})
    fourth = {word for row in levels[4] for word in row}
    assert seen[0] == fourth and len(seen[1] - fourth) > 20


def test_counters():
    """Raster.stats gives the counters by name; clear_stats sets them to 0.
    A triangle behind another one has its pixels counted, and none written."""
    mem = CountingMemory()
    model = rm.CachedRasterModel(mem)
    link = ModelLink(model)
    r = raster.Raster(link, 0, 64, 48)
    put_texture(mem, random_texture(random.Random(70), 16))
    r.clear_depth()
    nothing = dict.fromkeys(raster.COUNTERS, 0)
    assert r.stats() == nothing and raster.RAST_COUNTERS - raster.RAST == rm.TRIANGLES
    r.texture(TEX_AT, 16)
    quad(r, 0, 0, 16, 16, 0, 0, 16, 16)                        # 256 pixels, 4 blocks of texture
    assert r.stats() == {**nothing, "triangles": 2, "pixels": 256, "written": 256, "fetched": 4}
    r.triangle((0, 0, 9), (16, 0, 9), (0, 16, 9), color=5)     # behind the first: 120 pixels, none written
    assert r.stats() == {**nothing, "triangles": 3, "pixels": 376, "written": 256, "fetched": 4}
    put_texture(mem, random_texture(random.Random(71), 16), TEX_AT + 0x1000)
    r.texture(TEX_AT + 0x1000, 16)
    r.triangle((0, 0, 9), (16, 0, 9), (0, 16, 9), uvs=[(0, 0), (16, 0), (0, 16)])      # nor does it ask for a texel
    assert r.stats() == {**nothing, "triangles": 4, "pixels": 496, "written": 256, "fetched": 4}
    assert len(mem.log) == 256
    r.clear_stats()
    assert r.stats() == nothing
    r.triangle((0, 0, 0), (0, 0, 0), (0, 0, 0), color=5)       # no pixels: not sent at all
    r.triangle((100, 0, 0), (120, 0, 0), (100, 20, 0), color=5)   # off the surface: sent, and no pixel of it counts
    assert r.stats() == {**nothing, "triangles": 1}
    text = raster.stats_text({"triangles": 30, "pixels": 9000, "written": 4500, "fetched": 12,
                              "clocks": 500_000, "cache_clocks": 50_000}, 3, 0.05)
    assert "10.0 triangles, 3000 pixels of which 1500 written (50%" in text and "busy 2.00 ms a frame, 12.0%" in text
    assert "4.0 blocks fetched a frame, 0.20 ms a frame" in text and "(10% of the busy time)" in text


# ---- fog -----------------------------------------------------------------------
def raster_color(red, green, blue):
    """0..255 each, to the memory's 16 bits."""
    return (red >> 3) << 11 | (green >> 2) << 5 | (blue >> 3)


def test_fog():
    """Fog moves a pixel's colour towards the fog's by the amount that the
    table has for its depth: not at all for 0, all the way for 255, and
    between two entries evenly from one amount to the next. The sum is
    compared with exact fractions: the weight is the exact amount to within
    1/128, and the colour that share of the way, rounded down."""
    import pytest
    rng = random.Random(80)
    mem, model, link, r = setup(64, 48)
    r.depth(test=False, write=False)
    grey, fog = raster_color(100, 150, 200), raster_color(255, 255, 255)

    def drawn(depth, color=grey, **more):
        r.triangle((0, 0, depth), (4, 0, depth), (0, 4, depth), color=color, **more)
        return mem[0]

    # Off, and on with no fog anywhere: the colour as it is.
    r.fog(False, fog, [255] * 64)
    assert drawn(30000) == grey and not model.mode & rm.MODE_FOG
    r.fog(amounts=[0] * 64)
    assert drawn(30000) == grey and model.mode & rm.MODE_FOG and model.fog_color == fog
    # Nothing but fog: the fog's colour, whatever the pixel's own.
    r.fog(amounts=[255] * 64)
    assert {drawn(depth, rng.getrandbits(16)) for depth in (0, 1, 1023, 30000, 65535)} == {fog}
    # A table that grows: each part between the pixel's and the fog's, and
    # never further from the exact value than the two roundings allow.
    table = [min(255, 5 * n) for n in range(64)]
    r.fog(amounts=table)
    assert model.fog_table == table
    last = -1
    for depth in list(range(0, 65536, 257)) + [65535]:
        n, share = depth >> 10, Fraction((depth >> 2) & 255, 256)
        exact = table[n] + (table[min(n + 1, 63)] - table[n]) * share          # the amount, 0..255
        weight = rm.fog_weight(table, depth)
        assert abs(Fraction(weight, 256) - exact / 255) < Fraction(1, 128)
        parts = [mine + math.floor(Fraction((fogs - mine) * weight, 256))
                 for mine, fogs in zip(rm.expand565(grey), rm.expand565(fog))]
        got = drawn(depth)
        assert got == rm.to565(*parts, 0, 0, False), depth
        assert all(mine <= part <= 255 for mine, part in zip(rm.expand565(grey), parts)) and parts[0] >= last
        last = parts[0]
    assert rm.expand565(drawn(65535)) == (255, 255, 255)                       # entry 63 is 255 (5 * 63 = 315)
    # Beyond the last entry the amount stays; at an entry's own depth it is that entry's.
    assert rm.fog_weight(table, 63 * 1024) == rm.fog_weight(table, 65535) == 256
    assert [rm.fog_weight(table, n * 1024) for n in (0, 1, 20, 51)] == [0, 5, 100, 256]
    assert rm.fog_weight([0, 255] + [0] * 62, 512) == 127 == rm.fog_weight([255, 0] + [0] * 62, 512)     # both rounded down

    # Towards a darker colour too, and over a texture and shading.
    r.fog(color=0, amounts=[128] * 64)
    assert drawn(5, raster_color(255, 255, 255)) == raster_color(126, 126, 126)     # 255 - 255 * 129 / 256, rounded down
    put_texture(mem, [[raster_color(255, 255, 255)] * 16 for _ in range(16)])
    r.texture(TEX_AT, 16)
    r.fog(color=fog, amounts=[255] * 64)
    r.triangle((0, 0, 9), (4, 0, 9), (0, 4, 9), colors=[(10, 20, 30)] * 3, uvs=[(0, 0), (4, 0), (0, 4)])
    assert mem[0] == fog

    # A function of the depth for the amounts; and what is not a table.
    r.fog(amounts=lambda depth: (depth - 10240) / 10240)
    assert model.fog_table[:10] == [0] * 10 and model.fog_table[15] == 128 and model.fog_table[20:] == [255] * 44
    for wrong in ([0] * 63, [0] * 63 + [256], [0] * 65):
        with pytest.raises(ValueError):
            r.fog(amounts=wrong)
    # Colour and table stay when not given; mip levels are drawn without fog.
    before = list(model.fog_table)
    r.fog(False)
    r.fog()
    assert model.fog_table == before and model.fog_color == fog and model.mode & rm.MODE_FOG
    textures = raster.Textures(r, 0x8000)
    drawn_texture = textures.room(4)
    r.target(drawn_texture)
    r.fog(False)
    r.triangle((0, 0, 0), (8, 0, 0), (0, 8, 0), color=raster_color(8, 8, 8))
    r.fog(amounts=[255] * 64)                       # thick fog everywhere, from here on
    r.make_levels(drawn_texture)
    assert model.mode & rm.MODE_FOG and set(mem[drawn_texture.base + n] for n in range(21)) == {raster_color(8, 8, 8)}
    assert abs(raster.distance_at(raster.project((0, 0, 7.5))[2]) - 7.5) < 1e-9


def test_trilinear():
    """With trilinear filtering a pixel's texture colour is the weighted
    mean of two mip levels of the texture, its own level and the next, by
    the sixteenths that it is past its own; at the last level and below
    level 0 it is that one level. Compared with exact fractions, rounded
    down. The mip levels here are each one colour, so a pixel shows what it
    was mixed from."""
    rng = random.Random(95)
    mem, model, link, r = setup(64, 48)
    r.depth(test=False, write=False)
    colours = [raster_color(255, 0, 0), raster_color(0, 255, 0), raster_color(0, 0, 255),
               raster_color(255, 255, 255), raster_color(0, 0, 0)]
    put_levels(mem, [[[colours[level]] * (16 >> level)] * (16 >> level) for level in range(5)])
    r.texture(TEX_AT, 16, levels=True)

    def drawn(level, **more):
        r.mip(level=level)
        r.triangle((0, 0, 0), (4, 0, 0), (0, 4, 0), uvs=[(0, 0), (4, 0), (0, 4)], **more)
        return mem[0]

    def mix(own, smaller, sixteenths):
        return rm.to565(*[a + math.floor(Fraction((b - a) * sixteenths, 16))
                          for a, b in zip(rm.expand565(own), rm.expand565(smaller))], 0, 0, False)

    # Off: one mip level, the LOD's whole part; what is left over changes nothing.
    assert not model.mode & rm.MODE_TRILINEAR and not model.two_levels()
    assert [drawn(level) for level in (0, 0.5, 1, 1.9375, 4, 9)] == [colours[n] for n in (0, 0, 1, 1, 4, 4)]
    # On: so many sixteenths of the way from the one level to the next.
    r.trilinear()
    assert model.mode & rm.MODE_TRILINEAR and model.two_levels()
    for level in range(4):
        for sixteenths in range(16):
            assert drawn(level + sixteenths / 16) == mix(colours[level], colours[level + 1], sixteenths), (level, sixteenths)
    assert drawn(2) == colours[2]                                       # at a level: that level alone
    assert rm.expand565(drawn(0.5)) == (123, 125, 0)                    # half red, half green: 255 - 127.5, down; 127.5, down
    assert drawn(1.9375) == mix(colours[1], colours[2], 15) != colours[2]
    # No next level after the last, none before the first.
    assert [drawn(level) for level in (4, 4.5, 9, -0.0625, -3)] == [colours[n] for n in (4, 4, 4, 0, 0)]
    # Each mip level is filtered as it is alone, then the two are mixed; and
    # the pixel's own colour multiplies the result.
    r.filter()
    assert drawn(1.25) == mix(colours[1], colours[2], 4)
    r.filter(False)
    lit = [(part * (200 + 1)) >> 8 for part in rm.expand565(mix(colours[2], colours[3], 8))]
    assert rm.expand565(drawn(2.5, colors=[(200, 200, 200)] * 3)) == rm.expand565(rm.to565(*lit, 0, 0, False))

    # What is read: a texel of the pixel's own level, then one of the next;
    # one where there is no next; and one when it is off.
    def read_for_one_pixel(level):
        r.mip(level=level)
        mem.reads.clear()
        r.triangle((0, 0, 0), (1, 0, 0), (0, 2, 0), uvs=[(0, 0), (1, 0), (0, 2)])
        return mem.reads

    starts = [TEX_AT + sum((16 >> n) ** 2 for n in range(level)) for level in range(5)]
    assert read_for_one_pixel(1.5) == [starts[1], starts[2]]
    assert read_for_one_pixel(3) == [starts[3], starts[4]]             # (of which the second counts for nothing)
    assert read_for_one_pixel(4.5) == [starts[4], starts[4]]
    assert read_for_one_pixel(-1) == [starts[0], starts[0]]
    r.trilinear(False)
    assert read_for_one_pixel(1.5) == [starts[1]]
    # It needs the mip levels, and their use: without either, one level as before.
    r.trilinear()
    r.mip(False)
    r.triangle((0, 0, 0), (4, 0, 0), (0, 4, 0), uvs=[(0, 0), (40, 0), (0, 40)])
    assert mem[0] == colours[0] and not model.two_levels() and model.mode & rm.MODE_TRILINEAR
    r.mip()
    r.texture(TEX_AT, 16, levels=False)
    mem.reads.clear()
    r.triangle((0, 0, 0), (1, 0, 0), (0, 2, 0), uvs=[(0, 0), (1, 0), (0, 2)])
    assert mem.reads == [starts[0]] and not model.two_levels()
    r.texture(TEX_AT, 16, levels=True)

    # The triangle LOD that the library works out for a triangle. A pixel that
    # takes one mip level takes the nearest: where a pixel covers 2 texels,
    # level 1, and where 3.2 (LOD 1.68), level 2. Trilinear filtering wants
    # the LOD itself: level 1 alone at 2 texels, and two thirds of level 2
    # at 3.2.
    def levels_at(texels_per_pixel):
        r.mip()
        r.triangle((0, 0, 0), (8, 0, 0), (0, 8, 0), uvs=[(0, 0), (8 * texels_per_pixel, 0), (0, 8 * texels_per_pixel)])
        own, _next, sixteenths = rm.mip_levels(rm.Q_ONE, model.params[rm.P_LOD], 4)
        return own + sixteenths / 16

    assert abs(levels_at(2) - 1) <= 1 / 8 and abs(levels_at(3.2) - 1.68) <= 1 / 8 and abs(levels_at(8) - 3) <= 1 / 8
    r.trilinear(False)
    assert [int(levels_at(texels)) for texels in (2, 3.2, 8)] == [1, 2, 3]

    # In perspective, across a floor: trilinear filtering changes by small
    # steps where one mip level alone jumps. Along a row of the far half, no
    # two neighbours differ by more than a few 8-bit steps; with one level
    # they jump from one level's colour to the next's.
    def floor_row(trilinear):
        r.trilinear(trilinear)
        r.mip()
        r.triangle((0, 0, 0), (64, 0, 0), (0, 48, 0), uvs=[(0, 0), (300, 0), (0, 48)], ws=[1, 12, 1])
        return [rm.expand565(mem[x]) for x in range(2, 60)]

    def largest_step(row):
        return max(max(abs(a - b) for a, b in zip(here, there)) for here, there in zip(row, row[1:]))

    assert largest_step(floor_row(False)) == 255 and largest_step(floor_row(True)) <= 132
    assert len(set(floor_row(True))) > 3 * len(set(floor_row(False)))

    # The mip levels of a drawn texture are drawn from one level each,
    # whatever the mode; and the mode is as it was afterwards.
    textures = raster.Textures(r, 0x8000)
    drawn_texture = textures.room(4)
    r.target(drawn_texture)
    r.trilinear(False)
    r.triangle((0, 0, 0), (8, 0, 0), (0, 8, 0), color=raster_color(8, 8, 8))
    r.triangle((0, 0, 0), (2, 0, 0), (0, 2, 0), color=raster_color(248, 8, 8))     # one texel of another colour
    r.trilinear()
    mem.reads.clear()
    r.make_levels(drawn_texture)
    assert model.mode & rm.MODE_TRILINEAR
    assert all(drawn_texture.base <= addr < drawn_texture.base + 20 for addr in mem.reads) and len(mem.reads) == 4 * (4 + 1)
    assert mem[drawn_texture.base + 16] == raster_color(68, 8, 8) and mem[drawn_texture.base + 17] == raster_color(8, 8, 8)
    del rng


# ---- textures that are not square ----------------------------------------------------
SHAPES = [(8, 2), (2, 8), (16, 1), (1, 4), (64, 16), (4, 32), (2, 1), (1, 2), (32, 4)]


def size_word(width, height, levels=False):
    """What RAST_TEX_SIZE holds for a texture."""
    return (width.bit_length() - 1) | (height.bit_length() - 1) << 4 | (256 if levels else 0)


def test_not_square_pixel_for_texel():
    """A texture that is wider than high, or higher than wide, drawn at its
    own size: every pixel is its texel, filtered or not. Drawn over more
    than its size it repeats, across after its width and down after its
    height; and from far out in the texture just the same."""
    rng = random.Random(70)
    for width, height in SHAPES:
        texels = random_texture(rng, (width, height))
        for filtered in (False, True):
            for w in (None, 1, 0.37):
                mem, model, link, r = setup(width, height)
                put_texture(mem, texels)
                r.depth(test=False, write=False)
                r.texture(TEX_AT, (width, height), filter=filtered)
                assert link.read(raster.RAST_TEX_SIZE) == size_word(width, height)
                quad(r, 0, 0, width, height, 0, 0, width, height, w=w)
                assert sorted(mem.log) == [(y * width + x, texels[y][x]) for y in range(height) for x in range(width)]

                for far_u, far_v in ((0, 0), (40 * width, -24 * height)):
                    mem, model, link, r = setup(3 * width, 3 * height)
                    put_texture(mem, texels)
                    r.depth(test=False, write=False)
                    r.texture(TEX_AT, (width, height), filter=filtered)
                    quad(r, 0, 0, 3 * width, 3 * height, far_u - width, far_v - 2 * height, far_u + 2 * width, far_v + height, w=w)
                    assert sorted(mem.log) == [(y * 3 * width + x, texels[y % height][x % width])
                                               for y in range(3 * height) for x in range(3 * width)], f"{width} {height} {w}"


def test_not_square_filtered():
    """Half a texel off both ways every pixel is the mean of four texels:
    its own, the next to the right and the two below those, each wrapping
    around at its own side's length. In a texture one texel high the two
    below are the same two again (and so with one texel wide)."""
    rng = random.Random(72)
    for width, height in SHAPES:
        texels = random_texture(rng, (width, height))
        for w in (None, 3):
            mem, model, link, r = setup(width, height)
            put_texture(mem, texels)
            r.depth(test=False, write=False)
            r.texture(TEX_AT, (width, height), filter=True)
            quad(r, 0, 0, width, height, 0.5, 0.5, width + 0.5, height + 0.5, w=w)
            expected = [(y * width + x, mean565([texels[(y + dy) % height][(x + dx) % width] for dy in (0, 1) for dx in (0, 1)]))
                        for y in range(height) for x in range(width)]
            assert sorted(mem.log) == expected, f"{width} {height}"


def test_not_square_levels():
    """The mip levels of a texture that is not square: each half as wide
    and half as high, but not less than one, down to a single texel. Each
    level named and drawn at its own size gives its texels; the level goes
    by how many texels a pixel covers, the last one is the longer side's;
    and trilinear filtering of two is between them exactly."""
    assert raster.level_sizes((64, 16)) == [(64, 16), (32, 8), (16, 4), (8, 2), (4, 1), (2, 1), (1, 1)]
    assert raster.level_sizes((2, 8)) == [(2, 8), (1, 4), (1, 2), (1, 1)]
    assert raster.level_sizes(4) == [(4, 4), (2, 2), (1, 1)] and raster.level_sizes((8, 2), levels=False) == [(8, 2)]
    rng = random.Random(71)
    for width, height in SHAPES:
        levels = random_levels(rng, (width, height))
        assert len(levels) == max(width, height).bit_length()
        for level, picture in enumerate(levels):
            w, h = len(picture[0]), len(picture)
            for filtered in (False, True):
                mem, model, link, r = setup(w, h)
                put_levels(mem, levels)
                r.depth(test=False, write=False)
                r.texture(TEX_AT, (width, height), filter=filtered, levels=True)
                assert link.read(raster.RAST_TEX_SIZE) == size_word(width, height, True)
                r.mip(level=level)
                quad(r, 0, 0, w, h, 0, 0, width, height)
                assert sorted(mem.log) == [(y * w + x, picture[y][x]) for y in range(h) for x in range(w)], \
                    f"{width} {height} level {level}"

    # By the size on the screen: 8 x 8 pixels that show so many texels each way.
    for size, cases in (((64, 16), (((1, 1), 0), ((4, 1), 2), ((1, 4), 2), ((2, 2), 1), ((16, 4), 4), ((64, 64), 6),
                                    ((500, 500), 6), ((0.25, 0.25), 0))),
                        ((4, 32), (((1, 1), 0), ((8, 8), 3), ((32, 32), 5), ((500, 500), 5), ((16, 1), 4)))):
        for (across, down), level in cases:
            for filtered in (False, True):
                mem, model, link, r = setup(8, 8)
                put_levels(mem, indexed_with_lod(size))
                r.depth(test=False, write=False)
                r.texture(TEX_AT, size, filter=filtered, levels=True)
                quad(r, 0, 0, 8, 8, 0, 0, across * 8, down * 8)
                assert {value for _at, value in mem.log} == {level + 1} and len(mem.log) == 64, f"{size} {across} {down}"

    # Between two mip levels, each of one colour: trilinear filtering by sixteenths.
    colours = [rng.getrandbits(16) for _ in range(7)]
    one_colour = [[[colours[level]] * w] * h for level, (w, h) in enumerate(raster.level_sizes((64, 16)))]
    for sixteenths in range(0, 6 * 16 + 9, 7):
        mem, model, link, r = setup(8, 8)
        put_levels(mem, one_colour)
        r.depth(test=False, write=False)
        r.texture(TEX_AT, (64, 16), filter=True, levels=True)
        r.trilinear()
        r.mip(level=sixteenths / 16)
        quad(r, 0, 0, 8, 8, 0, 0, 64, 16)
        own, frac = min(sixteenths >> 4, 6), sixteenths & 15
        a, b = rm.expand565(colours[own]), rm.expand565(colours[min(own + 1, 6)])
        mix = rm.to565(*[x + (((y - x) * frac) >> 4) for x, y in zip(a, b)], 0, 0, False)
        assert {value for _at, value in mem.log} == {mix}, sixteenths


def test_not_square_where_texels_are():
    """Every texel of every level of every shape is where the model and
    the library say: in a row (or column) of squares, each in Morton order,
    one level after the other, and no word between them is left out. 64
    words in a row are a piece 8 x 8 of a picture that is 8 or more high,
    16 x 4 of one that is 4 high, and so on to 64 x 1."""
    import pytest
    for nu in range(9):
        for nv in range(9):
            width, height = 1 << nu, 1 << nv
            at, quick = 0, width * height > 4096
            for level, (w, h) in enumerate(raster.level_sizes((width, height))):
                assert rm.level_sides(nu, nv, level) == (w.bit_length() - 1, h.bit_length() - 1)
                assert rm.level_start(nu, nv, level) == at
                seen = set()
                for v in range(0, h, 7 if quick else 1):          # (the largest: every seventh row)
                    for u in range(w):
                        place = at + where_in(w, h, u, v)
                        assert rm.texel_place(nu, nv, level, u, v) == place == at + raster.place_in(w, h, u, v)
                        seen.add(place)
                assert quick or seen == set(range(at, at + w * h))
                at += w * h
            assert rm.pyramid_words(nu, nv) == at and raster.texture_room((width, height)) == -(-at // 64) * 64
            assert raster.texture_room((width, height), levels=False) == -(-width * height // 64) * 64
    assert rm.pyramid_words(8) == rm.pyramid_words(8, 8) == 87381 and rm.pyramid_words(8, 0) == 511
    assert [raster.texture_room(size) for size in ((256, 1), (64, 16), (8, 2), (1, 256))] == [512, 1408, 64, 512]

    for (width, height), piece in (((64, 16), (8, 8)), ((32, 8), (8, 8)), ((64, 4), (16, 4)), ((4, 64), (4, 16)),
                                   ((128, 2), (32, 2)), ((256, 1), (64, 1)), ((1, 128), (1, 64))):
        blocks = {}
        for v in range(height):
            for u in range(width):
                blocks.setdefault(where_in(width, height, u, v) // 64, []).append((u, v))
        for texels in blocks.values():
            us, vs = {u for u, _v in texels}, {v for _u, v in texels}
            assert (max(us) - min(us) + 1, max(vs) - min(vs) + 1, len(texels)) == (*piece, 64)

    # The library's words for a picture are those places' words; its
    # mip levels are means of four, or of two where a side is down to one.
    rng = random.Random(73)
    picture = random_texture(rng, (16, 4))
    words = raster.texture_words(picture, levels=False)
    assert len(words) == 64 and all(words[where_in(16, 4, u, v)] == picture[v][u] for v in range(4) for u in range(16))
    assert raster.texture_words(sum(picture, []), (16, 4), levels=False) == words
    assert raster.texture_words(picture)[:64] == words and len(raster.texture_words(picture)) == rm.pyramid_words(4, 2)
    red, blue = stored(255, 0, 0), stored(0, 0, 255)
    halves = raster.texture_words([[red] * 4 + [blue] * 4] * 2)
    assert halves[:16] == [red] * 8 + [blue] * 8 and halves[16:20] == [red, red, blue, blue] and halves[20:22] == [red, blue]
    assert [abs(part - want) <= 4 for part, want in zip(parts(halves[22]), (128, 0, 128))] == [True] * 3 and len(halves) == 23
    column = raster.texture_words([[red], [red], [blue], [blue]])
    assert column[:4] == [red, red, blue, blue] and column[4:6] == [red, blue] and len(column) == 7
    assert raster.texture_words([[0x1234] * 32] * 2) == [0x1234] * rm.pyramid_words(5, 1)
    for wrong in ((3, 4), (512, 1), (0, 4), (4, 0), 6, (8, 2.0)):
        with pytest.raises(ValueError):
            raster.sides(wrong)
    assert raster.sides(8) == (8, 8) and raster.sides((8, 2)) == (8, 2)


def test_not_square_drawn_and_placed():
    """Textures places a texture that is not square like any other, in as
    many words as it has texels; and one can be drawn: its words are where
    a texture's are, and make_levels draws its mip levels, each texel the
    mean of the four of the level before that it covers, or of the two
    where that level is one row or column."""
    import pytest
    rng = random.Random(74)
    mem, model, link, r = setup(64, 48, 0)
    textures = raster.Textures(r, 0x8000)
    strip = textures.add(random_texture(rng, (64, 2)), levels=False)
    assert strip[:3] == (0x8000, (64, 2), False) and textures.next == 0x8000 + 128
    banner = textures.add(random_texture(rng, (32, 8)))
    assert banner[:3] == (0x8080, (32, 8), True) and textures.next == 0x8080 + 384        # 256 + 64 + 16 + 4 + 2 + 1: 343
    assert dict.__getitem__(mem, banner.base + 256 + 64 + 16 + 4 + 2) is not None
    assert textures.room((16, 16)).size == 16
    for wrong in ((3, 4), (512, 2), 0):
        with pytest.raises(ValueError):
            textures.room(wrong)
    with pytest.raises(ValueError):
        r.texture(0x8000, (8, 3))
    r.texture(strip, filter=True)
    assert (model.tex1.base, model.tex1.nu, model.tex1.nv, model.tex1.levels) == (strip.base, 6, 1, False)
    r.texture(banner)
    assert (model.tex1.base, model.tex1.nu, model.tex1.nv, model.tex1.levels) == (banner.base, 5, 3, True)

    flush = (raster.RAST_CTRL - raster.RAST, raster.CTRL_FLUSH_TEX)
    for size in ((16, 4), (2, 8), (32, 1), (1, 4), (8, 16)):
        width, height = size
        mem, model, link, r = setup(64, 48, 0)
        textures = raster.Textures(r, 0x8000)
        first = textures.add(random_texture(rng, size), levels=False)
        drawn = textures.room(size)
        r.depth(test=False, write=False)
        r.filter(False)
        r.texture(first)
        r.target(drawn)
        assert (model.dst_base, model.dst_w, model.dst_h, bool(model.mode & rm.MODE_MORTON)) == (drawn.base, width, height, True)
        quad(r, 0, 0, width, height, 0, 0, width, height)
        words = width * height
        assert [mem[drawn.base + n] for n in range(words)] == [dict.__getitem__(mem, first.base + n) for n in range(words)]
        del link.sent[:]
        r.make_levels(drawn)
        copies = raster.level_sizes(size)[1:]
        assert link.sent.count(flush) == len(copies) + 1
        at, w, h = drawn.base, width, height
        level = [[mem[at + where_in(w, h, u, v)] for u in range(w)] for v in range(h)]
        for cw, ch in copies:
            at += w * h
            du, dv = w // cw, h // ch                 # 2, or 1 where that side was one texel already
            level = [[mean565([level[dv * v + j * (dv - 1)][du * u + i * (du - 1)] for j in (0, 1) for i in (0, 1)])
                      for u in range(cw)] for v in range(ch)]
            assert [[mem[at + where_in(cw, ch, u, v)] for u in range(cw)] for v in range(ch)] == level, f"{size}: {cw} x {ch}"
            w, h = cw, ch
        assert at + 1 == drawn.base + rm.pyramid_words(width.bit_length() - 1, height.bit_length() - 1)
        assert (model.dst_base, model.dst_w, model.dst_h) == (drawn.base, width, height) and r.morton
        assert (model.tex1.base, model.tex1.nu, model.tex1.nv, model.tex1.levels) \
            == (first.base, width.bit_length() - 1, height.bit_length() - 1, False)
        assert r._tex_size == size


# ---- the vertex buffer in the FPGA, and indexed triangles ----------------------
# (docs/vertex-buffer.md. Every test above has run in the "indexed" format
# too, each triangle as three vertices of its own; these are about what that
# format has more: vertices that triangles share, strips and fans, back-face
# culling.)
def indexed_setup(width=64, height=48, **more):
    mem = CountingMemory()
    model = rm.RasterModel(mem, **more)
    r = BufferRaster(ModelLink(model), 0, width, height)
    r.send_as("indexed")
    return mem, model, r


@once
def test_assembly_sorts_and_scales():
    """The sort is Python's, by y and then x, and says whether it reversed
    the triangle's winding; Q is 1/w moved left, by the same for all three,
    to just below 2**31; S and T are u and v times Q, to the nearest."""
    rng = random.Random(71)
    word = lambda: rng.choice([rng.getrandbits(16), rng.randint(-40, 40) & 0xFFFF, 0x7FFF, 0x8000])  # noqa: E731
    turned = 0
    for _ in range(20000):
        xys = [(word(), word()) for _ in range(3)]
        if rng.random() < 0.3:
            xys[rng.randrange(3)] = rng.choice(xys)                # two at one place
        if rng.random() < 0.3:
            xys[1] = (xys[1][0], xys[0][1])                        # two in one row
        order, swapped = rm.sort_by_y(xys)
        key = lambda i: (rm.signed16(xys[i][1]), rm.signed16(xys[i][0]), i)  # noqa: E731
        assert order == sorted(range(3), key=key)
        # Winding reversed or not: the sign of the area says so, where there is an area.
        area = lambda p, q, s: (q[0] - p[0]) * (s[1] - p[1]) - (s[0] - p[0]) * (q[1] - p[1])  # noqa: E731
        sent = [(rm.signed16(x), rm.signed16(y)) for x, y in xys]
        before, after = area(*sent), area(*(sent[i] for i in order))
        assert abs(before) == abs(after) and (before == after) == (not swapped or before == 0)
        turned += swapped
    assert 6000 < turned < 14000

    for _ in range(20000):
        bits = rng.randint(0, 32)
        ws = [rng.getrandbits(rng.randint(0, bits)) for _ in range(3)]
        qs = rm.scaled_q(ws)
        most = max(ws)
        if most >= 1 << 30:
            assert qs == ws
        elif most:
            n = 31 - most.bit_length()
            assert qs == [w << n for w in ws] and 1 << 30 <= max(qs) < 1 << 31
        else:
            assert qs == [0, 0, 0]

    seen = set()
    for _ in range(5000):
        mode = rng.choice([0, rm.MODE_SHADE]) | rng.choice([0, rm.MODE_TEXTURE]) | rng.choice([0, rm.MODE_PERSP]) | rng.choice([0, rm.MODE_MIP]) \
            | rng.choice([0, rm.MODE_PERSP_COLOR]) | rng.choice([0, rm.MODE_VERTEX_ALPHA])
        in_persp = mode & rm.MODE_SHADE and mode & rm.MODE_PERSP and mode & rm.MODE_PERSP_COLOR
        kept = [[rng.getrandbits(16) for _ in range(16)] for _ in range(3)]
        if rng.random() < 0.5:                                     # 1/w of any size, the three near each other or not
            for vert in kept:
                w = rng.getrandbits(rng.randint(1, 32))
                vert[rm.V_W:rm.V_W + 2] = [w & 0xFFFF, w >> 16]
        words, swapped = rm.assemble(kept, mode)
        order, was_swapped = rm.sort_by_y([(vert[0], vert[1]) for vert in kept])
        assert swapped == was_swapped
        a, b, c = (kept[i] for i in order)
        want = {}
        for k, vert in enumerate((a, b, c)):
            want.update({2 * k: vert[0], 2 * k + 1: vert[1], 19 + k: vert[2]})
            if mode & rm.MODE_SHADE and not in_persp:
                want.update({25 + 2 * k: vert[3], 26 + 2 * k: vert[4]})
            if mode & rm.MODE_TEXTURE and not mode & rm.MODE_PERSP:
                want.update({43 + 2 * k: vert[5], 44 + 2 * k: vert[6], 49 + 2 * k: vert[7], 50 + 2 * k: vert[8]})
        if mode & rm.MODE_TEXTURE and mode & rm.MODE_PERSP:
            both = lambda vert, at: vert[at] | vert[at + 1] << 16  # noqa: E731
            qs = rm.scaled_q([both(vert, 9) for vert in (a, b, c)])
            for k, (vert, q) in enumerate(zip((a, b, c), qs)):
                for place, at in ((43, 5), (49, 7)):
                    exact = Fraction(rm.signed32(both(vert, at)) * q, 1 << 28)
                    whole = math.floor(exact + Fraction(1, 2)) & 0xFFFFFFFF
                    want.update({place + 2 * k: whole & 0xFFFF, place + 2 * k + 1: whole >> 16})
                want.update({55 + 2 * k: q & 0xFFFF, 56 + 2 * k: q >> 16})
        if in_persp:                  # each colour times Q, 2**8 less than all the way back; Q without texture too
            both = lambda vert, at: vert[at] | vert[at + 1] << 16  # noqa: E731
            qs = rm.scaled_q([both(vert, 9) for vert in (a, b, c)])
            for k, (vert, q) in enumerate(zip((a, b, c), qs)):
                parts = [(25, vert[3] >> 8), (31, vert[3] & 255), (37, vert[4] & 255)]
                for place, part in parts + ([(74, vert[4] >> 8)] if mode & rm.MODE_VERTEX_ALPHA else []):
                    whole = math.floor(Fraction(part * q, 256) + Fraction(1, 2)) & 0xFFFFFFFF
                    want.update({place + 2 * k: whole & 0xFFFF, place + 2 * k + 1: whole >> 16})
                want.update({55 + 2 * k: q & 0xFFFF, 56 + 2 * k: q >> 16})
        assert words == want
        if not in_persp:
            assert len(words) == rm.list_length(mode | rm.MODE_SETUP)
        seen.add((bool(in_persp), len(words)))
    assert seen == {(False, n) for n in (9, 15, 21, 27, 33)} | {(True, n) for n in (33, 39, 45, 51)}


@once
def test_vertex_buffer_registers():
    """Which words a vertex has, by the mode; where the next word goes; the
    vertex after 255 is 0; what RAST_PRIM keeps, and how the library finds
    out whether a design has a vertex buffer."""
    model = rm.RasterModel({})
    shade, texture, persp = rm.MODE_SHADE, rm.MODE_TEXTURE, rm.MODE_PERSP
    for mode, places in ((0, [0, 1, 2]), (shade, [0, 1, 2, 3, 4]), (texture, [0, 1, 2, 5, 6, 7, 8]),
                         (persp, [0, 1, 2]), (texture | persp, [0, 1, 2, 5, 6, 7, 8, 9, 10]),
                         (shade | texture, list(range(9))), (shade | texture | persp, list(range(11)))):
        model.write(rm.MODE, mode)
        model.write(rm.VTX_ADDR, 0x1FE)                           # eight bits of it: 254
        for number in (254, 255, 0, 1):
            before = list(model.vertices[number])
            for n, place in enumerate(places):
                assert model.read(rm.VTX_ADDR) == place << 8 | number
                model.write(rm.VTX_DATA, before[place] ^ (0xA000 + n))
            assert [(at, word ^ before[at]) for at, word in enumerate(model.vertices[number]) if word != before[at]] \
                == [(place, 0xA000 + n) for n, place in enumerate(places)]
        assert model.read(rm.VTX_ADDR) == 2
    # The mode changed within a vertex: the place goes on from where it is,
    # and a place beyond the mode's last is the vertex's last.
    model.write(rm.MODE, shade | texture | persp)
    model.write(rm.VTX_ADDR, 7)
    for _ in range(4):
        model.write(rm.VTX_DATA, 1)
    assert model.read(rm.VTX_ADDR) == 4 << 8 | 7
    model.write(rm.MODE, 0)
    model.write(rm.VTX_DATA, 2)
    assert model.read(rm.VTX_ADDR) == 8
    # VTX_ADDR in the middle of a vertex: that vertex's first word again.
    model.write(rm.VTX_DATA, 3)
    model.write(rm.VTX_ADDR, 8)
    assert model.read(rm.VTX_ADDR) == 8

    for value in (0, 1, 2, 3, 5, 0xA, 0xF, 0xFFFFFFF0, 0x1234567F):
        model.write(rm.PRIM, value)
        assert model.read(rm.PRIM) == value & 0xF


def grid(across, down, width, height, rng=None, z=lambda x, y: 100):
    """Vertices of a grid of `across` by `down` squares over a surface, row by
    row ((across + 1) * (down + 1) of them, moved about a little with `rng`),
    and for each square its two triangles as three indices each, all with
    the same winding."""
    points = []
    for j in range(down + 1):
        for i in range(across + 1):
            x, y = i * width / across, j * height / down
            if rng:
                x, y = x + rng.uniform(-0.3, 0.3) * width / across, y + rng.uniform(-0.3, 0.3) * height / down
            points.append((x, y, z(x, y)))
    at = lambda i, j: j * (across + 1) + i  # noqa: E731
    triangles = []
    for j in range(down):
        for i in range(across):
            triangles += [(at(i, j), at(i + 1, j), at(i, j + 1)), (at(i + 1, j), at(i + 1, j + 1), at(i, j + 1))]
    return points, triangles


def grid_strips(across, down):
    """The same grid as strips, one for each row of squares: the indices of
    each. Its triangles are the grid's, with the same vertices in another
    order: a strip begins top left, bottom left, top right, so its winding
    is the opposite of the grid's triangles'."""
    at = lambda i, j: j * (across + 1) + i  # noqa: E731
    return [[at(i, j + k) for i in range(across + 1) for k in (0, 1)] for j in range(down)]


@once
def test_strips_and_fans_are_their_triangles():
    """A grid whose vertices are loaded into the vertex buffer once and
    drawn as strips; as an indexed triangle list; and each triangle sent by
    itself, in the "unindexed" format: the same picture, write for write. And
    a fan. Depth and colour and a texture without perspective, where the
    per-vertex values as sent are the values as given."""
    rng = random.Random(72)
    width, height, across, down = 64, 48, 7, 5
    for n in range(12):
        points, triangles = grid(across, down, width, height, rng, z=lambda x, y: rng.randrange(65536))
        colors = [random_colours(rng)[0] for _ in points] if n % 3 else None
        uvs = [(rng.uniform(-40, 80), rng.uniform(-40, 80)) for _ in points] if n % 2 else None
        first = rng.choice([0, 3, 250])                    # (250: the indices go round past 255)
        color = rng.getrandbits(16)

        def made(way):
            mem, model, r = indexed_setup(width, height)
            picture = raster.texture_crate(32)
            for at, word in enumerate(raster.texture_words(picture)):
                dict.__setitem__(mem, 0x10000 + at, word)
            r.texture(0x10000, 32, levels=n % 4 == 3)
            r.dither(n % 5 == 0)
            r.clear_depth()
            del r.link.sent[:]
            if way == "unindexed":
                r.send_as("unindexed")
                for three in triangles:
                    more = {"colors": [colors[k] for k in three]} if colors else {"color": color}
                    if uvs:
                        more["uvs"] = [uvs[k] for k in three]
                    r.triangle(*(points[k] for k in three), **more)
            else:
                r.load_vertices(first, points, colors, uvs)
                if way == "strips":
                    for strip in grid_strips(across, down):
                        r.draw_indexed([first + k for k in strip], "strip", color=color)
                else:
                    r.draw_indexed([first + k for three in triangles for k in three], color=color)
            return mem, model, len(r.link.sent)

        (mem_a, model_a, sent_a), (mem_b, model_b, sent_b), (mem_c, model_c, sent_c) = made("unindexed"), made("list"), made("strips")
        # (A strip's triangles come in the list's order here, and their vertices are sorted: write for write.)
        assert mem_a == mem_b == mem_c and mem_a.log == mem_b.log == mem_c.log and len(mem_a.log) >= width * height - 200
        assert model_a.depth == model_b.depth == model_c.depth
        assert model_a.counters == model_b.counters == model_c.counters and model_a.counters[rm.TRIANGLES] == 2 * across * down
        assert sent_a > 1.7 * sent_b and sent_b > sent_c    # the words on the line

    # A fan: the vertices of a polygon around its first one.
    for n in range(20):
        count = rng.randint(3, 12)
        middle = (rng.uniform(10, 50), rng.uniform(10, 40), rng.randrange(65536))
        rim = [(middle[0] + 30 * math.cos(k * 6.283 / count), middle[1] + 30 * math.sin(k * 6.283 / count), rng.randrange(65536))
               for k in range(count)]
        points = [middle] + rim
        colors = [random_colours(rng)[0] for _ in points]
        numbers = list(range(count + 1)) + ([1] if n % 2 else [])     # all the way round, or not

        def fan(way):
            mem, model, r = indexed_setup(width, height)
            r.clear_depth()
            if way == "unindexed":
                r.send_as("unindexed")
                for at in range(len(numbers) - 2):
                    three = (0, numbers[at + 1], numbers[at + 2])
                    r.triangle(*(points[k] for k in three), colors=[colors[k] for k in three])
            else:
                r.load_vertices(40, points, colors)
                assert r.draw_indexed([40 + k for k in numbers], "fan") == len(numbers) - 2
            return mem, model

        (mem_a, model_a), (mem_b, model_b) = fan("unindexed"), fan("fan")
        assert mem_a == mem_b and mem_a.log == mem_b.log and model_a.depth == model_b.depth and len(mem_a.log) > 300
        assert model_a.counters == model_b.counters


@once
def test_primitive_restart():
    """Indices that do not make a triangle are discarded when RAST_PRIM is
    written, and when an index comes with primitive restart; and not
    otherwise, whatever else is written in between."""
    def drawn(writes, topology=0):
        mem, model, r = indexed_setup(32, 24)
        r.depth(test=False, write=False)
        r.load_vertices(0, [(1, 1, 0), (30, 2, 0), (3, 22, 0), (28, 20, 0), (15, 12, 0)])
        model.write(rm.PRIM, topology)
        for write in writes:
            if isinstance(write, tuple):
                model.write(*write)
            else:
                model.write(rm.INDEX, write)
        return model.counters[rm.TRIANGLES], sorted(mem)

    restart = rm.INDEX_RESTART
    one, pixels = drawn([0, 1, 2])
    assert one == 1 and len(pixels) > 200
    assert drawn([0, 1, 2, 3, 4]) == (1, pixels) and drawn([0, 1, 2, 3, 4, 0])[0] == 2
    assert drawn([3, 4, 0 | restart, 1, 2]) == (1, pixels) and drawn([3, 4, (rm.PRIM, 0), 0, 1, 2]) == (1, pixels)
    assert drawn([3, 4, 0, 1, 2])[0] == 1 and drawn([3, 4, 0, 1, 2])[1] != pixels
    # Other registers in between change nothing; nor does the upper half of an index word, but for bit 15.
    assert drawn([0, (rm.CTRL, 0), 0x7F01, (rm.COLOR, 0xFFFF), (rm.VTX_ADDR, 9), 2]) == (1, pixels)
    # A strip goes on until it is restarted; so does a fan.
    assert drawn([0, 1, 2, 3, 4], topology=1)[0] == 3 and drawn([0, 1, 2, 3 | restart, 4], topology=1)[0] == 1
    assert drawn([0, 1, 2, 3, 4], topology=2)[0] == 3 and drawn([0, 1, 2, 3 | restart, 4, 0, 1], topology=2)[0] == 3
    assert drawn([0, 1, 2, 0, 1, 2], topology=3) == (2, pixels)          # topology 3 is a list
    # With mip levels too the indices are only indices.
    def with_levels(writes, topology):
        mem, model, r = indexed_setup(32, 24)
        r.texture(0x10000, 16, levels=True)
        r.load_vertices(0, [(1, 1, 0), (30, 2, 0), (3, 22, 0), (28, 20, 0), (15, 12, 0)], uvs=[(0, 0), (16, 0), (0, 16), (16, 16), (8, 8)])
        model.write(rm.MODE, model.mode | rm.MODE_MIP)
        model.write(rm.PRIM, topology)
        for write in writes:
            model.write(rm.INDEX, write)
        return model.counters[rm.TRIANGLES]

    assert with_levels([0, 1], 0) == 0 and with_levels([0, 1, 2], 0) == 1 and with_levels([0, 1, 2, 3, 4, 0], 0) == 2
    assert with_levels([0, 1, 2, 3, 4], 1) == with_levels([0, 1, 2, 3, 4], 2) == 3


@once
def test_culling_by_winding():
    """With RAST_PRIM's bit 2 (back-face culling) a triangle is drawn only
    if its vertices, in index order, have the right winding on the screen:
    as the sign of its area says. A strip's triangles all count as having
    the winding of its first. Culled is not drawn and not counted."""
    rng = random.Random(73)
    width, height = 64, 48
    seen = {True: 0, False: 0}
    for n in range(400):
        tri = random_triangle(rng, width, height)
        a, b, c = (sub(v) for v in tri)
        clockwise = area2(a, b, c) > 0              # on a screen whose y goes down
        got = {}
        for cull in (None, "cw", "ccw"):
            mem, model, r = indexed_setup(width, height)
            r.clear_depth()
            r.load_vertices(n % 250, tri)
            r.draw_indexed([n % 250, n % 250 + 1, n % 250 + 2], cull=cull)
            got[cull] = (len(mem.log), model.counters[rm.TRIANGLES], model.culled)
        if got[None][0] == 0:
            continue                                # no pixels either way
        nothing = (0, 0, 1)
        assert got[None][1:] == (1, 0)
        assert got["cw"] == (nothing if clockwise else got[None]), f"{tri}"
        assert got["ccw"] == (got[None] if clockwise else nothing), f"{tri}"
        seen[clockwise] += 1
    assert min(seen.values()) > 100

    # A grid as strips, its winding reversed or not: all of it or none of it.
    points, triangles = grid(5, 4, width, height)
    mirrored = [(width - x, y, z) for x, y, z in points]
    for verts, way in ((points, "cw"), (mirrored, "ccw")):
        for kind in ("strips", "list", "fans"):
            for cull in ("cw", "ccw", None):
                mem, model, r = indexed_setup(width, height)
                r.clear_depth()
                r.load_vertices(0, verts)
                if kind == "strips":
                    for strip in grid_strips(5, 4):
                        r.draw_indexed(strip, "strip", cull)
                elif kind == "list":
                    r.draw_indexed([k for three in triangles for k in three], "list", cull)
                else:                               # each square as a fan of its four vertices
                    for a, b, c in triangles[0::2]:
                        r.draw_indexed([a, b, b + 6, c], "fan", cull)
                drawn = model.counters[rm.TRIANGLES]
                # (The strips have the opposite winding to the list's triangles and the fans: see grid_strips.)
                out = cull is not None and (cull == way) != (kind == "strips")
                assert (drawn, model.culled) == ((0, 40) if out else (40, 0)), (way, kind, cull)
                assert len(mem.log) == (0 if out else width * height)


@once
def test_triangle_culls_like_the_fpga():
    """triangle(cull=) decides on the PC, in every submission format, what
    the FPGA decides for draw_indexed(cull=): the same triangles are left
    out. One that is culled is not sent at all; one that is not is drawn as
    it is without culling."""
    rng = random.Random(79)
    width, height = 64, 48
    seen = {True: 0, False: 0}
    for n in range(300):
        tri = random_triangle(rng, width, height)
        for cull in ("cw", "ccw"):
            # The FPGA's verdict: the three as indexed vertices.
            mem, model, r = indexed_setup(width, height)
            r.clear_depth()
            r.load_vertices(0, tri)
            r.draw_indexed([0, 1, 2], cull=cull)
            if model.rejected:
                continue                            # no pixels: the FPGA does not get as far as the winding
            culled = model.culled == 1
            for fmt in raster.FORMATS:
                logs = {}
                for way in (None, cull):
                    mem, model, r = indexed_setup(width, height)
                    r.send_as(fmt)
                    r.clear_depth()
                    sent = r.triangle(*tri, color=0x1234, cull=way)
                    logs[way] = (list(mem.log), model.counters[rm.TRIANGLES], model.indexed_count, model.read(rm.PARAM), sent)
                if culled:
                    assert logs[cull] == ([], 0, 0, 0, False), (tri, cull, fmt)
                else:
                    assert logs[cull] == logs[None], (tri, cull, fmt)
            seen[culled] += 1
    assert min(seen.values()) > 100

    mem, model, r = indexed_setup(width, height)
    with pytest.raises(ValueError):
        r.triangle((2, 2, 1), (38, 2, 1), (2, 28, 1), cull="back")
    # Three on a line have no winding: not culled here, and no pixels anyway.
    for cull in ("cw", "ccw"):
        r.triangle((2, 2, 1), (10, 10, 1), (20, 20, 1), cull=cull)
    assert mem.log == []


@once
def test_indexed_triangles_in_perspective():
    """A mesh of vertices loaded once, each with its own distance, far from
    the near plane or close to it: every pixel shows the texel that the
    surface has there, as for triangles sent one by one. And with mip levels
    it is the same picture as a strip, as a list and one triangle at a
    time."""
    rng = random.Random(74)
    width, height, size = 48, 36, 32
    texels = smooth_texture(size)
    checked = 0
    for n in range(40):
        across, down = rng.randint(1, 4), rng.randint(1, 3)
        points, triangles = grid(across, down, width, height, rng)
        spread = rng.choice([20, 80, 300])
        uvs = [(rng.randint(-spread, spread), rng.randint(-spread, spread)) for _ in points]
        # Distances: all of the mesh up to `away` times the near plane's distance, and its own vertices up to `far` apart.
        away, far = rng.choice([1, 1, 7, 100, 3000]), rng.choice([1.5, 4, 30])
        ws = [away * rng.uniform(1, far) for _ in points]
        pictures = []
        for way in ("strips", "list", "one by one"):
            mem, model, r = indexed_setup(width, height)
            put_texture(mem, texels)
            r.depth(test=False, write=False)
            r.texture(TEX_AT, size, levels=n % 2 == 1)
            r.near_plane(0.5 if n % 3 else 1)
            r.load_vertices(0, points, uvs=uvs, ws=ws)
            if way == "strips":
                for strip in grid_strips(across, down):
                    r.draw_indexed(strip, "strip")
            elif way == "list":
                r.draw_indexed([k for three in triangles for k in three])
            else:
                for three in triangles:
                    r.draw_indexed(three)
            pictures.append((dict(mem), mem.log))
            assert model.counters[rm.TRIANGLES] == len(triangles)
        assert pictures[0] == pictures[1] == pictures[2]
        if n % 2:
            continue                                # (with mip levels the texels are a smaller level's)
        mem, log = pictures[0]
        owner = {}
        for three in triangles:                     # which triangle has a pixel: by its centre
            a, b, c = (sub(points[k]) for k in three)
            for x, y in covered(a, b, c, width, height):
                owner[y * width + x] = three
        for at, value in log:
            three = owner[at]
            a, b, c = (sub(points[k]) for k in three)
            u, v = (surface_at(a, b, c, [uvs[k][part] for k in three], [ws[k] for k in three], at % width, at // width)
                    for part in (0, 1))
            if min(u % 1, -u % 1, v % 1, -v % 1) > Fraction(1, 8):
                assert value == texels[math.floor(v) % size][math.floor(u) % size], f"mesh {n}, pixel {at}"
                checked += 1
    assert checked > 10000


@once
def test_what_load_vertices_and_draw_indexed_refuse():
    mem, model, r = indexed_setup()
    with pytest.raises(ValueError):
        r.draw_indexed([0, 1, 2])                                           # not loaded
    r.load_vertices(0, [(0, 0, 0), (9, 0, 0), (0, 9, 0)])
    assert r.draw_indexed([0, 1]) == 0 and r.draw_indexed([0, 1, 2]) == 1 and r.draw_indexed([0, 1, 2, 0], "strip") == 2
    with pytest.raises(ValueError):
        r.draw_indexed([0, 1, 3])
    with pytest.raises(ValueError):
        r.load_vertices(0, [(0, 0, 0)], colors=[(1, 2, 3), (4, 5, 6)])      # one for each
    with pytest.raises(ValueError):
        r.load_vertices(0, [(0, 0, 0)], colors=[(1, 2, 256)])
    with pytest.raises(ValueError):
        r.load_vertices(0, [(3000, 0, 0)])
    with pytest.raises(ValueError):
        r.load_vertices(0, [(0, 0, 0)], uvs=[(0, 0)], ws=[0.5])              # nearer than the near plane
    with pytest.raises(ValueError):
        r.load_vertices(0, [(0, 0, 0)], uvs=[(2049, 0)], ws=[1])             # in perspective: within 2,048 texels
    r.load_vertices(0, [(0, 0, 0)], uvs=[(2049, 0)])                         # without, further
    r.near_plane(0.25)
    r.load_vertices(0, [(0, 0, 0)], uvs=[(2048, -2048)], ws=[0.25])
    assert model.vertices[0][9:11] == [0, 0x8000]                       # 2**31 at the near plane
    with pytest.raises(ValueError):
        r.near_plane(0)


class CountingLink(ModelLink):
    """A ModelLink that adds up the bytes its writes are on the serial line
    (sw/host/hostlink.py): seven for a register, five for a block of words
    to one register and two for each word."""

    def __init__(self, model):
        super().__init__(model)
        self.bytes = 0

    def write(self, addr, value):
        self.bytes += 7
        super().write(addr, value)

    def write_block(self, addr, values):
        self.bytes += 5 + 2 * len(values) - 7 * len(values)
        super().write_block(addr, values)


@once
def test_the_demo_s_solids_share_their_vertices():
    """The demo's scene, sent as vertices with their attributes and as a
    vertex buffer and its indices: the same triangles, and the same pixels
    drawn. Without a texture the very same picture. With one, in
    perspective and with trilinear filtering, a pixel in three is a step of
    its colour's 32 off and one in a hundred more than two: Q's scale is
    then the one the FPGA finds for a triangle's three vertices in the
    vertex buffer, up to twice the PC's or half of it, and what is rounded
    (the texture coordinates, the LOD) is rounded a little differently. And
    fewer bytes: by a fifth for a ball in colours only, whose vertices are
    each in five or six faces, and by a third and more for one with a
    texture."""
    W, H, TEX = 320, 240, 32

    def frames(way, textured, third, ticks):
        mem = CountingMemory()
        model = rm.RasterModel(mem, W * H)
        link = CountingLink(model)
        r = raster.Raster(link, 0, W, H)
        r.send_as(way)
        r.dither(True)
        r.filter(True)
        r.trilinear(True)
        shapes = [(raster.cube(), (255, 250, 240), 1.25, (0.0, 0.0, 6.5), (0.011, 0.017, 0.005), False),
                  (raster.octahedron(), (255, 255, 255), 2.2, (0.0, 0.0, 6.5), (-0.013, 0.008, 0.019), False),
                  (third, (255, 255, 255), 0.55, None, (0.03, 0.02, 0.01), True)]
        for at, word in enumerate(raster.texture_words(raster.texture_tiles(TEX))):     # with its mip levels
            dict.__setitem__(mem, 2 * W * H + at, word)
        out = []
        for tick in ticks:
            for addr in range(W * H):
                mem.pop(addr, None)
            r.clear_depth()
            sent, drawn, left_out, near_side = link.bytes, model.read(rm.TRIANGLES), model.culled, 0
            if textured:
                r.texture(2 * W * H, TEX, levels=True)
            for shape, colour, size, centre, turn, round_ in shapes:
                centre = centre or (2.6 * math.cos(tick * 0.02), 0.8 * math.sin(tick * 0.031), 6.5 + 2.6 * math.sin(tick * 0.02))
                near_side += raster.draw_solid(r, shape, colour, size, centre, tuple(tick * t for t in turn), True, round_,
                                               TEX if textured else None, True)
            if textured:
                near_side += raster.draw_floor(r, TEX, True, slide=tick * 0.02)
                near_side += raster.draw_frieze(r, (TEX, TEX), True, slide=tick * 0.4)
            out.append((link.bytes - sent, model.read(rm.TRIANGLES) - drawn, model.culled - left_out, near_side,
                        {addr: mem[addr] for addr in range(W * H) if addr in mem}))
        return out

    def a_step_off(a, b):
        """Pixels that differ, and those that differ by more than two steps of a colour's 32."""
        differ = [(a[addr], b[addr]) for addr in a if a[addr] != b[addr]]
        far = [1 for x, y in differ if any(abs((x >> at & 31) - (y >> at & 31)) > 2 for at in (0, 6, 11))]
        return len(differ), len(far)

    for textured, third, ticks, least in ((False, raster.icosahedron(), (0, 400), 1.0), (True, raster.icosahedron(), (77,), 1.0),
                                          (False, raster.ball(), (77, 1234), 1.2), (True, raster.ball(), (400,), 1.4)):
        for values, kept in zip(frames("unindexed", textured, third, ticks), frames("indexed", textured, third, ticks)):
            (bytes_values, drawn_values, _none, near_values, picture_values) = values
            (bytes_kept, drawn_kept, left_out, near_kept, picture_kept) = kept
            faces = len(third[1])
            assert drawn_values == near_values == near_kept and abs(drawn_kept - drawn_values) <= 1
            whole = not textured or faces > 20                              # (the solid of 20 faces has texture coordinates of its own for each face)
            assert 0.3 * faces <= left_out <= 0.7 * faces if whole else left_out == 0     # the far side, culled by the model
            assert picture_kept.keys() == picture_values.keys() or drawn_kept != drawn_values
            differ, far = a_step_off(picture_kept, picture_values)
            if textured:
                assert differ < 0.4 * len(picture_values) and far < 0.01 * len(picture_values), (differ, far)
            else:
                assert differ == 0
            assert bytes_values >= least * bytes_kept, (bytes_values, bytes_kept)


def test_blend():
    """A blended pixel is mixed with what the memory has at its place: the
    BLEND register's alpha: that share of the pixel and the rest of what is there, or
    that share added to what is there. Compared with exact fractions,
    rounded down. Each blended pixel that is drawn is read once, before it
    is written; one that fails the depth test is not read."""
    rng = random.Random(90)
    mem, model, link, r = setup(64, 48)
    r.depth(test=False, write=False)

    def drawn(there, color, **more):
        dict.__setitem__(mem, 0, there)
        r.triangle((0, 0, 0), (1, 0, 0), (0, 2, 0), color=color, **more)     # the pixel at 0, 0 alone
        return mem[0]

    white, black = 0xFFFF, 0
    some = [white, black, raster_color(100, 150, 200), raster_color(8, 252, 16)] + [rng.getrandbits(16) for _ in range(12)]
    # Off: the pixel alone, whatever the alpha, and nothing is read.
    assert model.read(rm.BLEND) == rm.BLEND_RESET == 255
    r.blend(False, 0)
    assert drawn(0x1234, 0xABCD) == 0xABCD and model.dst_reads == [] and model.read(rm.BLEND) == 0
    # On. All of the pixel: the pixel exactly. None of it: what was there exactly.
    r.blend(True, 255)
    assert model.read(rm.BLEND) == rm.BLEND_ON | 255
    assert all(drawn(there, color) == color for there in some for color in some)
    assert len(model.dst_reads) == len(some) ** 2 and set(model.dst_reads) == {0}
    r.blend(alpha=0)
    assert all(drawn(there, color) == there for there in some for color in some)
    # In between: each part that share of the way from what is there to the pixel's.
    for alpha in (128, 127, 1, 254, 64, 200):
        r.blend(alpha=alpha)
        weight = Fraction(alpha + (alpha >> 7), 256)
        assert abs(weight - Fraction(alpha, 255)) < Fraction(1, 128)
        for there in some:
            for color in some:
                parts = [was + math.floor((mine - was) * weight)
                         for mine, was in zip(rm.expand565(color), rm.expand565(there))]
                assert drawn(there, color) == rm.to565(*parts, 0, 0, False), (alpha, there, color)
                assert all(min(mine, was) <= part <= max(mine, was)
                           for part, mine, was in zip(parts, rm.expand565(color), rm.expand565(there)))
    r.blend(alpha=128)
    assert rm.expand565(drawn(black, white)) == (132, 130, 132)          # 255 * 129 / 256 = 128.5: 128, cut to 5, 6, 5 bits
    assert rm.expand565(drawn(white, black)) == (123, 125, 123)          # 255 - 128.5 = 126.5: 126 (rounded down), cut likewise

    # Added: what is there plus that share of the pixel, and no further than white.
    r.blend(alpha=255, add=True)
    assert model.read(rm.BLEND) == rm.BLEND_ON | rm.BLEND_ADD | 255
    assert drawn(raster_color(64, 64, 64), raster_color(32, 128, 8)) == rm.to565(66 + 33, 65 + 130, 66 + 8, 0, 0, False)
    assert drawn(raster_color(200, 200, 200), raster_color(200, 16, 200)) == rm.to565(255, 203 + 16, 255, 0, 0, False)
    assert all(drawn(there, black) == there and drawn(there, white) == white for there in some)
    r.blend(alpha=128, add=True)
    for there in some:
        for color in some:
            parts = [min(255, was + math.floor(mine * Fraction(129, 256)))
                     for mine, was in zip(rm.expand565(color), rm.expand565(there))]
            assert drawn(there, color) == rm.to565(*parts, 0, 0, False)
    r.blend(alpha=0, add=True)
    assert all(drawn(there, color) == there for there in some for color in some)
    # Adding is switched off with the blending, and does nothing without it.
    r.blend(False, 128)
    assert model.read(rm.BLEND) == 128
    model.write(rm.BLEND, rm.BLEND_ADD | 128)
    before = len(model.dst_reads)
    assert drawn(0x1234, 0xABCD) == 0xABCD and len(model.dst_reads) == before
    model.write(rm.BLEND, 128)

    # The mixing comes after shading, texture and fog, and before the dithering.
    put_texture(mem, [[raster_color(255, 255, 255)] * 16 for _ in range(16)])
    r.texture(TEX_AT, 16)
    r.fog(True, black, [128] * 64)
    r.blend(True, 128)
    dict.__setitem__(mem, 0, white)
    r.triangle((0, 0, 9), (1, 0, 9), (0, 2, 9), colors=[(200, 200, 200)] * 3, uvs=[(0, 0), (4, 0), (0, 4)])
    shaded = 200                              # white texture times 200
    fogged = shaded + math.floor((0 - shaded) * Fraction(129, 256))
    assert rm.expand565(mem[0]) == rm.expand565(rm.to565(*[255 + math.floor((fogged - 255) * Fraction(129, 256))] * 3, 0, 0, False))
    r.fog(False)
    r.dither()
    r.blend(True, 255)
    for x, y in ((0, 0), (1, 0), (0, 1), (1, 1), (2, 3), (3, 2)):
        r.blend(False)
        r.triangle((x, y, 0), (x + 1, y, 0), (x, y + 2, 0), colors=[(100, 100, 100)] * 3)
        alone = mem[x + 64 * y]
        r.blend(True, 255)
        r.triangle((x, y, 0), (x + 1, y, 0), (x, y + 2, 0), colors=[(100, 100, 100)] * 3)
        assert mem[x + 64 * y] == alone      # 8 bits a part are mixed, then the dithering number added: not twice, not before
    r.dither(False)

    # What fails the depth test is neither read nor written; what is drawn is read once, in order.
    r.depth()
    r.clear_depth()
    r.blend(False)
    r.triangle((0, 0, 100), (8, 0, 100), (0, 8, 100), color=raster_color(80, 80, 80))
    model.dst_reads.clear()
    r.blend(True, 128)
    r.triangle((0, 0, 200), (8, 0, 200), (0, 8, 200), color=white)        # behind
    assert model.dst_reads == [] and mem[0] == raster_color(80, 80, 80)
    r.triangle((0, 0, 50), (4, 0, 50), (0, 4, 50), color=white)           # in front: 3 + 2 + 1 pixels
    assert model.dst_reads == [0, 1, 2, 64, 65, 128]
    # One see-through thing on another: each over what the one before left.
    r.depth(write=False)
    once = mem[0]
    r.triangle((0, 0, 40), (4, 0, 40), (0, 4, 40), color=black)           # (nearer: at the same depth nothing is drawn)
    assert rm.expand565(mem[0]) == rm.expand565(rm.to565(*[part - math.floor(part * Fraction(129, 256) + Fraction(255, 256))
                                                         for part in rm.expand565(once)], 0, 0, False))

    for wrong in (-1, 256):
        with pytest.raises(ValueError):
            r.blend(alpha=wrong)
    # The alpha stays when not given; mip levels are drawn without blending.
    r.blend(True, 77)
    r.blend(False)
    r.blend()
    assert model.read(rm.BLEND) == rm.BLEND_ON | 77
    textures = raster.Textures(r, 0x8000)
    drawn_texture = textures.room(4)
    for n in range(21):
        dict.__setitem__(mem, drawn_texture.base + n, white)
    r.target(drawn_texture)
    r.blend(False)
    r.depth(test=False, write=False)
    r.triangle((0, 0, 0), (8, 0, 0), (0, 8, 0), color=raster_color(8, 8, 8))
    r.blend(True, 100, add=True)
    r.make_levels(drawn_texture)
    assert model.read(rm.BLEND) == rm.BLEND_ON | rm.BLEND_ADD | 100
    assert set(mem[drawn_texture.base + n] for n in range(21)) == {raster_color(8, 8, 8)}

    # "Depth only" pixels are not read either.
    r.target(0, 64, 48)
    r.depth(test=False, write=False, only=True)
    before = len(model.dst_reads)
    r.triangle((0, 0, 0), (8, 0, 0), (0, 8, 0), color=white)
    assert len(model.dst_reads) == before
    r.depth(only=False)
    assert raster.has_blend(link) and model.read(rm.BLEND) == rm.BLEND_ON | rm.BLEND_ADD | 100


def test_a_translucent_solid_back_faces_first():
    """The demo's ball of glass: a closed solid drawn blended, the faces of
    its far side first (draw_solid's `back`) and then those of the near
    side, depth write off. Each of an icosahedron's 20 faces is on one side
    or the other, and each side covers the ball's outline exactly once: every pixel
    of it is read for blending twice, and is neither the ground's colour nor
    the glass's own. As vertices and as indices (where the FPGA culls by
    winding) it is the same picture."""
    import collections
    W, H = 96, 72
    pictures = []
    for way in ("unindexed", "indexed"):
        mem = CountingMemory()
        model = rm.RasterModel(mem, W * H)
        r = raster.Raster(ModelLink(model), 0, W, H)
        r.send_as(way)
        r.clear_depth()
        ground = raster_color(200, 40, 40)
        r.triangle((0, 0, 65000), (2 * W, 0, 65000), (0, 2 * H, 65000), color=ground)      # the whole surface, far away
        assert len(mem) == W * H
        r.depth(write=False)
        r.blend(True, 115)
        sides = [raster.draw_solid(r, raster.icosahedron(), (150, 225, 255), 1.0, (0.3, 0.2, 4.5), (0.4, 0.2, 0.0),
                                   True, True, back=back) for back in (True, False)]
        assert sum(sides) == 20 and min(sides) >= 5          # every face is on one side or the other
        read = collections.Counter(model.dst_reads)
        assert len(read) > 300 and set(read.values()) == {2}
        assert all(mem[addr] != ground for addr in read) and all(mem[addr] == ground for addr in mem if addr not in read)
        assert all(part > 40 for addr in read for part in rm.expand565(mem[addr])[1:])     # some glass in every pixel
        assert all(rm.expand565(mem[addr])[0] > 80 for addr in read)                       # and the ground shows through
        pictures.append(dict(mem))
    assert pictures[0] == pictures[1]


# ---- a pixel's alpha: textures with alpha, the alpha test, blending by it ----------

def test_texel_formats():
    """What a texel's 16 bits are is the texture's format: RGB565, ARGB1555
    or ARGB4444. Each part is widened to 8 bits by repeating its upper bits:
    that is less than 1 away from its fraction of the largest, and exact at
    both ends; a texture without alpha has 255. The register keeps the format, and 3 is taken
    for ARGB4444."""
    rng = random.Random(91)
    mem, model, link, r = setup(8, 8)
    r.depth(test=False, write=False)
    textures = raster.Textures(r, 0x4000)
    assert raster.TEX_FORMATS == ("rgb565", "argb1555", "argb4444")
    for number, (name, bits) in enumerate(raster.TEXEL_BITS.items()):
        assert raster.TEX_FORMATS[number] == name and sum(bits) == 16
        rows = [[rng.getrandbits(16) for _ in range(8)] for _ in range(8)]
        rows[0][:4] = [0xFFFF, 0x0000, 0x8000, 0x7FFF]
        texture = textures.add(rows, levels=False, format=name)
        r.texture(texture, filter=False)
        assert texture.format == name and model.tex1.format == number
        assert link.read(raster.RAST_TEX_SIZE) == 0x33 | number << 9
        for y in range(8):
            for x in range(8):
                word, at, exact = rows[y][x], sum(bits), []
                for n in bits:                                   # alpha, red, green, blue: from the top down
                    at -= n
                    part = (word >> at) & ((1 << n) - 1)
                    wide = 255 if n == 0 else 255 * part if n == 1 else part << (8 - n) | part >> (2 * n - 8)
                    assert n == 0 or abs(wide - Fraction(part, (1 << n) - 1) * 255) < 1 and (wide == 255) == (part + 1 == 1 << n)
                    exact.append(wide)
                assert model.texel(x * 16, y * 16) == exact[1:] + exact[:1], (name, hex(word))
                assert list(rm.texel_parts(word, number)) == exact[1:] + exact[:1]
        # Drawn: the texture's colour, whatever its alpha (no test, no blending).
        quad(r, 0, 0, 8, 8, 0, 0, 8, 8)
        assert [mem[y * 8 + x] for y in range(8) for x in range(8)] == \
               [rm.to565(*rm.texel_parts(rows[y][x], number)[:3], 0, 0, False) for y in range(8) for x in range(8)]
    assert raster.argb1555(255, 0, 255, 128) == 0xFC1F and raster.argb1555(255, 255, 255, 127) == 0x7FFF
    assert raster.argb4444(0x12, 0x34, 0x56, 0x78) == 0x7135
    link.write(raster.RAST_TEX_SIZE, 0x33 | 3 << 9)
    assert model.texel(0, 0) == list(rm.expand4444(mem[texture.base])) and link.read(raster.RAST_TEX_SIZE) == 0x33 | 3 << 9
    with pytest.raises(ValueError):
        textures.add(rows, levels=False, format="rgba")


def test_alpha_is_filtered_like_a_colour():
    """With bilinear filtering the alpha between an opaque texel and a
    transparent one goes from 255 to 0 by sixteenths, also with one bit of
    alpha; and with trilinear filtering between two levels."""
    mem, model, link, r = setup(64, 8)
    textures = raster.Textures(r, 0x4000)
    white = raster.argb1555(255, 255, 255)
    half = textures.add([[white, white & 0x7FFF]] * 2, levels=False, format="argb1555")    # opaque | transparent
    r.texture(half, filter=True)
    alphas = [model.texel(8 + f, 16)[3] for f in range(17)]          # from the left texel's centre to the right one's
    assert alphas == [(255 * 16 * 16 - 255 * 16 * f + 128) >> 8 for f in range(17)]
    assert alphas[0] == 255 and alphas[16] == 0 and alphas[8] == 128 and alphas == sorted(alphas, reverse=True)
    assert all(model.texel(8 + f, 16)[:3] == [255, 255, 255] for f in range(17))
    # Two levels: level 0 opaque, level 1 (one texel) transparent.
    for at, word in enumerate([white] * 4 + [white & 0x7FFF]):
        dict.__setitem__(mem, 0x5000 + at, word)
    r.texture(0x5000, 2, filter=True, levels=True, format="argb1555")
    assert model.texel(16, 16, 0)[3] == 255 and model.texel(16, 16, 1)[3] == 0


def cutout(r, textures, format="argb1555", size=8):
    """A texture whose left half is opaque red and whose right half is
    transparent green, bound without filtering."""
    make = getattr(raster, format)
    rows = [[make(255, 0, 0, 255) if x < size // 2 else make(0, 255, 0, 0) for x in range(size)] for _ in range(size)]
    texture = textures.add(rows, levels=False, format=format)
    r.texture(texture, filter=False)
    return texture


def test_alpha_test():
    """A pixel is drawn only if its alpha passes the alpha compare function
    against the reference value. One that fails writes no colour and no
    depth, is not read for blending, and still counts as a pixel. After
    reset every pixel passes."""
    mem, model, link, r = setup(8, 8)
    textures = raster.Textures(r, 0x4000)
    assert model.read(rm.ALPHA_TEST) == rm.ALPHA_RESET == 0x700 and link.read(raster.RAST_ALPHA_TEST) == 0x700
    cutout(r, textures)
    red, green, blue = raster_color(255, 0, 0), raster_color(0, 255, 0), raster_color(0, 0, 255)

    def picture():
        return [mem[y * 8 + x] for y in range(8) for x in range(8)]

    def wipe():
        for at in range(64):
            dict.__setitem__(mem, at, 0)

    r.depth(test=False, write=False)
    quad(r, 0, 0, 8, 8, 0, 0, 8, 8)
    assert picture() == ([red] * 4 + [green] * 4) * 8          # no test: all of it, whatever the alpha
    r.depth()
    # The cut-out: the transparent half is not there, and what is drawn behind it later shows.
    wipe()
    r.clear_depth()
    r.clear_stats()
    r.alpha_test()                                   # at least 128
    assert link.read(raster.RAST_ALPHA_TEST) == 6 << 8 | 128
    r.triangle((0, 0, 100), (8, 0, 100), (0, 8, 100), uvs=[(0, 0), (8, 0), (0, 8)])
    r.triangle((8, 0, 100), (8, 8, 100), (0, 8, 100), uvs=[(8, 0), (8, 8), (0, 8)])
    assert picture() == ([red] * 4 + [0] * 4) * 8
    assert model.counters[rm.PIXELS] == 64 and model.counters[rm.WRITTEN] == 32
    assert [model.depth[y * 8 + x] for y in range(8) for x in range(8)] == ([100] * 4 + [rm.FAR] * 4) * 8
    r.triangle((0, 0, 200), (8, 0, 200), (0, 8, 200), color=blue)        # behind it
    r.triangle((8, 0, 200), (8, 8, 200), (0, 8, 200), color=blue)
    assert picture() == ([red] * 4 + [blue] * 4) * 8
    # With blending on as well: only the pixels that pass are read.
    r.depth(test=False, write=False)
    r.blend(True)
    del model.dst_reads[:]
    quad(r, 0, 0, 8, 8, 0, 0, 8, 8)
    assert sorted(model.dst_reads) == [y * 8 + x for y in range(8) for x in range(4)]
    r.blend(False)

    # Each compare function, against each kind of reference value. Without a
    # texture with alpha the pixel's alpha is the constant alpha.
    ways = {"never": lambda a, ref: False, "less": lambda a, ref: a < ref, "equal": lambda a, ref: a == ref,
            "lequal": lambda a, ref: a <= ref, "greater": lambda a, ref: a > ref, "notequal": lambda a, ref: a != ref,
            "gequal": lambda a, ref: a >= ref, "always": lambda a, ref: True}
    assert list(ways) == list(raster.DEPTH_FUNCS)
    for func, passes in ways.items():
        for alpha in (0, 1, 127, 128, 254, 255):
            for ref in (0, 1, 127, 128, 129, 255):
                wipe()
                r.blend(False, alpha)
                r.alpha_test(func, ref)
                r.triangle((0, 0, 0), (8, 0, 0), (0, 8, 0), color=blue)
                assert (mem[0] == blue) == passes(alpha, ref), (func, alpha, ref)
                # With the texture: the constant times the texel's alpha, 255 on the left and 0 on the right.
                wipe()
                quad(r, 0, 0, 8, 8, 0, 0, 8, 8)
                assert (mem[0] != 0) == passes(alpha, ref) and (mem[7] != 0) == passes(0, ref), (func, alpha, ref)
    r.alpha_test(False)
    assert link.read(raster.RAST_ALPHA_TEST) >> 8 == 7
    with pytest.raises(ValueError):
        r.alpha_test("gequal", 256)
    link.write(raster.RAST_ALPHA_TEST, 0xFFFFFFFF)
    assert link.read(raster.RAST_ALPHA_TEST) == rm.ALPHA_MASK == 0x7FF


def test_blending_by_the_pixels_alpha():
    """Blending weights each pixel by its own alpha: the constant alpha
    times the texture's, where 255 stands for 1. With either at 255 it is
    the other exactly; the product is never more than either, and never
    less than the exact product less 1."""
    rng = random.Random(92)
    mem, model, link, r = setup(16, 2)
    r.depth(test=False, write=False)
    textures = raster.Textures(r, 0x4000)
    row = [raster.argb4444(rng.randrange(256), rng.randrange(256), rng.randrange(256), 17 * a) for a in range(16)]
    r.texture(textures.add([row, row], levels=False, format="argb4444"), filter=False)
    for constant in (255, 128, 127, 1, 0, 200):
        for add in (False, True):
            there = [rng.getrandbits(16) for _ in range(32)]
            for at, word in enumerate(there):
                dict.__setitem__(mem, at, word)
            r.blend(True, constant, add=add)
            quad(r, 0, 0, 16, 2, 0, 0, 16, 2)
            for x in range(16):
                texel = rm.expand4444(row[x])
                alpha = (constant * (texel[3] + 1)) >> 8
                assert alpha == (texel[3] if constant == 255 else constant if texel[3] == 255 else alpha)
                assert Fraction(constant * texel[3], 255) - 1 < alpha <= min(constant, texel[3])
                weight = Fraction(alpha + (alpha >> 7), 256)
                was = rm.expand565(there[x])
                if add:
                    mixed = [min(255, d + math.floor(c * weight)) for c, d in zip(texel, was)]
                else:
                    mixed = [d + math.floor((c - d) * weight) for c, d in zip(texel, was)]
                assert mem[x] == rm.to565(*mixed, 0, 0, False), (constant, add, x)
    # A transparent texel leaves what is there, an opaque one replaces it (constant 255, over).
    r.blend(True, 255)
    dict.__setitem__(mem, 0, 0x1234)
    dict.__setitem__(mem, 15, 0x1234)
    quad(r, 0, 0, 16, 1, 0, 0, 16, 1)
    assert mem[0] == 0x1234 and mem[15] == rm.to565(*rm.expand4444(row[15])[:3], 0, 0, False)


def test_mip_levels_of_a_texture_with_alpha():
    """texture_words makes the mip levels of a texture with alpha: a
    texel's alpha is the mean of those it covers (with one bit: opaque if
    at least half are), and its colour is theirs weighted by their alpha,
    so a transparent texel's colour does not get into an opaque one's. A
    texture with alpha cannot be drawn, nor its mip levels."""
    red, green = (255, 0, 0), (0, 255, 0)
    # 4 x 4: the left half opaque red, the right half transparent green.
    rows = [[raster.argb1555(*red) if x < 2 else raster.argb1555(*green, 0) for x in range(4)] for _ in range(4)]
    words = raster.texture_words(rows, format="argb1555")
    assert len(words) == 16 + 4 + 1
    assert [words[16 + raster.place_in(2, 2, x, y)] for y in range(2) for x in range(2)] == \
           [raster.argb1555(*red), raster.argb1555(*green, 0)] * 2
    assert words[20] == raster.argb1555(*red)            # half of it opaque: opaque, and red alone
    # One opaque texel in four: transparent at the next level, but its colour is kept.
    rows = [[raster.argb1555(*red) if (x, y) == (0, 0) else raster.argb1555(*green, 0) for x in range(2)] for y in range(2)]
    assert raster.texture_words(rows, format="argb1555")[4] == raster.argb1555(*red, 0)
    # Four bits: the mean alpha, the colour weighted by it.
    rows = [[raster.argb4444(255, 0, 0, 255), raster.argb4444(0, 255, 0, 0)], [raster.argb4444(255, 0, 0, 255)] * 2]
    assert raster.texture_words(rows, format="argb4444")[4] == raster.argb4444(255, 0, 0, 0xB0)      # 3/4 of 15: 11.25
    # Without alpha nothing has changed: a plain mean.
    assert raster.texture_words([[0xF800, 0x001F], [0xF800, 0x001F]])[4] == (16 << 11 | 16)

    mem, model, link, r = setup(8, 8)
    textures = raster.Textures(r, 0x4000)
    with pytest.raises(ValueError):
        r.make_levels(textures.room(8, format="argb1555"))
    # make_levels of a plain texture, with an alpha test and a texture with alpha set: both are put back.
    plain = textures.room(8)
    r.depth(test=False, write=False)
    r.target(plain.base, 8, 8, morton=True)
    r.triangle((0, 0, 0), (16, 0, 0), (0, 16, 0), color=0xFFFF)
    r.target(0, 8, 8)
    other = cutout(r, textures, "argb4444")
    r.alpha_test("less", 10)
    r.make_levels(plain)
    assert mem[plain.base + 64 + 16 + 4] == 0xFFFF                      # the last level was drawn
    assert link.read(raster.RAST_ALPHA_TEST) == 1 << 8 | 10 and model.tex1.format == rm.TEX_ARGB4444
    assert model.tex1.base == other.base



@once
@pytest.mark.parametrize("clip", [True, False])
def test_the_corridor_with_light_maps_in_two_passes(clip):
    """sw/host/corridor.py on the model: the walls cover every pixel once, the
    light maps in the multiplying blend mode the same pixels again (the depth
    is equal everywhere), and no part of a pixel is brighter for it."""
    import corridor

    said = []
    walls = corridor.draw(corridor.ModelLink(), "walls", clip=clip, say=said.append)
    both = corridor.draw(corridor.ModelLink(), "both", clip=clip, say=said.append)
    everything = f"{corridor.W * corridor.H} pixels, {corridor.W * corridor.H} written"
    assert len(said) == 3 and all(everything in line for line in said), said
    parts = [(11, 31), (5, 63), (0, 31)]
    # (One step up is the dithering of the second pass.)
    assert all((b >> at & top) <= (a >> at & top) + 1 for a, b in zip(walls, both) for at, top in parts)
    assert sum(both) < 0.8 * sum(walls)


# ---- a second texture on a pixel ------------------------------------------------
# (docs/two-textures.md. What the first texture does is tested above; so the
# second is mostly held against that: a white one must change nothing, and
# over a white first one it must look as it does drawn by itself.)
TWO = rm.MODE_TEXTURE | rm.MODE_TWO_TEXTURES


def put_random_texels(mem_write, rng, at, nu, nv, levels=False):
    """Random words as a texture at `at`."""
    words = [rng.getrandbits(16) for _ in range(rm.pyramid_words(nu, nv) if levels else 1 << nu + nv)]
    mem_write(at, words)


def put_random_state(r, rng):
    """All that is about a pixel and not about its second texture."""
    r.dither(rng.random() < 0.5)
    r.fog(rng.random() < 0.3, rng.getrandbits(16), lambda depth: depth / 65535)
    r.depth(test=rng.random() < 0.7, write=rng.random() < 0.7, func=rng.choice(raster.DEPTH_FUNCS))
    r.alpha_test(rng.choice(raster.DEPTH_FUNCS + ("always",) * 4), rng.randrange(256))
    r.blend(rng.random() < 0.4, rng.randrange(256), mode=rng.choice(raster.BLEND_MODES))


@pytest.mark.parametrize("persp", [False, True])
def test_a_white_second_texture_changes_nothing(persp):
    """Colour for colour and depth for depth, whatever the first texture's
    filtering, mip levels, format and clamping, and the rest of the state."""
    rng = random.Random(501 + persp)
    drawn = 0
    for n in range(60):
        seed, ways = rng.getrandbits(32), []
        for second in (False, True):
            again = random.Random(seed)
            mem, model, link, r = setup(40, 30)
            nu, nv = again.randrange(7), again.randrange(7)
            put_random_texels(link.mem_write, again, 0x4000, nu, nv, levels=True)
            link.mem_write(0x10000, [0xFFFF] * 64)                                 # white in each of the formats
            link.mem_write(0, [again.getrandbits(16) for _ in range(40 * 30)])
            r.clear_depth(0x8000)
            r.texture(0x4000, (1 << nu, 1 << nv), filter=again.random() < 0.6, levels=again.random() < 0.7,
                      format=again.choice(raster.TEX_FORMATS), clamp=(again.random() < 0.3, again.random() < 0.3))
            r.trilinear(again.random() < 0.5)
            r.mip(again.random() < 0.9, bias=again.choice([0, 1.5]), level=again.choice([None, 0, 1.5, 3]))
            put_random_state(r, again)
            light = dict(size=(1 << again.randrange(4), 1 << again.randrange(3)), filter=again.random() < 0.5,
                         format=again.choice(raster.TEX_FORMATS), clamp=(again.random() < 0.5, again.random() < 0.5))
            if second:
                r.texture2(0x10000, **light)
            for _ in range(3):
                points = [(again.uniform(-10, 50), again.uniform(-10, 40), again.randrange(65536)) for _ in range(3)]
                more = {"uvs": [(again.uniform(-90, 90), again.uniform(-90, 90)) for _ in range(3)]}
                more["uvs2"] = [(again.uniform(-60, 60), again.uniform(-60, 60)) for _ in range(3)]     # not looked at without a second texture
                if again.random() < 0.5:
                    more["colors"] = [[again.randrange(256) for _ in range(3)] for _ in range(3)]
                if persp:
                    more["ws"] = [again.uniform(1, 9) for _ in range(3)]
                r.triangle(*points, **more)
            assert bool(model.mode & rm.MODE_TWO_TEXTURES) == second or not r.triangles
            ways.append((dict(mem), model.depth, model.counters))
            drawn += second and model.counters[rm.WRITTEN]
        assert ways[0] == ways[1], n
    assert drawn > 10000


@pytest.mark.parametrize("persp", [False, True])
def test_the_second_texture_is_drawn_as_the_first_would_be(persp):
    """Over a white first texture, which leaves of the product only the
    second: each colour as when that is drawn alone, with its own size,
    format, filtering, clamping, mip levels, trilinear filtering, LOD bias
    and fixed level, whatever the first one's are. (Edge parameters and
    gradients have no triangle LOD for it: there only a fixed level.)"""
    rng = random.Random(511 + persp)
    drawn, levels_seen = 0, set()
    for n in range(60):
        seed, ways = rng.getrandbits(32), []
        for second in (False, True):
            again = random.Random(seed)
            mem, model, link, r = setup(40, 30)
            nu, nv = again.randrange(9), again.randrange(9)
            put_random_texels(link.mem_write, again, 0x4000, nu, nv, levels=True)
            link.mem_write(0x20000, [0xFFFF] * 0x600)
            levels, trilinear = again.random() < 0.8, again.random() < 0.5
            fixed = again.choice([None, None, 0, 1.5, 3])
            if FORMAT == "pc_setup" and fixed is None:
                levels = False
            bias, other = again.choice([0, 0, -1, 2.25]), dict(bias=again.choice([0, 3]), level=again.choice([None, 2.5]))
            r.clear_depth()
            given = dict(size=(1 << nu, 1 << nv), filter=again.random() < 0.6, format=again.choice(raster.TEX_FORMATS),
                         clamp=(again.random() < 0.4, again.random() < 0.4))
            walls = dict(size=(1 << again.randrange(6), 1 << again.randrange(6)), filter=again.random() < 0.5,
                         levels=again.random() < 0.5, clamp=again.random() < 0.3)
            r.dither(again.random() < 0.5)
            wall_trilinear = again.random() < 0.5
            if second:
                r.texture(0x20000, **walls)
                r.texture2(0x4000, **given, levels=levels, trilinear=trilinear)
                r.trilinear(wall_trilinear)
                r.mip(**other, bias2=bias, level2=fixed)
            else:
                r.texture(0x4000, **given, levels=levels)
                r.trilinear(trilinear)
                r.mip(bias=bias, level=fixed)
            if second:
                chosen = model.texture_points
                model.texture_points = lambda here, second=False, chosen=chosen: [
                    out := chosen(here, second), second and levels_seen.update(level for _u, _v, level in out[0])][0]
            for _ in range(3):
                points = [(again.uniform(-10, 50), again.uniform(-10, 40), again.randrange(65536)) for _ in range(3)]
                uvs, light = ([(again.uniform(-reach, reach), again.uniform(-reach, reach)) for _ in range(3)] for reach in (300, 90))
                more = {"color": again.getrandbits(16)}
                if persp:
                    more["ws"] = [again.uniform(1, 9) for _ in range(3)]
                r.triangle(*points, uvs=uvs if second else light, uvs2=light if second else None, **more)
            ways.append({at: mem.get(at, 0) for at in range(40 * 30)})
            drawn += second and model.counters[rm.WRITTEN]
        assert ways[0] == ways[1], n
    assert drawn > 15000 and levels_seen >= (set(range(4)) if FORMAT == "pc_setup" else set(range(7)))


@once
def test_the_product_of_two_textures():
    """Every 16-bit part of the one with every part of the other, combined in
    each of the four ways; then the pixel's colour; and the alpha is the first one's."""
    mem, model, link, r = setup(64, 64)
    r.dither(False)
    r.depth(False, False)
    square = [(0, 0, 0), (128, 0, 0), (0, 128, 0)]
    up5, up6 = (lambda v: v << 3 | v >> 2), (lambda v: v << 2 | v >> 4)
    # u of the first texture and v of the second go through all the greys.
    link.mem_write(0x4000, raster.texture_words([[(x >> 1) << 11 | x << 5 | (x >> 1) for x in range(64)]] * 64, levels=False))
    link.mem_write(0x8000, raster.texture_words([[(y >> 1) << 11 | y << 5 | (y >> 1)] * 64 for y in range(64)], levels=False))
    r.texture(0x4000, 64, filter=False)
    ways = {"modulate": lambda a, b: a * (b + 1) // 256, "modulate2x": lambda a, b: a * (b + 1) // 128,
            "add": lambda a, b: a + b, "add_signed": lambda a, b: a + b - 128}
    assert tuple(ways) == raster.COMBINES
    for combine, way in ways.items():
        for color in (0xFFFF, 0x7BEF):
            r.texture2(0x8000, 64, filter=False, combine=combine)
            r.triangle(*square, uvs=[(0, 0), (128, 0), (0, 128)], uvs2=[(0, 0), (128, 0), (0, 128)], color=color)
            whole = [up5(color >> 11), up6(color >> 5 & 63), up5(color & 31)]
            for y in range(64):
                for x in range(64):
                    first, second = (up5(x >> 1), up6(x), up5(x >> 1)), (up5(y >> 1), up6(y), up5(y >> 1))
                    both = [min(255, max(0, way(a, b))) for a, b in zip(first, second)]
                    red, green, blue = (part * (c + 1) // 256 for part, c in zip(both, whole))
                    assert mem[y * 64 + x] == (red >> 3) << 11 | (green >> 2) << 5 | blue >> 3, (x, y, combine, color)
    # Alpha: opaque under a transparent second texture, transparent under an opaque one.
    r.alpha_test()
    for first, second, passes in ((0xFFFF, 0x0FFF, True), (0x0FFF, 0xFFFF, False)):
        link.mem_write(0x4000, [first])
        link.mem_write(0x8000, [second])
        r.texture(0x4000, 1, format="argb4444")
        r.texture2(0x8000, 1, format="argb4444")
        before = model.counters[rm.WRITTEN]
        r.triangle(*square, uvs=[(0, 0)] * 3, uvs2=[(0, 0)] * 3)
        assert (model.counters[rm.WRITTEN] - before == 64 * 64) == passes


@once
def test_the_lists_words_with_two_textures():
    """The places that the words go to, one after the other, written out by
    hand; the words that a vertex has in the vertex buffer; and the lists
    with one texture end where they did."""
    run = lambda *ends: [place for first, last in ends for place in range(first, last + 1)]  # noqa: E731
    shade, persp, mip = rm.MODE_SHADE, rm.MODE_PERSP, rm.MODE_MIP
    want = {
        (0, 0): run((0, 24), (43, 54), (62, 73)),
        (0, mip): run((0, 24), (43, 54), (61, 73)),
        (0, persp): run((0, 24), (43, 60), (62, 73)),
        (0, shade | persp | mip): run((0, 73)),
        (rm.MODE_SETUP, 0): run((0, 5), (19, 21), (43, 54), (62, 73)),
        (rm.MODE_SETUP, mip): run((0, 5), (19, 21), (43, 54), (62, 73)),
        (rm.MODE_SETUP, shade): run((0, 5), (19, 21), (25, 30), (43, 54), (62, 73)),
        (rm.MODE_SETUP, shade | persp): run((0, 5), (19, 21), (25, 30), (43, 60), (62, 73)),
        (rm.MODE_SETUP, shade | persp | mip): run((0, 5), (19, 21), (25, 30), (43, 60), (62, 73))}
    for (setup_bits, attributes), places in want.items():
        for mode, places in ((setup_bits | attributes | TWO, places),
                             (setup_bits | attributes | rm.MODE_TEXTURE, [place for place in places if place < 62])):
            model = rm.RasterModel({})
            model.write(rm.MODE, mode)
            seen = []
            for _ in places:
                seen.append(model.read(rm.PARAM))
                model.write(rm.PARAM, 0)
            assert seen == places and model.read(rm.PARAM) == 0 and rm.list_length(mode) == len(places), hex(mode)
        # Without texture bit 13 says nothing.
        assert rm.last_word(setup_bits | attributes | rm.MODE_TWO_TEXTURES) == rm.last_word(setup_bits | attributes)
    vertices = {0: [0, 1, 2, 5, 6, 7, 8, 11, 12, 13, 14], shade: [0, 1, 2, 3, 4, 5, 6, 7, 8, 11, 12, 13, 14],     # VTX-07, VTX-08,
                persp: [0, 1, 2, *range(5, 15)], shade | persp: list(range(15))}                                #   VTX-09, VTX-10
    for attributes, places in vertices.items():
        model = rm.RasterModel({})
        model.write(rm.MODE, attributes | TWO)
        model.write(rm.VTX_ADDR, 7)
        for n in range(2 * len(places)):
            model.write(rm.VTX_DATA, 1000 + n)
        for k in (0, 1):
            kept = {place: 1000 + k * len(places) + n for n, place in enumerate(places)}
            assert model.vertices[7 + k] == [kept.get(place, 0) for place in range(16)], attributes
        assert model.read(rm.VTX_ADDR) == 9
        # As the library writes them.
        vert = raster.make_vertex((-5, 6, 7), (1, 2, 3) if attributes & shade else None, (1.5, -2), 1 << 30 if attributes & persp else None, (-3, 4.25))
        assert len(raster.vertex_words(vert)) == len(places)
        assert raster.vertex_words(vert)[-4:] == [0, 0xFFFD, 0x4000, 4]


@once
def test_the_second_textures_registers():
    """What they keep; and a design without a second texture, as the hardware
    once was, has none of it."""
    model, today = rm.CachedRasterModel({}), rm.CachedRasterModel({}, two_textures=False)
    for addr, value in ((rm.TEX2_BASE, 0xFFFFFFFF), (rm.TEX2_SIZE, 0xFFFFFFFF), (rm.MODE, 0xFFFFFFFF)):
        assert model.read(addr) == 0 or addr == rm.MODE
        model.write(addr, value)
        today.write(addr, value)
    assert model.read(rm.TEX2_BASE) == 0xFFFFC0 and model.read(rm.TEX2_SIZE) == 0x3FF88 and model.read(rm.MODE) == 0x7FFF
    assert today.read(rm.TEX2_BASE) == today.read(rm.TEX2_SIZE) == 0 and today.read(rm.MODE) == 0x5FFF
    assert today.read(rm.CAPS) == 2 << 24 | 0x59FF and not {"two_textures", "second_levels", "texture_mix"} & raster.capabilities(ModelLink(today)).has
    assert model.read(rm.TEX_SIZE) == model.read(rm.TEX_BASE) == 0 and model.read(0x74) == 0
    model.write(rm.TEX_SIZE, 0x166)
    assert model.read(rm.TEX2_SIZE) == 0x3FF88


@once
def test_the_split_texture_cache():
    """With two textures each has half of the cache: a block of the one
    never throws out one of the other, two that share a place in a half do
    each other; and what was kept before the split is right after it."""
    asked = []

    class Noting(rm.CachedRasterModel):
        def looked_up(self, blocks, half=None):
            asked.append((half, list(blocks)))
            super().looked_up(blocks, half)

    for sets in (4, 6, 10):
        places = 1 << sets
        cache = rm.BlockCache(sets)
        assert [cache.use(5, 0), cache.use(5, 1), cache.use(5, 0), cache.use(5, 1)] == [True, True, False, False]
        assert [cache.use(5 + places // 2, 0), cache.use(5, 1), cache.use(5, 0)] == [True, False, True]
        # Kept from before in the lower half: found by the first texture, and by the second only once it is there too.
        cache = rm.BlockCache(sets)
        assert [cache.use(3), cache.use(3, 0), cache.use(3, 1), cache.use(3)] == [True, False, True, False]
        # A block of the upper half, kept with one texture, takes the place of the second one's 3; and is the right one for it.
        assert [cache.use(3 + places // 2), cache.use(3 + places // 2, 1), cache.use(3, 1)] == [True, False, True]

    # On pixels: the two textures' blocks have the same place in the memory's order. One word a texel: no filter.
    mem = CountingMemory()
    model = Noting(mem)
    r = raster.Raster(ModelLink(model), 0, 64, 48)
    r.send_as(FORMAT)
    square = ((0, 0, 0), (8, 0, 0), (0, 8, 0))
    uvs = [(0, 0), (8, 0), (0, 8)]
    r.texture(0x40000, 8, levels=True, filter=True)
    r.trilinear()
    r.mip(level=0.5)
    r.texture2(0x40000 + 1024 * rm.TEX_BLOCK, 8)
    r.depth(test=False)             # (a pixel that fails it asks for nothing)
    r.triangle(*square, uvs=uvs, uvs2=uvs)
    pixels = model.counters[rm.PIXELS]
    # Each pixel: its own mip level, the next, then the second texture, in that order; three blocks are all there is.
    assert [half for half, _blocks in asked] == [0, 0, 1] * pixels and pixels > 20
    assert model.fetched == [4096, 4097, 5120] and r.fetches() == 3
    r.triangle(*square, uvs=uvs)                                        # one texture again: its blocks are where they were
    assert asked[-1][0] is None and r.fetches() == 3
    # The second texture with trilinear filtering: two of its levels, after the first one's.
    for first, order in ((True, [0, 0, 1, 1]), (False, [0, 1, 1])):
        asked.clear()
        r.trilinear(first)
        r.mip(level=0.5, level2=1.5)
        r.texture2(0x40000 + 1024 * rm.TEX_BLOCK, 8, levels=True, trilinear=True)
        r.triangle(*square, uvs=uvs, uvs2=uvs)
        assert [half for half, _blocks in asked] == order * pixels


def test_the_second_textures_own_level():
    """Which level each texture is drawn from, where the two are not alike: the
    second one fine and the first one coarse and the other way round, only
    one of them with levels, and mip levels off for both. Each level is of one
    colour. In a list of edge parameters and gradients the second one stays at level 0."""
    def drawn_from(fine, fine2, levels, levels2, persp, **mip):
        mem, model, link, r = setup(40, 40)
        seen = set()
        texel = model.texel
        model.texel = lambda u, v, level=0, second=False: seen.add((second, level)) or texel(u, v, level, second)
        r.texture(0x4000, 64, levels=levels)
        r.texture2(0x8000, 64, levels=levels2)
        r.mip(**mip)
        r.clear_depth()
        r.triangle((0, 0, 0), (32, 0, 0), (0, 32, 0), uvs=[(0, 0), (32 * fine, 0), (0, 32 * fine)],
                   uvs2=[(0, 0), (32 * fine2, 0), (0, 32 * fine2)], ws=[5, 5, 5] if persp else None)
        return {level for second, level in seen if not second}, {level for second, level in seen if second}

    pc = FORMAT == "pc_setup"
    for persp in (False, True):
        assert drawn_from(1, 8, True, True, persp) == ({0}, {0 if pc else 3})
        assert drawn_from(8, 1, True, True, persp) == ({3}, {0})
        assert drawn_from(4, 16, False, True, persp) == ({0}, {0 if pc else 4})
        assert drawn_from(4, 16, True, False, persp) == ({2}, {0})
        assert drawn_from(4, 16, True, True, persp, on=False) == ({0}, {0})
        assert drawn_from(4, 4, True, True, persp, bias=1, bias2=-1) == ({3}, {0 if pc else 1})
        assert drawn_from(4, 4, True, True, persp, bias=1, level2=5) == ({3}, {5})
        assert drawn_from(4, 4, True, True, persp, level=6) == ({6}, {0 if pc else 2})


@pytest.mark.parametrize("combine", raster.COMBINES)
def test_the_second_textures_levels_and_the_combine_mode(combine):
    """Mip levels and trilinear filtering of the second texture leave the
    combine mode alone: with all its levels of one colour, the picture is the
    one without them, and is what that mode makes of the two colours."""
    import gfx

    first, second = (200, 100, 40), (60, 140, 220)
    pictures = []
    for levels, trilinear in ((False, False), (True, False), (True, True)):
        mem, model, link, r = setup(40, 40)
        link.mem_write(0x4000, [gfx.rgb(*first)] * 64)
        link.mem_write(0x8000, [gfx.rgb(*second)] * rm.pyramid_words(4))
        r.clear_depth()
        r.texture(0x4000, 8)
        r.texture2(0x8000, 16, levels=levels, trilinear=trilinear, combine=combine)
        r.mip(level2=1.5)
        r.triangle((0, 0, 0), (40, 0, 0), (0, 40, 0), uvs=[(0, 0), (90, 0), (0, 90)], uvs2=[(0, 0), (90, 0), (0, 90)])
        assert bool(model.read(rm.TEX2_SIZE) & rm.TEX2_TRILINEAR) == trilinear
        pictures.append({at: mem.get(at, 0) for at in range(40 * 40)})
    assert pictures[0] == pictures[1] == pictures[2]
    a, b = (rm.expand565(gfx.rgb(*colour)) for colour in (first, second))
    want = [{"modulate": lambda a, b: a * (b + 1) >> 8, "modulate2x": lambda a, b: min(255, a * (b + 1) >> 7),
             "add": lambda a, b: min(255, a + b), "add_signed": lambda a, b: max(0, min(255, a + b - 128))}[combine](*parts)
            for parts in zip(a, b)]
    assert pictures[2][0] == gfx.rgb(*want)


@once
def test_the_second_triangle_lod_is_not_left_over():
    """Edge parameters and gradients after a triangle set up in the FPGA: the
    second texture is at level 0 again, not at that triangle's level."""
    mem, model, link, r = setup(40, 40)
    seen, texel = set(), model.texel
    model.texel = lambda u, v, level=0, second=False: second and seen.add(level) or texel(u, v, level, second)
    r.texture(0x4000, 64, levels=True)
    r.texture2(0x8000, 64, levels=True)
    for way, level in (("unindexed", 3), ("pc_setup", 0), ("indexed", 3), ("pc_setup", 0)):
        r.send_as(way)
        r.clear_depth()
        seen.clear()
        r.triangle((0, 0, 0), (32, 0, 0), (0, 32, 0), uvs=[(0, 0), (32, 0), (0, 32)], uvs2=[(0, 0), (256, 0), (0, 256)])
        assert seen == {level}, way


@once
def test_a_design_without_the_second_textures_levels():
    """The library asks once, and leaves the levels away."""
    mem, model, link, r = setup()
    asked, read = [], link.read
    link.read = lambda addr: asked.append(addr) or (read(addr) & ~rm.CAP_SECOND_LEVELS if addr == raster.RAST_CAPS else read(addr))
    r.texture2(0x4000, 64)
    assert not asked and not model.read(rm.TEX2_SIZE) & rm.TEX_LEVELS          # (light maps: not even asked)
    for _ in range(3):
        r.texture2(0x4000, 64, levels=True, trilinear=True)
    assert asked.count(raster.RAST_CAPS) == 1 and not model.read(rm.TEX2_SIZE) & (rm.TEX_LEVELS | rm.TEX2_TRILINEAR)


def test_two_textures_and_the_library():
    """The library's side: levels of a texture are drawn without the
    second one; none given, none drawn; what is refused; and Textures
    counts the two kinds apart."""
    mem, model, link, r = setup(64, 48)
    textures = raster.Textures(r, 64 * 48)
    wall = textures.add([[(x * y) & 0xFFFF for x in range(16)] for y in range(16)])
    light = textures.add([[0x1234] * 8] * 8, levels=False, second=True)
    want = [mem[wall.base + n] for n in range(rm.pyramid_words(4))]
    r.texture2(light)
    r.texture(wall)
    corner = ((0, 0, 0), (40, 0, 0), (0, 40, 0))
    r.triangle(*corner, uvs=[(0, 0), (16, 0), (0, 16)], uvs2=[(0, 0), (8, 0), (0, 8)])
    assert model.mode & rm.MODE_TWO_TEXTURES
    drawn = textures.room(16)
    link.mem_write(drawn.base, want[:256])
    r.mip(bias=0.5, level2=2)
    r.make_levels(drawn)
    assert model.mode & rm.MODE_TWO_TEXTURES and model.read(rm.TEX_LOD) == 0x10200008
    r.mip()
    levels = [mem[drawn.base + n] for n in range(256, rm.pyramid_words(4))]
    r.texture2(None)
    r.make_levels(drawn)
    assert levels == [mem[drawn.base + n] for n in range(256, rm.pyramid_words(4))]
    r.triangle(*corner, uvs=[(0, 0), (16, 0), (0, 16)], uvs2=[(0, 0), (8, 0), (0, 8)])
    assert not model.mode & rm.MODE_TWO_TEXTURES
    with pytest.raises(ValueError):
        r.texture2(0x4001, 8)
    with pytest.raises(ValueError):
        r.texture2(light, combine="subtract")
    r.texture2(light, clamp=True)
    with pytest.raises(ValueError):
        r.triangle(*corner, uvs=[(0, 0), (16, 0), (0, 16)], uvs2=[(0, 0), (3000, 0), (0, 8)])

    textures = raster.Textures(r, 0)
    for _ in range(5):
        textures.room(64)                                             # 86 blocks each
    assert not textures.crowded
    light = textures.room(128, levels=False, second=True)              # 256
    assert not textures.crowded and textures.blocks == 5 * 86 + 256 and textures.seconds == [light]
    textures.room(64)                                                 # 516 for the walls
    assert textures.crowded and textures.blocks <= 1024


@once
@pytest.mark.parametrize("fetches", [False, True])
def test_the_corridor_in_one_pass(fetches):
    """sw/host/corridor.py with two textures on a pixel. Against its two
    passes, without dithering: the wall is stored with 5 or 6 bits a part
    before the second pass multiplies it, so what comes back differs by up
    to 7 of 255 (3 for green), and the two products round apart by less
    than 2; that is at most two of the picture's steps. And the split cache
    fetches what two caches of half the size would, one for each texture."""
    import corridor

    if fetches:
        asked = {}

        class Noting(rm.CachedRasterModel):
            def looked_up(self, blocks, half=None):
                asked.setdefault(show, []).extend(blocks)
                super().looked_up(blocks, half)

        class Link(corridor.ModelLink):
            def __init__(self):
                super().__init__()
                self.units[1] = (raster.RAST, Noting(self.mem))

        for show in ("walls", "lights", "both"):
            link = Link()
            corridor.draw(link, show, trilinear=True, one_pass=True, say=lambda _text: None)

        def misses(blocks, places):
            there, count = {}, 0
            for block in blocks:
                count += there.get(block % places) != block
                there[block % places] = block
            return count

        apart = misses(asked["walls"], 512) + misses(asked["lights"], 512)
        assert len(asked["both"]) == len(asked["walls"]) + len(asked["lights"])
        assert len(link.units[1][1].fetched) == apart
        return
    said = []
    two = corridor.draw(corridor.ModelLink(), dither=False, say=lambda _text: None)
    one = corridor.draw(corridor.ModelLink(), dither=False, one_pass=True, say=said.append)
    assert len(said) == 1 and f"{corridor.W * corridor.H} pixels, {corridor.W * corridor.H} written" in said[0]
    apart = [abs((a >> at & top) - (b >> at & top)) for a, b in zip(one, two) for at, top in ((11, 31), (5, 63), (0, 31))]
    assert max(apart) <= 2 and 0 < sum(apart) < 0.5 * len(apart)


# ---- vertex alpha (docs/vertex-alpha.md) ----------------------------------------
# Not in the format "pc_setup", which has no words for it: these go through
# the other two by themselves.
SETUP_FORMATS = FORMATS[1:]


def alpha_setup(fmt, width=48, height=40, **more):
    mem = CountingMemory()
    model = rm.RasterModel(mem, **more)
    link = ModelLink(model)
    r = BufferRaster(link, 0, width, height)
    r.send_as(fmt)
    r.depth(test=False, write=False)
    return mem, model, link, r


@once
@pytest.mark.parametrize("fmt", SETUP_FORMATS)
def test_vertex_alpha_follows_the_plane(fmt):
    """Seen through the alpha test, which is all about the alpha: with the
    reference value n and "gequal" those pixels are drawn at which the plane
    through the three vertices' alphas, to the nearest whole number, is n or
    more. The plane is worked out exactly here."""
    rng = random.Random(601)
    drawn = left_out = 0
    for n in range(40):
        mem, model, link, r = alpha_setup(fmt)
        tri = [(rng.uniform(-10, 58), rng.uniform(-10, 50), 100) for _ in range(3)]
        a, b, c = (sub(vertex) for vertex in tri)
        longest = max(math.dist(p[:2], q[:2]) for p, q in ((a, b), (b, c), (c, a)))
        if abs(area2(a, b, c)) < 4 * SUB * longest:              # (thinner than a few pixels: nothing is promised)
            continue
        alphas = [rng.choice([0, 255, rng.randrange(256)]) for _ in range(3)]
        there = covered(a, b, c, 48, 40)
        for ref in (1, 64, 128, 200, 255):
            r.alpha_test("gequal", ref)
            mem.clear()
            r.triangle(*tri, colors=[(*random_colours(rng)[0], alpha) for alpha in alphas])
            for x, y in there:
                exact = plane_at(a, b, c, alphas, x, y)
                if abs(exact - (ref - Fraction(1, 2))) > Fraction(1, 32):      # (the gradients are rounded)
                    assert (y * 48 + x in mem) == (exact > ref - Fraction(1, 2)), (n, ref, x, y, float(exact))
                    drawn, left_out = drawn + (y * 48 + x in mem), left_out + (y * 48 + x not in mem)
            assert set(mem) <= {y * 48 + x for x, y in there}
    assert drawn > 5000 and left_out > 5000


@once
@pytest.mark.parametrize("fmt", SETUP_FORMATS)
def test_the_product_of_three_alphas(fmt):
    """The constant alpha, the vertices' and the texture's: 255 of any of
    them leaves the product of the others, 0 of any makes it 0, and it is at
    most 2 below the exact product. The vertices' colour is not touched by it."""
    mem, model, link, r = alpha_setup(fmt, 16, 2)
    textures = raster.Textures(r, 0x4000)
    row = [raster.argb4444(255, 255, 255, 17 * a) for a in range(16)]
    texture = textures.add([row, row], levels=False, format="argb4444")
    r.texture(texture, filter=False)
    square = [(0, 0, 0), (32, 0, 0), (0, 4, 0)]
    for constant in (255, 128, 1, 0, 200):
        for vertex in (255, 254, 128, 127, 1, 0):
            for textured in (True, False):
                for at in range(32):
                    dict.__setitem__(mem, at, 0x1234)
                r.blend(True, constant)
                r.triangle(*square, colors=[(250, 130, 60, vertex)] * 3, uvs=[(0, 0), (32, 0), (0, 4)] if textured else None)
                for x in range(16):
                    texel = 17 * x if textured else 255
                    alpha = (constant * (vertex + 1) >> 8) * (texel + 1) >> 8
                    known = [part for part in (constant, vertex, texel) if part != 255]
                    if len(known) < 2:
                        assert alpha == (known or [255])[0]
                    assert Fraction(constant * vertex * texel, 255 * 255) - 2 < alpha <= min(constant, vertex, texel)
                    weight = alpha + (alpha >> 7)
                    want = [d + ((c - d) * weight >> 8) for c, d in zip((250, 130, 60), rm.expand565(0x1234))]
                    assert mem[x] == rm.to565(*want, 0, 0, False), (constant, vertex, textured, x)


@once
@pytest.mark.parametrize("fmt", SETUP_FORMATS)
@pytest.mark.parametrize("combine", (None,) + raster.COMBINES)
def test_one_alpha_at_all_vertices_is_a_constant_alpha(fmt, combine):
    """In every state there is, with none, one or two textures in each combine
    mode: colour for colour and depth for depth. With 255 that is the
    picture without vertex alpha."""
    rng = random.Random(f"{fmt} {combine}")
    drawn = 0
    for n in range(40):
        seed, ways, vertex = rng.getrandbits(32), [], rng.choice([255, 255, 0, rng.randrange(256)])
        for at_vertices in (False, True):
            again = random.Random(seed)
            mem, model, link, r = alpha_setup(fmt, 40, 30)
            put_random_texels(link.mem_write, again, 0x4000, 5, 4, levels=True)
            link.mem_write(0, [again.getrandbits(16) for _ in range(40 * 30)])
            r.clear_depth(0x8000)
            r.texture(0x4000, (32, 16), filter=again.random() < 0.6, levels=again.random() < 0.7, format=again.choice(raster.TEX_FORMATS))
            r.trilinear(again.random() < 0.5)
            put_random_state(r, again)
            constant = r._blend & 0xFF
            if not at_vertices:
                r._set(raster.RAST_BLEND, r._blend & ~0xFF | constant * (vertex + 1) >> 8)
            if combine:
                r.texture2(0x4000, (8, 8), combine=combine, levels=again.random() < 0.5, trilinear=again.random() < 0.5)
            for _ in range(3):
                points = [(again.uniform(-10, 50), again.uniform(-10, 40), again.randrange(65536)) for _ in range(3)]
                colours, more = random_colours(again), {}
                if combine or again.random() < 0.5:
                    more["uvs"], more["uvs2"] = ([(again.uniform(-60, 60), again.uniform(-60, 60)) for _ in range(3)] for _ in range(2))
                    if again.random() < 0.5:
                        more["ws"] = [again.uniform(1, 9) for _ in range(3)]
                r.triangle(*points, colors=[(*colour, vertex) for colour in colours] if at_vertices else colours, **more)
            assert bool(model.mode & rm.MODE_VERTEX_ALPHA) == at_vertices or not r.triangles
            ways.append((dict(mem), model.depth, model.counters))
            drawn += at_vertices and model.counters[rm.WRITTEN]
        assert ways[0] == ways[1], (n, vertex)
    assert drawn > 5000


@once
def test_where_there_is_no_vertex_alpha():
    """The mode bit alone does nothing: not without shading, not in a list
    of gradients, also right after a triangle that had alpha; and not in a
    design without it, which draws such vertices opaque."""
    tri = [(0, 0, 0), (40, 0, 0), (0, 30, 0)]
    clear, solid = [(9, 200, 30, 0)] * 3, [(9, 200, 30)] * 3
    mem, model, link, r = alpha_setup("unindexed")
    r.alpha_test("gequal", 255)

    def pixels(draw):
        mem.clear()
        draw()
        return len(mem)

    whole = pixels(lambda: r.triangle(*tri, colors=solid))
    assert whole > 500 and pixels(lambda: r.triangle(*tri, colors=clear)) == 0
    assert model.mode & rm.MODE_VERTEX_ALPHA
    # A list of gradients with the bit on, straight to the register.
    words = raster.triangle_words(*(sub(vertex) for vertex in tri), colors=solid)

    def gradients():
        link.write(raster.RAST_MODE, rm.MODE_SHADE | rm.MODE_VERTEX_ALPHA)
        link.write_block(raster.RAST_PARAM, words)
    assert pixels(gradients) == whole

    def unshaded():
        link.write(raster.RAST_MODE, rm.MODE_SETUP | rm.MODE_VERTEX_ALPHA)
        link.write_block(raster.RAST_PARAM, raster.triangle_words(*(sub(vertex) for vertex in tri), fpga_setup=True))
    assert pixels(unshaded) == whole
    # A design from before it.
    for fmt in SETUP_FORMATS:
        mem, model, link, r = alpha_setup(fmt, vertex_alpha=False, color_combine=False, texture_mix=False)
        assert model.read(rm.CAPS) == 0x020047FF and not raster.has_vertex_alpha(link)
        r.alpha_test("gequal", 255)
        assert pixels(lambda: r.triangle(*tri, colors=clear)) == whole and not model.read(rm.MODE) & rm.MODE_VERTEX_ALPHA


@once
def test_vertex_alpha_and_the_library():
    """The words, what is refused, what vertices of both kinds make, and that
    mip levels are drawn as ever afterwards."""
    vert = raster.make_vertex((1, 2, 3), (0x12, 0x34, 0x56, 0x78))
    assert raster.vertex_words(vert)[3:] == [0x1234, 0x7856]
    assert raster.vertex_words(raster.make_vertex((1, 2, 3), (0x12, 0x34, 0x56)))[3:] == [0x1234, 0x0056]
    tri = [(0, 0, 0), (40, 0, 0), (0, 30, 0)]
    with_alpha, without = [(9, 200, 30, 7)] * 3, [(9, 200, 30)] * 3
    for fmt in FORMATS:
        mem, model, link, r = alpha_setup(fmt)
        for wrong in (with_alpha[:2] + without[:1], [(1, 2, 3, 256)] * 3, [(1, 2, 3, -1)] * 3, [(1, 2)] * 3):
            with pytest.raises(ValueError):
                r.triangle(*tri, colors=wrong)
            with pytest.raises(ValueError):
                r.load_vertices(0, tri, colors=wrong)
        if fmt == "pc_setup":
            with pytest.raises(ValueError, match="pc_setup"):
                r.triangle(*tri, colors=with_alpha)
            continue
        assert r.triangle(*tri, colors=with_alpha) and model.mode & rm.MODE_VERTEX_ALPHA
        assert r.triangle(*tri, colors=without) and not model.mode & rm.MODE_VERTEX_ALPHA
        assert r.triangle(*tri, colors=with_alpha) and r.triangle(*tri) and not model.mode & (rm.MODE_VERTEX_ALPHA | rm.MODE_SHADE)
    # Indexed: the alpha counts if every vertex that is used has one.
    r.load_vertices(0, tri, colors=with_alpha)
    r.load_vertices(3, tri, colors=without)
    for indices, on in (((0, 1, 2), True), ((0, 1, 5), False), ((3, 4, 5), False)):
        r.draw_indexed(indices)
        assert bool(model.mode & rm.MODE_VERTEX_ALPHA) == on and model.mode & rm.MODE_SHADE
    # A texture's mip levels, drawn right after vertices with an alpha of 0.
    levels = []
    for before in (None, [(9, 200, 30, 0)] * 3):
        mem, model, link, r = alpha_setup("indexed")
        texture = raster.Textures(r, 0x4000).room(8)
        link.mem_write(texture.base, range(0, 64 * 999, 999))
        if before:
            r.blend(True, 9)
            r.triangle(*tri, colors=before)
        r.make_levels(texture)
        levels.append([mem[texture.base + at] for at in range(64 + 16 + 4 + 1)])
        assert bool(model.mode & rm.MODE_VERTEX_ALPHA) == bool(before)
    assert levels[0] == levels[1]


# ---- the colour combine mode (docs/vertex-alpha.md, part 2) ----------------------
def clamped(value):
    return min(255, max(0, value))


# Each mode in numbers of its own: of the texture's part, the colour's, and the texture's alpha.
COLOR_WAYS = {
    "modulate": lambda t, c, a: t * (c + 1) // 256,
    "modulate2x": lambda t, c, a: clamped(t * (c + 1) // 128),
    "add": lambda t, c, a: clamped(t + c),
    "add_signed": lambda t, c, a: clamped(t + c - 128),
    "decal": lambda t, c, a: c + math.floor(Fraction((t - c) * (a + (a >= 128)), 256)),
}
WHOLE = [(0, 0, 0), (128, 0, 0), (0, 128, 0)]


def as565(parts):
    red, green, blue = parts
    return (red >> 3) << 11 | (green >> 2) << 5 | blue >> 3


@once
def test_the_colour_combine_modes():
    """Every part that a texel can have with 30 of a vertex colour, in each
    mode; in decal with each of the 16 alphas. And what the modes leave as it
    is: that is exact."""
    assert tuple(COLOR_WAYS) == raster.COLOR_COMBINES
    colours = [0, 1, 2, 7, 8, 63, 64, 100, 126, 127, 128, 129, 130, 191, 192, 200, 247, 248, 253, 254, 255, *range(20, 56, 4)]
    # Opaque texels of 5 and 6 bits a part: u goes through them.
    mem, model, link, r = alpha_setup("unindexed", 64, 1)
    link.mem_write(0x4000, raster.texture_words([[(x >> 1) << 11 | x << 5 | x >> 1 for x in range(64)]] * 64, levels=False))
    r.texture(0x4000, 64, filter=False)
    for mode, way in COLOR_WAYS.items():
        r.color_combine(mode)
        for n, colour in enumerate(colours):
            own = (colour, colours[n - 1], colours[n - 2])
            r.triangle(*WHOLE, uvs=[(0, 0), (128, 0), (0, 128)], colors=[own] * 3)
            for x in range(64):
                texel = ((x >> 1) << 3 | x >> 3, x << 2 | x >> 4, (x >> 1) << 3 | x >> 3)
                assert mem[x] == as565([way(t, c, 255) for t, c in zip(texel, own)]), (mode, x, own)
    # Decal: 16 alphas by 16 greys.
    mem, model, link, r = alpha_setup("unindexed", 16, 16)
    link.mem_write(0x4000, raster.texture_words([[a << 12 | grey << 8 | (15 - grey) << 4 | grey for grey in range(16)] for a in range(16)], levels=False,
                                                format="argb4444"))
    r.texture(0x4000, 16, filter=False, format="argb4444")
    r.color_combine("decal")
    for n, colour in enumerate(colours):
        own = (colour, colours[n - 1], colours[n - 2])
        r.triangle(*WHOLE, uvs=[(0, 0), (128, 0), (0, 128)], colors=[own] * 3)
        for a in range(16):
            for grey in range(16):
                texel = (17 * grey, 17 * (15 - grey), 17 * grey)
                want = [COLOR_WAYS["decal"](t, c, 17 * a) for t, c in zip(texel, own)]
                assert a not in (0, 15) or want == list(texel if a else own)
                assert all(min(t, c) <= w <= max(t, c) for t, c, w in zip(texel, own, want))
                assert mem[a * 16 + grey] == as565(want), (a, grey, own)
    # White or black, or the middle, that leaves the texture as it is.
    for part in range(256):
        assert COLOR_WAYS["modulate"](part, 255, 0) == COLOR_WAYS["add"](part, 0, 0) == COLOR_WAYS["add_signed"](part, 128, 0) == part
        assert COLOR_WAYS["modulate2x"](part, 127, 0) == part


@once
@pytest.mark.parametrize("mode", raster.COLOR_COMBINES)
def test_the_colour_combine_mode_after_two_textures(mode):
    """In every combine mode of the two textures: first those two, then the
    triangle's colour, and decal goes by the first texture's alpha."""
    rng = random.Random(f"two and {mode}")
    mem, model, link, r = alpha_setup("indexed", 8, 8)
    r.color_combine(mode)
    decided = 0
    for combine in raster.COMBINES:
        for _ in range(60):
            first, second, colour = (rng.getrandbits(16) for _ in range(3))
            link.mem_write(0x4000, [first])
            link.mem_write(0x8000, [second])
            r.texture(0x4000, 1, format="argb4444", filter=rng.random() < 0.5)
            r.texture2(0x8000, 1, format="argb4444", combine=combine, filter=rng.random() < 0.5)
            r.triangle(*WHOLE, uvs=[(0, 0), (1, 0), (0, 1)], uvs2=[(0, 0), (1, 0), (0, 1)], color=colour)
            parts = lambda word: [17 * (word >> at & 15) for at in (8, 4, 0)]  # noqa: E731
            both = [COLOR_WAYS[combine](a, b, None) for a, b in zip(parts(first), parts(second))]
            want = [COLOR_WAYS[mode](t, c, 17 * (first >> 12)) for t, c in zip(both, rm.expand565(colour))]
            assert set(mem.values()) - {first, second} <= {as565(want)} and mem[0] == as565(want), (combine, first, second, colour)
            other = [COLOR_WAYS[mode](t, c, 17 * (second >> 12)) for t, c in zip(both, rm.expand565(colour))]
            decided += as565(other) != as565(want)
    assert decided > 150 or mode != "decal"


@once
@pytest.mark.parametrize("fmt", SETUP_FORMATS)
@pytest.mark.parametrize("mode", raster.COLOR_COMBINES)
def test_an_alpha_left_out_is_an_alpha_of_255(fmt, mode):
    """In random states, with one and two textures. The vertices' alpha left
    out: the picture is that of vertices without. The texture's: that of the
    same texture with all its texels opaque (but for decal, whose colour goes
    by it; there it is the alpha test that sees it, in the next test)."""
    rng = random.Random(f"{fmt} {mode} left out")
    drawn = 0
    for n in range(40):
        seed, ways, no_texture = rng.getrandbits(32), [], mode != "decal" and n % 2
        for left_out in (True, False):
            again = random.Random(seed)
            mem, model, link, r = alpha_setup(fmt, 40, 30)
            texels = [again.getrandbits(16) for _ in range(1024)]
            link.mem_write(0x4000, [texel | 0xF000 for texel in texels] if no_texture and not left_out else texels)
            link.mem_write(0x8000, [again.getrandbits(16) for _ in range(1024)])
            link.mem_write(0, [again.getrandbits(16) for _ in range(40 * 30)])
            r.clear_depth(0x8000)
            r.texture(0x4000, (32, 16), filter=again.random() < 0.6, levels=again.random() < 0.7, format="argb4444")
            r.texture2(0x8000, 8, combine=again.choice(raster.COMBINES))
            r.trilinear(again.random() < 0.5)
            put_random_state(r, again)
            other = again.random() < 0.5
            if no_texture:
                r.color_combine(mode, texture_alpha=not left_out, vertex_alpha=other)
            else:
                r.color_combine(mode, texture_alpha=other, vertex_alpha=False if left_out else other)
            for _ in range(3):
                points = [(again.uniform(-10, 50), again.uniform(-10, 40), again.randrange(65536)) for _ in range(3)]
                colours = [(*colour, again.randrange(256)) for colour in random_colours(again)]
                more = {"uvs": [(again.uniform(-60, 60), again.uniform(-60, 60)) for _ in range(3)]}
                if again.random() < 0.5:
                    more["uvs2"] = [(again.uniform(-60, 60), again.uniform(-60, 60)) for _ in range(3)]
                r.triangle(*points, colors=colours if no_texture or left_out else [colour[:3] for colour in colours], **more)
            ways.append(({at: word for at, word in mem.items() if at < 0x4000}, model.depth, model.counters))
            drawn += model.counters[rm.WRITTEN]
        assert ways[0] == ways[1], n
    assert drawn > 5000


@once
def test_the_pixels_alpha_with_each_alpha_left_out():
    """All four ways, seen through the alpha test, in every mode: it is the
    product of those that are left. And without texture only the vertices' bit counts, and no mode."""
    mem, model, link, r = alpha_setup("indexed", 8, 8)
    link.mem_write(0x4000, [0x9A53])
    r.texture(0x4000, 1, format="argb4444", filter=False)
    r.blend(False, 200)
    for mode in raster.COLOR_COMBINES:
        for textured in (True, False):
            for texture_alpha in (True, False, None):
                for vertex_alpha in (True, False):
                    r.color_combine(mode, texture_alpha, vertex_alpha)
                    alpha = 200
                    if vertex_alpha:
                        alpha = alpha * (170 + 1) // 256
                    if textured and (mode != "decal" if texture_alpha is None else texture_alpha):
                        alpha = alpha * (0x99 + 1) // 256
                    for ref, passes in ((alpha, True), (alpha + 1, False), (alpha - 1, False)):
                        r.alpha_test("equal", ref)
                        dict.__setitem__(mem, 0, 0x1357)
                        r.triangle(*WHOLE, colors=[(90, 180, 33, 170)] * 3, uvs=[(0, 0), (1, 0), (0, 1)] if textured else None)
                        assert (mem[0] != 0x1357) == passes, (mode, textured, texture_alpha, vertex_alpha, ref)
                        assert textured or not passes or mem[0] == as565((90, 180, 33))


@once
def test_the_colour_combine_register():
    """What it keeps, what 5 to 7 are, a design without it, what the library
    writes and refuses; and mip levels are drawn as ever while a mode is on."""
    model, before = rm.CachedRasterModel({}), rm.CachedRasterModel({}, color_combine=False, texture_mix=False)
    for unit, kept in ((model, 0x37), (before, 0)):
        assert unit.read(rm.COMBINE) == 0
        unit.write(rm.COMBINE, 0xFFFFFFFF)
        assert unit.read(rm.COMBINE) == kept and unit.read(rm.TEX_LOD) == unit.read(rm.TEX2_SIZE) == unit.read(rm.TEX_SIZE) == 0
    assert before.read(rm.CAPS) == 0x02004FFF and not raster.has_color_combine(ModelLink(before))
    model.write(rm.TEX_LOD, 0xFFFFFFFF)
    assert model.read(rm.COMBINE) == 0x37

    mem, model, link, r = alpha_setup("indexed", 8, 8)
    assert model.read(rm.COMBINE) == 0 and (rm.COMBINE, 0) in link.sent       # whatever a program before left there
    for number, mode in enumerate(raster.COLOR_COMBINES):
        r.color_combine(mode)
        assert model.read(rm.COMBINE) == number | (raster.COMBINE_NO_TEX_ALPHA if mode == "decal" else 0)
    r.color_combine("decal", texture_alpha=True, vertex_alpha=False)
    assert model.read(rm.COMBINE) == 4 | raster.COMBINE_NO_VTX_ALPHA
    with pytest.raises(ValueError):
        r.color_combine("subtract")
    assert model.read(rm.COMBINE) == 4 | raster.COMBINE_NO_VTX_ALPHA
    link.mem_write(0x4000, [0x7A53])
    r.texture(0x4000, 1, format="argb4444", filter=False)
    seen = []
    for number in range(4, 8):
        link.write(raster.RAST_COMBINE, number)
        r.triangle(*WHOLE, uvs=[(0, 0), (1, 0), (0, 1)], color=0x1C7F)
        seen.append(mem[0])
    assert len(set(seen)) == 1 and seen[0] not in (0x1C7F, 0)

    levels = []
    for mode in (None,) + raster.COLOR_COMBINES:
        mem, model, link, r = alpha_setup("indexed")
        texture = raster.Textures(r, 0x4000).room(8)
        link.mem_write(texture.base, range(0, 64 * 999, 999))
        if mode:
            r.color_combine(mode, vertex_alpha=False)
        was = model.read(rm.COMBINE)
        r.make_levels(texture)
        assert model.read(rm.COMBINE) == was == r._combine and (was != 0) == bool(mode)
        levels.append([mem[texture.base + at] for at in range(64 + 16 + 4 + 1)])
    assert all(those == levels[0] for those in levels)


# ---- two textures mixed by an alpha (docs/vertex-alpha.md, part 3) ---------------
MIXES = raster.TEXTURE_COMBINES[4:]
SQUARE_UV = [(0, 0), (128, 0), (0, 128)]


def between(first, second, alpha):
    """In numbers of its own: so far from the one to the other, rounded down."""
    return math.floor(first + Fraction((second - first) * (alpha + (alpha >= 128)), 256))


def as4444(word):
    return [17 * (word >> at & 15) for at in (8, 4, 0)], 17 * (word >> 12)


@once
def test_two_textures_mixed_by_the_vertices_alpha():
    """All 256 alphas, with 64 greys of the first texture against as many of the
    second: exact at both ends, never outside of the two, and never back."""
    assert raster.TEXTURE_COMBINES == raster.COMBINES + ("mix_vertex_alpha", "mix_texture_alpha")
    mem, model, link, r = alpha_setup("indexed", 64, 1)
    grey = lambda n: ((n >> 1) << 3 | n >> 3, n << 2 | n >> 4, (n >> 1) << 3 | n >> 3)  # noqa: E731
    for turn in (5, 23, 37):
        there = [(x * turn + 11) % 64 for x in range(64)]
        link.mem_write(0x4000, raster.texture_words([[(x >> 1) << 11 | x << 5 | x >> 1 for x in range(64)]] * 64, levels=False))
        link.mem_write(0x8000, raster.texture_words([[(x >> 1) << 11 | x << 5 | x >> 1 for x in there]] * 64, levels=False))
        r.texture(0x4000, 64, filter=False)
        r.texture2(0x8000, 64, filter=False, combine="mix_vertex_alpha")
        before = [grey(x) for x in range(64)]
        for alpha in range(256):
            r.triangle(*WHOLE, uvs=SQUARE_UV, uvs2=SQUARE_UV, colors=[(255, 255, 255, alpha)] * 3)
            now = []
            for x in range(64):
                a, b = grey(x), grey(there[x])
                want = [between(p, q, alpha) for p, q in zip(a, b)]
                assert alpha not in (0, 255) or want == list(b if alpha else a)
                assert all(min(p, q) <= w <= max(p, q) for p, q, w in zip(a, b, want))
                assert all((w - v) * (q - p) >= 0 for p, q, v, w in zip(a, b, before[x], want))
                assert mem[x] == as565(want), (turn, alpha, x)
                now.append(want)
            before = now


@once
def test_two_textures_mixed_by_the_second_ones_alpha():
    """Every alpha and grey of a texel with 4 bits a part, on 40 colours. The pixel's
    alpha stays the first texture's: the alpha test sees no other."""
    rng = random.Random(701)
    mem, model, link, r = alpha_setup("indexed", 16, 16)
    link.mem_write(0x8000, raster.texture_words([[a << 12 | g << 8 | (15 - g) << 4 | g for g in range(16)] for a in range(16)], levels=False,
                                                format="argb4444"))
    r.texture2(0x8000, 16, filter=False, format="argb4444", combine="mix_texture_alpha")
    for n in range(40):
        first = rng.choice([0x0000, 0xFFFF, rng.getrandbits(16)]) & 0x0FFF | rng.randrange(1, 15) << 12
        link.mem_write(0x4000, [first])
        r.texture(0x4000, 1, format="argb4444", filter=False)
        parts, own_alpha = as4444(first)
        for ref, passes in ((own_alpha, True), (own_alpha + 1, False), (own_alpha - 1, False)):
            r.alpha_test("equal", ref)
            for at in range(256):
                dict.__setitem__(mem, at, None)
            r.triangle(*WHOLE, uvs=SQUARE_UV, uvs2=SQUARE_UV)
            for a in range(16):
                for g in range(16):
                    texel = (17 * g, 17 * (15 - g), 17 * g)
                    want = [between(p, q, 17 * a) for p, q in zip(parts, texel)]
                    assert a not in (0, 15) or want == list(texel if a else parts)
                    assert mem[a * 16 + g] == (as565(want) if passes else None), (first, a, g, ref)


@once
@pytest.mark.parametrize("fmt", SETUP_FORMATS)
def test_the_mix_follows_the_vertices_alpha(fmt):
    """From a black texture to a white one: how bright a pixel is says which
    alpha it had, and that is the plane's through the three vertices, to the nearest
    whole number. The plane is worked out exactly here."""
    rng = random.Random(702)
    seen = set()
    count = 0
    for n in range(60):
        mem, model, link, r = alpha_setup(fmt)
        r.dither(False)
        link.mem_write(0x4000, [0x0000])
        link.mem_write(0x8000, [0xFFFF])
        r.texture(0x4000, 1)
        r.texture2(0x8000, 1, combine="mix_vertex_alpha")
        tri = [(rng.uniform(-10, 58), rng.uniform(-10, 50), 100) for _ in range(3)]
        a, b, c = (sub(vertex) for vertex in tri)
        if abs(area2(a, b, c)) < 4 * SUB * max(math.dist(p[:2], q[:2]) for p, q in ((a, b), (b, c), (c, a))):
            continue
        alphas = [rng.choice([0, 255, rng.randrange(256)]) for _ in range(3)]
        r.triangle(*tri, uvs=[(0, 0)] * 3, uvs2=[(0, 0)] * 3, colors=[(255, 255, 255, alpha) for alpha in alphas])
        for x, y in covered(a, b, c, 48, 40):
            exact = plane_at(a, b, c, alphas, x, y)
            near = {min(255, max(0, math.floor(exact + Fraction(1, 2) + off))) for off in (Fraction(-1, 32), Fraction(1, 32))}
            assert mem[y * 48 + x] in {as565([between(0, 255, alpha)] * 3) for alpha in near}, (n, x, y, float(exact))
            seen.add(mem[y * 48 + x])
            count += 1
    assert count > 8000 and len(seen) == 64


@once
@pytest.mark.parametrize("mode", raster.COLOR_COMBINES)
def test_the_colour_combine_mode_after_a_mix(mode):
    """First the mix, then the triangle's colour; decal by the first texture's alpha,
    also where the mix is by the second's."""
    rng = random.Random(f"mix and {mode}")
    mem, model, link, r = alpha_setup("indexed", 8, 8)
    r.color_combine(mode)
    for combine in MIXES:
        decided = 0
        for _ in range(120):
            first, second = rng.getrandbits(16), rng.getrandbits(16)
            colour = [rng.randrange(256) for _ in range(4)]
            link.mem_write(0x4000, [first])
            link.mem_write(0x8000, [second])
            r.texture(0x4000, 1, format="argb4444", filter=rng.random() < 0.5)
            r.texture2(0x8000, 1, format="argb4444", combine=combine, filter=rng.random() < 0.5)
            r.triangle(*WHOLE, uvs=[(0, 0)] * 3, uvs2=[(0, 0)] * 3, colors=[colour] * 3)
            (one, its), (two, others) = as4444(first), as4444(second)

            def result(by, a):
                return as565([COLOR_WAYS[mode](between(p, q, by), c, a) for p, q, c in zip(one, two, colour)])

            by, wrong = (colour[3], others) if combine == "mix_vertex_alpha" else (others, colour[3])
            assert mem[0] == result(by, its), (combine, first, second, colour)
            decided += result(by, its) not in (result(wrong, its), result(by, others) if mode == "decal" else None)
        assert decided > 40


def test_a_mix_by_the_second_textures_alpha_is_a_decal():
    """In random states, whatever the second texture's format, filtering and
    levels: over a first texture of one colour it is what the same texture alone is as a
    decal on that colour. So the second one's alpha is filtered as the first one's."""
    rng = random.Random(f"decal {FORMAT}")
    drawn, pictures = 0, set()
    for n in range(60):
        seed, ways = rng.getrandbits(32), []
        for alone in (True, False):
            again = random.Random(seed)
            mem, model, link, r = setup(40, 30)
            colour, fmt = again.getrandbits(16), again.choice(raster.TEX_FORMATS)
            link.mem_write(0, [again.getrandbits(16) for _ in range(40 * 30)])
            link.mem_write(0x4000, [colour] * 64)
            put_random_texels(link.mem_write, again, 0x8000, 5, 4, levels=True)
            levels = again.random() < 0.7 and FORMAT != "pc_setup"         # (which has no triangle LOD for a second texture)
            look = dict(filter=again.random() < 0.6, levels=levels, format=fmt, clamp=again.random() < 0.3)
            trilinear, bias, under = again.random() < 0.5, again.choice([0, 0, -1, 1.5]), again.random() < 0.5
            put_random_state(r, again)
            r.clear_depth(0x8000)
            if alone:
                r.texture(0x8000, (32, 16), **look)
                r.trilinear(trilinear)
                r.mip(bias=bias)
                r.color_combine("decal")
            else:
                r.texture(0x4000, 8, filter=under)
                r.texture2(0x8000, (32, 16), trilinear=trilinear, combine="mix_texture_alpha", **look)
                r.mip(bias=1, bias2=bias)
            for _ in range(3):
                points = [(again.uniform(-10, 50), again.uniform(-10, 40), again.randrange(65536)) for _ in range(3)]
                reach = again.choice([20, 200])
                uvs = [(again.uniform(-reach, reach), again.uniform(-reach, reach)) for _ in range(3)]
                more = {"ws": [again.uniform(1, 6) for _ in range(3)]} if again.random() < 0.5 else {}
                r.triangle(*points, uvs=uvs, color=colour, **more) if alone else r.triangle(*points, uvs=uvs, uvs2=uvs, **more)
            ways.append(({at: word for at, word in mem.items() if at < 0x4000}, model.depth, model.counters[rm.WRITTEN]))
            drawn += model.counters[rm.WRITTEN]
            pictures.add((fmt, levels, trilinear))
        assert ways[0] == ways[1], (n, seed)
    assert drawn > 8000 and len(pictures) >= 6


def test_where_a_mix_has_no_alpha_to_go_by():
    """That is an alpha of 255: vertices without one, and a second texture whose
    format has none. The second texture is then all there is to see; and with no
    second texture on a triangle, the mode is nothing to it."""
    rng = random.Random(f"no alpha {FORMAT}")
    for n in range(24):
        seed, ways = rng.getrandbits(32), []
        by_vertices = n % 2 == 0
        for way in ("mixed", "white under it", "one", "one, no mode"):
            again = random.Random(seed)
            mem, model, link, r = setup(40, 30)
            link.mem_write(0, [again.getrandbits(16) for _ in range(40 * 30)])
            texels = [again.getrandbits(16) for _ in range(64)]
            link.mem_write(0x4000, [0xFFFF] * 64 if way == "white under it" else texels)
            put_random_texels(link.mem_write, again, 0x8000, 4, 4)
            put_random_state(r, again)
            r.clear_depth(0x8000)
            r.texture(0x4000, 8, filter=False)
            mix = "mix_vertex_alpha" if by_vertices else "mix_texture_alpha"
            r.texture2(0x8000, 16, format=again.choice(raster.TEX_FORMATS) if by_vertices else "rgb565",
                       combine="modulate" if way in ("white under it", "one, no mode") else mix)
            points = [(again.uniform(-10, 50), again.uniform(-10, 40), again.randrange(65536)) for _ in range(3)]
            uvs = [(again.uniform(-60, 60), again.uniform(-60, 60)) for _ in range(3)]
            colours = random_colours(again) if again.random() < 0.6 else None
            r.triangle(*points, uvs=uvs, colors=colours, **({} if way.startswith("one") else {"uvs2": uvs}))
            ways.append(({at: word for at, word in mem.items() if at < 0x4000}, model.depth))
        assert ways[0] == ways[1] and ways[2] == ways[3], n


@once
@pytest.mark.parametrize("fmt", SETUP_FORMATS)
def test_the_mix_goes_by_the_vertices_alpha_alone(fmt):
    """Not by the constant alpha, and not less when COMBINE leaves the vertices' alpha
    out of the pixel's alpha. That one is what it is without a mix."""
    rng = random.Random(f"alone {fmt}")
    for _ in range(30):
        seed, pictures, passed = rng.getrandbits(32), [], {}
        for constant, vertex_alpha, combine in ((255, True, MIXES[0]), (90, True, MIXES[0]), (255, False, MIXES[0]), (90, True, "add"),
                                                (90, False, MIXES[0]), (90, False, "add")):
            again = random.Random(seed)
            mem, model, link, r = alpha_setup(fmt)
            for at in (0x4000, 0x8000):
                put_random_texels(link.mem_write, again, at, 3, 3)
            r.texture(0x4000, 8, format="argb4444")
            r.texture2(0x8000, 8, format="argb4444", combine=combine)
            r.color_combine(vertex_alpha=vertex_alpha)
            points = [(again.uniform(-10, 58), again.uniform(-10, 50), 100) for _ in range(3)]
            uvs = [(again.uniform(-20, 20), again.uniform(-20, 20)) for _ in range(3)]
            colours = [(*colour, again.randrange(256)) for colour in random_colours(again)]
            for ref in (None, 40):
                r.blend(False, constant)
                r.alpha_test("always" if ref is None else "gequal", ref or 0)
                mem.clear() if ref else None
                if ref:
                    again = random.Random(seed)
                    for at in (0x4000, 0x8000):
                        put_random_texels(link.mem_write, again, at, 3, 3)
                r.triangle(*points, uvs=uvs, uvs2=uvs, colors=colours)
                there = {at: word for at, word in mem.items() if at < 0x4000}
                if ref:
                    passed[constant, vertex_alpha, combine] = set(there)
                elif combine != "add":
                    pictures.append(there)
        assert all(picture == pictures[0] for picture in pictures)
        for vertex_alpha in (True, False):
            assert passed[90, vertex_alpha, MIXES[0]] == passed[90, vertex_alpha, "add"]


@once
def test_the_mixs_register():
    """What is kept; what 6 and 7 are; a design without the mix, and one without a second
    texture; what the library writes and refuses; and mip levels drawn while it is on."""
    model, before, one = rm.CachedRasterModel({}), rm.CachedRasterModel({}, texture_mix=False), rm.CachedRasterModel({}, two_textures=False)
    for unit, kept, caps in ((model, 0x3FF88, 0x02007FFF), (before, 0x2FF88, 0x02005FFF), (one, 0, 0x020059FF)):
        unit.write(rm.TEX2_SIZE, 0xFFFFFFFF)
        assert unit.read(rm.TEX2_SIZE) == kept and unit.read(rm.CAPS) == caps
        assert raster.has_texture_mix(ModelLink(unit)) == (unit is model)

    seen = {}
    for has in (True, False):
        mem, model, link, r = alpha_setup("indexed", 8, 8, texture_mix=has)
        link.mem_write(0x4000, [0x7A53])
        link.mem_write(0x8000, [0xB1C9])
        r.texture(0x4000, 1, format="argb4444", filter=False)
        for number, combine in enumerate(raster.TEXTURE_COMBINES):
            r.texture2(0x8000, 1, format="argb4444", filter=False, combine=combine)
            assert model.read(rm.TEX2_SIZE) >> 14 & 7 == number & (7 if has else 3)
            assert raster.RAST_TEX2_SIZE - raster.RAST == rm.TEX2_SIZE and link.sent[-1][1] >> 14 & 7 == number
        for number in range(8):
            link.write(raster.RAST_TEX2_SIZE, 2 << 9 | number << 14)
            r.triangle(*WHOLE, uvs=[(0, 0)] * 3, uvs2=[(0, 0)] * 3, colors=[(255, 255, 255, 60)] * 3)
            seen[has, number] = mem[0]
    assert len({seen[True, number] for number in range(6)}) == 6
    assert seen[True, 6] == seen[True, 4] and seen[True, 7] == seen[True, 5]
    assert all(seen[False, number] == seen[True, number & 3] for number in range(8))
    kept = model.read(rm.TEX2_SIZE)
    with pytest.raises(ValueError, match="combined by one of"):
        r.texture2(0x8000, 1, combine="decal")
    with pytest.raises(ValueError):
        r.color_combine("mix_vertex_alpha")
    assert model.read(rm.TEX2_SIZE) == kept

    levels = []
    for combine in raster.TEXTURE_COMBINES:
        mem, model, link, r = alpha_setup("indexed")
        texture = raster.Textures(r, 0x4000).room(8)
        link.mem_write(texture.base, range(0, 64 * 999, 999))
        r.texture2(0x8000, 8, combine=combine)
        r.make_levels(texture)
        levels.append([mem[texture.base + at] for at in range(64 + 16 + 4 + 1)])
    assert all(those == levels[0] for those in levels)


# ---- colour and alpha in perspective (docs/perspective-colour.md) ----------------

def exact_in_perspective(points, near, values, x, y):
    """What `values` at the three vertices are at the centre of pixel x, y, in perspective: a fraction; None outside.
    `near`: the vertices' 1/w, as whole numbers."""
    p = [sub(vertex)[:2] for vertex in points]
    px, py = 16 * x + 8, 16 * y + 8
    turn = lambda a, b: (b[0] - a[0]) * (py - a[1]) - (b[1] - a[1]) * (px - a[0])  # noqa: E731
    parts = [turn(p[1], p[2]), turn(p[2], p[0]), turn(p[0], p[1])]
    if not (min(parts) >= 0 or max(parts) <= 0) or not any(parts):
        return None
    weights = [part * q for part, q in zip(parts, near)]
    return Fraction(sum(w * value for w, value in zip(weights, values)), sum(weights))


def near_whole(exact):
    """The nearest whole number and those beside it, within 0 to 255."""
    middle = math.floor(exact + Fraction(1, 2))
    return {min(max(middle + d, 0), 255) for d in (-1, 0, 1)}


@once
@pytest.mark.parametrize("textured", [False, True])
@pytest.mark.parametrize("ratio", [1, 3, 40, 4000])
def test_colour_in_perspective_is_the_exact_one(ratio, textured):
    """Red, green, blue as they are drawn, and alpha through the alpha test: within one step of the fraction
    worked out here, with vertices up to `ratio` times as far as others; linear colour is not."""
    rng = random.Random(f"{ratio} {textured} exact")
    pixels = off = 0
    for n in range(24):
        points = [(rng.uniform(-10, 58), rng.uniform(-10, 50), 100) for _ in range(3)]
        ws = [1.0, float(ratio), rng.uniform(1, ratio)]
        rng.shuffle(ws)
        colours = [[rng.choice([0, 255, rng.randrange(256)]) for _ in range(4)] for _ in range(3)]
        near = raster.persp_vertices([(0, 0)] * 3, ws)[2]
        ref = rng.randrange(1, 255)
        more = {"uvs": [(rng.uniform(-9, 9), rng.uniform(-9, 9)) for _ in range(3)]} if textured else {}
        pictures = {}
        for how in ("colour", "alpha", "linear"):
            mem, model, link, r = alpha_setup("indexed")
            link.mem_write(0x4000, [0xFFFF])
            r.texture(0x4000, 1, filter=False)
            r.dither(False)
            assert r.perspective_color(how != "linear") == (how != "linear")
            if how == "alpha":
                r.alpha_test("gequal", ref)
            r.triangle(*points, colors=colours if how == "alpha" else [colour[:3] for colour in colours], ws=ws, **more)
            pictures[how] = mem
        for at in pictures["colour"]:
            if at >= 0x4000:
                continue
            here = [exact_in_perspective(points, near, [colour[part] for colour in colours], at % 48, at // 48) for part in range(4)]
            if here[0] is None:
                continue
            pixels += 1
            for kind in ("colour", "linear"):
                word = pictures[kind][at]
                right = all(word >> shift & mask in {value >> cut for value in near_whole(exact)}
                            for exact, shift, mask, cut in zip(here, (11, 5, 0), (31, 63, 31), (3, 2, 3)))
                if kind == "colour":
                    assert right, (n, at, hex(word), [float(exact) for exact in here])
                off += kind == "linear" and not right
            if here[3] >= ref + 1:
                assert at in pictures["alpha"]
            if here[3] < ref - 1:
                assert at not in pictures["alpha"]
    assert pixels > 3000
    assert off == 0 if ratio == 1 else off > pixels / 4


@once
def test_colour_in_perspective_has_no_seam():
    """A floor of two triangles, cut along the one diagonal or the other: the same colours, to a step; with linear colour
    they are far apart. The mix of two textures by the vertices' alpha goes with it."""
    corners = [(4, 38, 0), (44, 38, 0), (20, 4, 0), (28, 4, 0)]
    ws, alphas = [1, 1, 5, 5], [0, 255, 0, 255]             # (the far side is a fifth as wide)
    apart = {}
    for on in (True, False):
        pictures = []
        for three in (((0, 1, 2), (1, 3, 2)), ((0, 1, 3), (0, 3, 2))):
            mem, model, link, r = alpha_setup("indexed")
            link.mem_write(0x4000, [0x0000])
            link.mem_write(0x8000, [0xFFFF])
            r.dither(False)
            r.texture(0x4000, 1, filter=False)
            r.texture2(0x8000, 1, filter=False, combine="mix_vertex_alpha")
            r.perspective_color(on)
            r.load_vertices(0, corners, colors=[(255, 255, 255, alpha) for alpha in alphas], uvs=[(0, 0)] * 4, uvs2=[(0, 0)] * 4, ws=ws)
            for corner in three:
                r.draw_indexed(corner)
            pictures.append({at: word >> 5 & 63 for at, word in mem.items() if at < 0x4000})
        assert pictures[0].keys() == pictures[1].keys() and len(pictures[0]) > 700
        apart[on] = max(abs(pictures[0][at] - pictures[1][at]) for at in pictures[0])
    assert apart[True] <= 1 and apart[False] > 15


@once
def test_colour_in_perspective_stops_at_0_and_255():
    """Where Q has few bits the quotient leaves the range: it is stopped. And white stays white, however far a vertex is."""
    for q in range(1, 3000):
        for part in (0, 1, 128, 255):
            value = rm.perspective_colour((((part << 20) * q + (1 << 27)) >> 28), q)
            assert 0 <= value <= 255 and (part != 255 or q < 128 or value >= 254) and (part or value == 0)
    assert rm.perspective_colour(((255 << 20) * 100 + (1 << 27)) >> 28, 100) == 255
    assert (rm.perspective(((255 << 20) * 100 + (1 << 27)) >> 28, 0, 100)[0] + 128) >> 8 == 256
    for below in (0xFFFFF000, 0xFFFF0000, 0xFF000000, 0xFE800000):             # below 0, by a little and by a lot
        assert rm.perspective_colour(below, 1 << 28) == 0
    rng = random.Random(77)
    for _ in range(60):
        mem, model, link, r = alpha_setup("indexed")
        r.perspective_color()
        r.near_plane(1.0)
        r.load_vertices(0, [(rng.uniform(-40, 88), rng.uniform(-40, 80), 0) for _ in range(3)], colors=[(255, 255, 255)] * 3,
                        ws=[1, 10 ** rng.uniform(3, 6), 10 ** rng.uniform(0, 6)])
        r.draw_indexed([0, 1, 2])
        assert set(mem.values()) <= {0xFFFF}


@once
def test_one_colour_is_the_same_in_perspective():
    """Three vertices of one colour and alpha: the picture is that of linear colour, to the bit, in random states with one
    texture, two, or none; and so are the depth buffer and the counters. A triangle without colours or distances has no other either."""
    rng = random.Random(78)
    drawn = 0
    for n in range(120):
        seed, ways = rng.getrandbits(32), []
        for on in (True, False):
            again = random.Random(seed)
            mem, model, link, r = alpha_setup("indexed", 40, 30)
            for at in (0x4000, 0x8000):
                link.mem_write(at, [again.getrandbits(16) for _ in range(1024)])
            link.mem_write(0, [again.getrandbits(16) for _ in range(40 * 30)])
            r.clear_depth(0x8000)
            r.texture(0x4000, (32, 16), filter=again.random() < 0.6, levels=again.random() < 0.7, format="argb4444")
            r.texture2(0x8000, 8, combine=again.choice(raster.TEXTURE_COMBINES))
            r.trilinear(again.random() < 0.5)
            put_random_state(r, again)
            r.perspective_color(on)
            for _ in range(3):
                points = [(again.uniform(-10, 50), again.uniform(-10, 40), again.randrange(65536)) for _ in range(3)]
                colour, more = [again.randrange(256) for _ in range(4)], {}
                kind = again.randrange(4)
                if kind != 1:
                    more["ws"] = [again.uniform(1, 50) for _ in range(3)]
                if kind == 1:
                    more["colors"] = [[again.randrange(256) for _ in range(4)] for _ in range(3)]        # no distances: linear
                elif kind == 2:
                    more["color"] = again.getrandbits(16)
                else:
                    more["colors"] = [colour] * 3
                if again.random() < 0.7:
                    more["uvs"] = [(again.uniform(-60, 60), again.uniform(-60, 60)) for _ in range(3)]
                    if again.random() < 0.5:
                        more["uvs2"] = [(again.uniform(-60, 60), again.uniform(-60, 60)) for _ in range(3)]
                r.triangle(*points, **more)
            ways.append(({at: word for at, word in mem.items() if at < 0x4000}, model.depth, model.counters))
            drawn += model.counters[rm.WRITTEN]
        assert ways[0] == ways[1], n
    assert drawn > 10000


@once
def test_colour_in_perspective_is_for_indexed_triangles():
    """A triangle sent on RAST_PARAM is drawn as if mode bit 14 were 0, whatever its words are (colours outside 0 to 255
    too, whose highest bits are left out), also right after an indexed one that had it."""
    rng = random.Random(79)
    drawn = 0
    for n in range(60):
        seed, ways = rng.getrandbits(32), []
        for bit in (0, rm.MODE_PERSP_COLOR):
            again = random.Random(seed)
            mem, model, link, r = alpha_setup("indexed", 40, 30)
            r.perspective_color()
            r.triangle((0, 0, 0), (30, 3, 0), (4, 25, 0), colors=[(255, 0, 9), (0, 255, 9), (3, 0, 255)], ws=[1, 2, 5])
            assert model.persp_color
            r.send_as(FORMATS[n % 2])
            points = [(again.uniform(-10, 50), again.uniform(-10, 40), 9) for _ in range(3)]
            uvs = [(again.uniform(-60, 60), again.uniform(-60, 60)) for _ in range(3)]
            words = raster.triangle_words(*(sub(point) for point in points), colors=[(9, 99, 200)] * 3, uvs=uvs, ws=[1, 3, 9], height=30,
                                          fpga_setup=bool(n % 2))
            if words is None:
                break
            for at in range(9, 15) if n % 2 else range(25, 43):
                words[at] = again.getrandbits(16)
            link.write(raster.RAST_MODE, rm.MODE_SHADE | rm.MODE_PERSP | (rm.MODE_TEXTURE if n % 3 else 0) | (rm.MODE_SETUP if n % 2 else 0)
                       | (rm.MODE_VERTEX_ALPHA if n % 5 else 0) | bit)
            mode = model.mode
            for word in words[:rm.list_length(mode)]:
                link.write(raster.RAST_PARAM, word)
            assert model.count == 0 and not model.persp_color
            ways.append((dict(mem), model.counters))
            drawn += model.counters[rm.WRITTEN]
        assert len(ways) < 2 or ways[0] == ways[1], n
    assert drawn > 10000


@once
def test_the_words_of_a_vertex_with_colour_in_perspective():
    """1/w after the colour where there is no texture, and nothing else changed; also when the mode changes within a vertex."""
    shade, texture, persp, in_persp = rm.MODE_SHADE, rm.MODE_TEXTURE, rm.MODE_PERSP, rm.MODE_PERSP_COLOR
    model = rm.RasterModel({})
    for mode, places in ((shade | persp | in_persp, [0, 1, 2, 3, 4, 9, 10]), (persp | in_persp, [0, 1, 2]), (shade | in_persp, [0, 1, 2, 3, 4]),
                         (shade | persp, [0, 1, 2, 3, 4]), (shade | texture | persp | in_persp, list(range(11))),
                         (shade | texture | in_persp, list(range(9))), (texture | persp | in_persp, [0, 1, 2, 5, 6, 7, 8, 9, 10]),
                         (shade | persp | in_persp | rm.MODE_TWO_TEXTURES, [0, 1, 2, 3, 4, 9, 10]),
                         (shade | texture | persp | in_persp | rm.MODE_TWO_TEXTURES, list(range(15)))):
        model.write(rm.MODE, mode)
        model.write(rm.VTX_ADDR, 7)
        for place in places:
            assert model.read(rm.VTX_ADDR) == place << 8 | 7
            model.write(rm.VTX_DATA, 100 + place)
            assert model.vertices[7][place] == 100 + place
        assert model.read(rm.VTX_ADDR) == 8
    model.write(rm.MODE, shade | persp | in_persp)
    model.write(rm.VTX_ADDR, 7)
    for word in range(5):
        model.write(rm.VTX_DATA, word)
    assert model.read(rm.VTX_ADDR) == 9 << 8 | 7
    model.write(rm.MODE, shade | persp)                      # the word that comes is past the last: it ends the vertex
    model.write(rm.VTX_DATA, 0x1234)
    assert model.vertices[7][9] == 0x1234 and model.read(rm.VTX_ADDR) == 8


@once
def test_what_the_library_does_about_colour_in_perspective():
    """Off at first: nothing that is written changes, and distances without texture are dropped as ever. A design without it
    is sent what it takes. Vertices loaded while it was off, or without distances, are drawn linear."""
    points, colours, ws = [(0, 0, 0), (40, 3, 0), (4, 35, 0)], [(255, 0, 9), (0, 255, 9), (3, 0, 255)], [1, 2, 9]

    def draw(before, *more, on=None, has=True, uvs=None, ws=ws):
        mem, model, link, r = alpha_setup("indexed", perspective_color=has)
        if on is not None:
            assert r.perspective_color(on) == (on and has)
        link.sent.clear()
        r.triangle(*points, colors=colours, ws=ws, uvs=uvs)
        r.load_vertices(60, points, colors=colours, ws=ws, uvs=uvs)
        r.draw_indexed([60, 61, 62])
        return list(link.sent), dict(mem), model

    plain = draw(0, ws=None)
    for on, has in ((None, True), (False, True), (True, False)):
        sent, mem, model = draw(0, on=on, has=has)
        assert (sent, mem) == plain[:2] and not model.mode & rm.MODE_PERSP_COLOR
    sent, mem, model = draw(0, on=True)
    assert model.mode & rm.MODE_PERSP_COLOR and len(sent) == len(plain[0]) + 12 and mem != plain[1]      # 1/w at 6 vertices
    uvs = [(0, 0), (9, 0), (0, 9)]
    assert len(draw(0, on=True, uvs=uvs)[0]) == len(draw(0, uvs=uvs)[0])                   # with texture a vertex has it already

    # In the other formats a triangle's distances without texture coordinates are dropped, on or off.
    for fmt in FORMATS[:2]:
        ways = []
        for on in (True, False):
            mem, model, link, r = alpha_setup(fmt)
            assert r.perspective_color(on) == on
            r.triangle(*points, colors=colours, ws=ws)
            ways.append((list(link.sent), dict(mem)))
        assert ways[0] == ways[1] and ways[0][1]

    model = rm.CachedRasterModel({}, perspective_color=False)
    model.write(rm.MODE, 0xFFFFFFFF)
    assert model.read(rm.MODE) == 0x3FFF and model.read(rm.CAPS) == 0x02003FFF and not raster.has_perspective_color(ModelLink(model))
    assert raster.MODE_PERSP_COLOR == rm.MODE_PERSP_COLOR and raster.has_perspective_color(ModelLink(rm.RasterModel({})))

    pictures = []
    for first, then in ((False, True), (True, False), (False, False)):
        mem, model, link, r = alpha_setup("indexed")
        r.perspective_color(first)
        r.load_vertices(0, points, colors=colours, ws=ws)
        r.perspective_color(then)
        r.draw_indexed([0, 1, 2])
        pictures.append(dict(mem))
        assert not model.persp_color
    assert pictures[0] == pictures[1] == pictures[2]
    with pytest.raises(ValueError, match="above 0"):
        r.perspective_color()
        r.triangle(*points, colors=colours, ws=[1, 0, 2])
