"""Tests of the rasteriser's reference model and of the PC-side triangle
setup, without any simulator.

The model (sim/models/raster_model.py) steps along edges with whole numbers
and remainders; the setup (sw/host/raster.py) works those numbers out. Here
the two together are compared with the plainest statement of what a triangle
is: for every pixel, is its centre inside, by the three edge equations, in
exact arithmetic.
"""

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


def depth_at(a, b, c, px, py):
    """The exact depth of the triangle's plane at a pixel's centre."""
    area2 = (b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1])
    zx = Fraction((b[2] - a[2]) * (c[1] - a[1]) - (c[2] - a[2]) * (b[1] - a[1]), area2)
    zy = Fraction((c[2] - a[2]) * (b[0] - a[0]) - (b[2] - a[2]) * (c[0] - a[0]), area2)
    return a[2] + zx * (SUB * px + HALF - a[0]) + zy * (SUB * py + HALF - a[1])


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
            r.triangle(*tri, color=rng.randrange(65536))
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


def test_parameter_list():
    mem, model, link, r = setup(16, 12)
    r.depth(test=False, write=False)
    words = raster.trapezoids((0, 0, 0), (16 * 8, 0, 0), (0, 16 * 8, 0), 9)[0]
    for word in words[:7]:
        link.write(raster.RAST_PARAM, word)
    assert link.read(raster.RAST_PARAM) == 7
    link.write(raster.RAST_CTRL, 0)               # starts the list afresh
    assert link.read(raster.RAST_PARAM) == 0
    r.trapezoid(words)
    assert link.read(raster.RAST_PARAM) == 0 and len(mem) == 28    # rows of 7, 6, ... 1 pixels
    assert link.read(raster.RAST_DST_SIZE) == 12 << 16 | 16 and link.read(raster.RAST_MODE) == 0


def test_words_fit_for_the_largest_triangles():
    rng = random.Random(5)
    limit = raster.MAX_COORD
    for n in range(2000):
        tri = [(rng.choice([-limit, limit, rng.randint(-limit, limit)]),
                rng.choice([-limit, limit, rng.randint(-limit, limit)]), rng.randrange(65536)) for _ in range(3)]
        for words in raster.trapezoids(*tri, 0, height=1024):
            assert all(0 <= word <= 0xFFFF for word in words)
            for edge in (rm.P_LX, rm.P_RX):
                _x, _step, e, num, d = words[edge:edge + 5]
                assert e < d and num < d, f"triangle {tri}: remainder {e}, fraction {num}/{d}"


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
