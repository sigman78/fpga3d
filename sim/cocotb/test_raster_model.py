"""Tests of the rasteriser's reference model and of the PC-side triangle
setup, without any simulator.

The model (sim/models/raster_model.py) steps along edges with whole numbers
and remainders, and steps depth and colour by constants; the setup
(sw/host/raster.py) works those numbers out. Here the two together are
compared with the plainest statement of what a triangle is: for every pixel,
is its centre inside, by the three edge equations, and what is the value of
the plane through the corners there, in exact arithmetic.
"""

import math
import random
import sys
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "sim" / "models"))
sys.path.insert(0, str(ROOT / "sw" / "host"))

import raster  # noqa: E402
import raster_model as rm  # noqa: E402

SUB, HALF = raster.SUB, raster.HALF


class CountingMemory(dict):
    """Word-addressed memory that keeps count of the writes to each word."""

    def __init__(self):
        super().__init__()
        self.count = {}
        self.log = []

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


def setup(width=64, height=48, base=0, depth_words=rm.DEPTH_WORDS):
    mem = CountingMemory()
    model = rm.RasterModel(mem, depth_words)
    link = ModelLink(model)
    r = raster.Raster(link, base, width, height)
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
    the three corners."""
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
        snap = rng.choice([1, 2, 16])   # some sheets with corners on pixel centres
        grid = [[((i - 1) * step + round(rng.uniform(-0.45, 0.45) * step * snap) / snap + 0.5 * (snap == 1),
                  (j - 1) * step + round(rng.uniform(-0.45, 0.45) * step * snap) / snap + 0.5 * (snap == 1), 0)
                 for i in range(cols)] for j in range(rows)]
        triangles = []
        for j in range(rows - 1):
            for i in range(cols - 1):
                p, q, s, t = grid[j][i], grid[j][i + 1], grid[j + 1][i], grid[j + 1][i + 1]
                # Cut the four-cornered cell along either diagonal; if moving
                # the corners about has dented it, only one of them is inside.
                cuts = [[(p, q, s), (q, t, s)], [(p, q, t), (p, t, s)]]
                rng.shuffle(cuts)
                triangles += next(cut for cut in cuts if all(area2(*tri) > 0 for tri in cut))
        rng.shuffle(triangles)
        for tri in triangles:
            tri = list(tri)
            rng.shuffle(tri)             # the order of the corners must not matter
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
                # steps' rounding; the memory gets its upper bits.
                low, high = math.floor(exact + Fraction(1, 4)), math.floor(exact + Fraction(3, 4))
                assert low >> shift <= got[part] <= high >> shift, \
                    f"triangle {n} {tri} {colours}: part {part} is {got[part]} at {addr}, exactly {float(exact)}"
            seen.add(value)
    assert len(seen) > 3000   # the test did see many colours


def test_dither():
    """An area of one 8-bit colour: without dithering every pixel gets the
    16-bit colour below it; with dithering a mix of that and the next one up,
    in every 4x4 pixels, whose average is the 8-bit colour exactly."""
    width = height = 16
    square = [((0, 0, 0), (16, 0, 0), (0, 16, 0)), ((16, 0, 0), (16, 16, 0), (0, 16, 0))]
    for level in (0, 1, 7, 100, 137, 201, 248):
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
                        assert sum(reds) * 8 == 16 * level and sum(greens) * 4 == 16 * level
                        assert set(reds) <= {level >> 3, (level >> 3) + 1}
                    else:
                        assert set(reds) == {level >> 3} and set(greens) == {level >> 2}
    # The brightest colours cannot go up a step: they stay as they are.
    mem, model, link, r = setup(width, height)
    r.depth(test=False, write=False)
    r.dither(True)
    r.triangle(*square[0], colors=[(255, 253, 250)] * 3)
    assert set(mem.values()) == {0xFFFF}


def test_dither_pattern():
    """Which pixels go up a step. The pattern is the 4x4 "ordered dither"
    matrix, made here the usual way from the 2x2 one: every number 0..15
    once, and neighbours far apart. Red and blue lose 3 bits and go up where
    their lost bits plus half the pattern's number reach 8; green loses 2 and
    goes up where its lost bits plus a quarter of the number reach 4."""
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
        for at, value in mem.items():
            t = pattern[at // width % 4][at % width % 4]
            want_red = min(31, (level >> 3) + ((level & 7) + (t >> 1) >= 8))
            want_green = min(63, (level >> 2) + ((level & 3) + (t >> 2) >= 4))
            assert value == want_red << 11 | want_green << 5 | want_red, f"level {level} at {at % width}, {at // width}"


def test_dither_of_one_colour():
    """A triangle of one colour is dithered too, if dithering is on: from the
    8 bits a part that its 5 or 6 bits stand for (the upper bits repeated
    below, so that 0 stays 0 and the largest value becomes 255)."""
    width = height = 8
    for color in (0x8410, 0x1234, 0xF81F, 0x0000, 0xFFFF, 0x7BEF):
        mem, model, link, r = setup(width, height)
        r.depth(test=False, write=False)
        r.dither()
        r.triangle((0, 0, 0), (16, 0, 0), (0, 16, 0), color=color)
        red8 = (color >> 11) << 3 | (color >> 11) >> 2
        green8 = ((color >> 5) & 0x3F) << 2 | ((color >> 5) & 0x3F) >> 4
        for ty in range(0, height, 4):
            for tx in range(0, width, 4):
                tile = [mem[(ty + y) * width + tx + x] for y in range(4) for x in range(4)]
                assert sum(v >> 11 for v in tile) * 8 == 16 * red8 - (16 * 7 if red8 == 255 else 0)
                assert sum((v >> 5) & 0x3F for v in tile) * 4 == 16 * green8 - (16 * 3 if green8 == 255 else 0)


def test_flat_colour():
    """One colour for the whole triangle comes out as it was given."""
    mem, model, link, r = setup(16, 12)
    r.depth(test=False, write=False)
    for color in (0x0000, 0xFFFF, 0x1234, 0xF81F, 0x07E0, 0x8410):
        r.triangle((0, 0, 0), (8, 0, 0), (0, 8, 0), color=color)
        assert set(mem.values()) == {color}
    # Also after a triangle with a colour per corner.
    r.triangle((0, 0, 0), (8, 0, 0), (0, 8, 0), colors=[(255, 0, 0), (0, 255, 0), (0, 0, 255)])
    assert len(set(mem.values())) > 10
    r.triangle((0, 0, 0), (8, 0, 0), (0, 8, 0), color=0x4321)
    assert set(mem.values()) == {0x4321} and len(mem) == 28


def test_parameter_list():
    mem, model, link, r = setup(16, 12)
    r.depth(test=False, write=False)
    words = raster.triangle_words((0, 0, 0), (16 * 8, 0, 0), (0, 16 * 8, 0))
    assert len(words) == rm.PARAMS_FLAT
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

    # With shading on the list is longer: three more values of six words each.
    shaded = raster.triangle_words((0, 0, 0), (16 * 8, 0, 0), (0, 16 * 8, 0), colors=[(255, 255, 255)] * 3)
    assert len(shaded) == rm.PARAMS_SHADE and shaded[:rm.PARAMS_FLAT] == words
    mem.clear()
    link.write(raster.RAST_MODE, rm.MODE_SHADE)
    for word in shaded[:rm.PARAMS_FLAT]:
        link.write(raster.RAST_PARAM, word)
    assert link.read(raster.RAST_PARAM) == rm.PARAMS_FLAT and not mem
    for word in shaded[rm.PARAMS_FLAT:]:
        link.write(raster.RAST_PARAM, word)
    assert link.read(raster.RAST_PARAM) == 0 and set(mem.values()) == {0xFFFF} and len(mem) == 28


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
