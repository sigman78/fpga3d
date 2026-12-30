"""sw/host/gpu.py on the reference model. What the PC does in the FPGA's place is held against something that
gets there by another way: the library's slower ways to the same words, the formula, or the same picture drawn from single triangles."""

import dataclasses
import itertools
import random
import re
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "sw" / "host"), str(ROOT / "sim" / "models")]

import gpu  # noqa: E402
import gpu_pass  # noqa: E402
import raster  # noqa: E402
from corridor import ModelLink, clipped  # noqa: E402
from gpu import Blend, Device, Sampler, Stencil, perspective  # noqa: E402
from mesh import polygons  # noqa: E402
from vertex_buffer import around_zero  # noqa: E402
from walk import view_matrix  # noqa: E402

W, H = 64, 48
VIEW = perspective(90, W / H, 4)
RED, GREEN, BLUE = (1, 0, 0), (0, 1, 0), (0, 0, 1)


def new_device(**more):
    link = ModelLink()
    return link, Device(link, W, H, **more)


def picture(link):
    return np.array(link.mem_read(0, W * H)).reshape(H, W)


def colours(link):
    """The picture as fractions."""
    words = picture(link)
    return np.stack([(words >> 11) / 31, (words >> 5 & 63) / 63, (words & 31) / 31], axis=2)


def draw_quads(device, frame, firsts=(0,), counts=(4,), groups=None):
    """Quads of the vertex buffer that is set, four vertices in a row each, as triangles by index: a draw for each of `firsts`."""
    frame.set_index_buffer(device.create_buffer(*polygons(np.full(frame.state.vertices.count // 4, 4))))
    frame.multi_draw_indexed([first // 4 * 6 for first in firsts], [count // 4 * 6 for count in counts], groups=groups)


def draw(device, frame, vertices, first=0, count=None, uniforms=None, textures=(), indices=None, quads=False, **desc):
    """One draw call with a pipeline of its own; with lists for `first` and `count` one for each. `quads`: see draw_quads."""
    frame.set_pipeline(device.create_pipeline(**{"dither": False, **desc}))
    vertices = device.create_buffer(vertices)
    frame.set_vertex_buffer(vertices)
    if uniforms:
        frame.set_uniforms(**uniforms)
    for unit in (0, 1):
        texture = textures[unit] if unit < len(textures) else None
        frame.set_texture(unit, *(texture if isinstance(texture, tuple) else (texture,)))
    if quads:
        many = isinstance(first, list)
        draw_quads(device, frame, first if many else [first], count if many else [vertices.count if count is None else count])
    elif indices is None:
        frame.draw(first, vertices.count if count is None else count)
    else:
        frame.set_index_buffer(device.create_buffer(indices))
        frame.draw_indexed(first, len(indices) if count is None else count)


def rectangle(left=-1.0, bottom=-1.0, right=1.0, top=1.0, z=0.0, **more):
    """In clip space, all of the picture unless said otherwise; counter-clockwise; with texture coordinates 0 to 1, v downwards."""
    return {"position": np.array([(left, bottom, z), (right, bottom, z), (right, top, z), (left, top, z)], float),
            "uv0": np.array([(0, 1), (1, 1), (1, 0), (0, 0)], float), "uv1": np.array([(0, 1), (1, 1), (1, 0), (0, 0)], float), **more}


QUAD = {"quads": True}


# ---- words and polygons --------------------------------------------------------------
@pytest.mark.parametrize("size", [(8, 8), (16, 4), (2, 32), (1, 1), (64, 64)])
def test_texture_words_are_the_librarys(size):
    rnd = np.random.default_rng(1)
    parts = rnd.integers(0, (32, 64, 32), (size[1], size[0], 3))
    rows = (parts[..., 0] << 11 | parts[..., 1] << 5 | parts[..., 2]).tolist()
    ours, theirs = gpu.image_words(gpu.with_alpha(parts / (31, 63, 31))).tolist(), raster.texture_words(rows)
    assert ours[:size[0] * size[1]] == theirs[:size[0] * size[1]]
    # (A mean just between two colours may be rounded to either: of two texels every second mean is.)
    apart = [max(abs((a >> at & most) - (b >> at & most)) for at, most in ((11, 31), (5, 63), (0, 31))) for a, b in zip(ours, theirs)]
    assert len(ours) == len(theirs) and max(apart) <= 1 and (size[0] != size[1] or sum(apart) <= len(ours) / 50)


def test_clipping_is_that_of_one_polygon_at_a_time():
    rnd = np.random.default_rng(3)
    counts, corners = [], []
    for _ in range(60):
        n = int(rnd.integers(3, 9))                                  # a convex polygon, somewhere, in some plane
        turn = np.sort(rnd.uniform(0, 2 * np.pi, n))
        a, b, middle = rnd.normal(size=(3, 6))
        corners += [middle + 2 * np.cos(t) * a + 2 * np.sin(t) * b for t in turn]
        counts.append(n)
    corners, counts = np.array(corners), np.array(counts)
    planes = rnd.normal(size=(4, 4))
    got, got_counts, which = gpu_pass.clip(corners, counts, planes)
    want, start = [], 0
    for number, n in enumerate(counts):
        rest = [tuple(row) for row in corners[start:start + n]]
        for plane in planes:
            rest = clipped(rest, lambda p, plane=plane: float(np.dot(p[:4], plane))) if rest else rest
        start += n
        if len(rest) >= 3:
            want.append((number, rest))
    assert 10 < len(want) < 60 and which.tolist() == [number for number, _rest in want]
    assert got_counts.tolist() == [len(rest) for _number, rest in want]
    assert np.allclose(got, np.concatenate([rest for _number, rest in want]))


@pytest.mark.parametrize("format", ["argb1555", "argb4444"])
def test_texture_words_with_alpha_are_the_librarys(format):
    rnd = np.random.default_rng(5)
    bits = raster.TEXEL_BITS[format]
    parts = np.stack([rnd.integers(0, 1 << n, (8, 16)) for n in bits], axis=2)                    # alpha first, as in the word
    words = np.zeros((8, 16), int)
    for part, n in enumerate(bits):
        words = words << n | parts[..., part]
    ours = gpu.image_words((parts / [(1 << n) - 1 for n in bits])[..., [1, 2, 3, 0]], format=format)
    theirs = raster.texture_words(words.tolist(), format=format)
    assert ours[:128].tolist() == theirs[:128] and len(ours) == len(theirs)
    shifts = [sum(bits[part + 1:]) for part in range(4)]
    apart = [max(abs((a >> at & (1 << n) - 1) - (b >> at & (1 << n) - 1)) for at, n in zip(shifts, bits)) for a, b in zip(ours.tolist(), theirs)]
    assert max(apart) <= 1 and sum(map(bool, apart)) <= len(apart) / 10


def one_by_one(topology, first, count):
    """The primitives of a run of vertices, as the textbook has them."""
    v = list(range(first, first + count))
    return {"triangle_list": [v[n:n + 3] for n in range(0, count - 2, 3)],
            "line_list": [v[n:n + 2] for n in range(0, count - 1, 2)], "point_list": [[n] for n in v],
            "line_strip": [v[n:n + 2] for n in range(count - 1)],
            "triangle_strip": [[v[n], v[n + 1 + n % 2], v[n + 2 - n % 2]] for n in range(count - 2)]}[topology]


@pytest.mark.parametrize("topology", gpu.TOPOLOGIES)
def test_primitives(topology):
    runs = [(0, 7), (20, 0), (9, 3), (4, 1), (30, 12), (50, 2)]
    at, counts, run = gpu_pass.assemble(topology, *np.array(runs).T)
    want = [(n, primitive) for n, (first, count) in enumerate(runs) for primitive in one_by_one(topology, first, count)]
    assert [part.tolist() for part in np.split(at, np.cumsum(counts)[:-1])] == [primitive for _n, primitive in want]
    assert run.tolist() == [n for n, _primitive in want]


# ---- drawing -------------------------------------------------------------------------
def test_triangles_are_drawn_as_the_library_draws_them():
    """100 triangles in view, more vertices than the FPGA's buffer has, with two textures: the same picture as from
    a batch for each, given places worked out here."""
    rnd = np.random.default_rng(4)
    places = rnd.uniform((-0.9, -0.65, 0), (0.9, 0.65, 0), (300, 3))
    away = rnd.uniform(5, 90, 300)
    places = places * away[:, None] - np.outer(away, (0, 0, 1))
    at, at2 = rnd.uniform(-3, 3, (300, 2)), rnd.uniform(0, 1, (300, 2))
    images = rnd.uniform(0, 1, (2, 16, 16, 3))
    pictures = []
    for ours in (True, False):
        link, device = new_device()
        first, second = device.create_texture(images[0]), device.create_texture(images[1], mipmaps=False, unit=1)
        frame = device.begin_pass(clear_color=(0, 0, 0), clear_depth=1.0)
        if ours:
            frame.set_pipeline(device.create_pipeline(depth_compare="less"))
            frame.set_uniforms(transform=VIEW)
            frame.set_vertex_buffer(device.create_buffer({"position": places, "uv0": at, "uv1": at2}))
            frame.set_texture(0, first)
            frame.set_texture(1, second)
            frame.draw(0, 15)
            frame.draw(15, 285)
            stats = frame.end()
            assert (stats.calls, stats.polygons, stats.drawn, stats.clipped, stats.triangles) == (2, 100, 100, 0, 100)
        else:
            r = device.raster
            r.filter(True)
            r.dither(True)
            r.trilinear(True)
            r.texture(first.native)
            r.texture2(second.native)
            for n in range(0, 300, 3):
                points = np.array([(W / 2 + W / 2 * x / -z, H / 2 - W / 2 * y / -z, 65535 * (1 - 4 / -z)) for x, y, z in places[n:n + 3]])
                near_0 = [np.array(around_zero((part[n:n + 3] * 16).tolist(), (16, 16))) for part in (at, at2)]
                r.send_batch(raster.vertex_table(points, -places[n:n + 3, 2], *near_0, np.ones((3, 4))), [0, 1, 2], texture=True, two=True)
        pictures.append(picture(link))
    assert len(np.unique(pictures[0])) > 100
    assert (pictures[0] == pictures[1]).all()


def ball(rings=9, sides=40):
    """Vertices on a ball in view, more than 256, with colours; and the indices of its triangles, counter-clockwise from outside."""
    up, round_ = np.meshgrid(np.linspace(0.1, np.pi - 0.1, rings), np.arange(sides) * 2 * np.pi / sides, indexing="ij")
    places = np.stack([np.sin(up) * np.sin(round_), np.cos(up), np.sin(up) * np.cos(round_)], axis=2).reshape(-1, 3)
    n, side = np.meshgrid(np.arange(rings - 1), np.arange(sides), indexing="ij")
    a, b = (n * sides + side).ravel(), (n * sides + (side + 1) % sides).ravel()
    return {"position": places * 6 - (0, 0, 14), "color": (places + 1) / 2}, np.stack([a, a + sides, b, b, a + sides, b + sides], axis=1).ravel().astype(np.uint16), (rings, sides)


def test_indices_of_any_size_strips_and_restart():
    """A mesh of 360 vertices as a list without indices, a list with them, strips with restart, and with a base vertex: one picture."""
    mesh, indices, (rings, sides) = ball()
    strips = []
    for ring in range(rings - 1):
        for side in range(sides + 1):
            strips += [ring * sides + side % sides, (ring + 1) * sides + side % sides]
        strips.append(65535)
    moved = {name: np.concatenate([np.full((7, 3), 0.5), column]) for name, column in mesh.items()}
    pictures = []
    for how in ("plain", "list", "strips", "base"):
        link, device = new_device()
        frame = device.begin_pass(clear_color=(0, 0, 0), clear_depth=1.0)
        state = {"uniforms": {"transform": VIEW}, "depth_compare": "less", "cull": "back"}
        if how == "plain":
            draw(device, frame, {name: column[indices] for name, column in mesh.items()}, **state)
        elif how == "base":
            draw(device, frame, moved, count=0, indices=indices.astype(np.uint32), **state)
            frame.draw_indexed(0, len(indices), base_vertex=7)
        else:
            draw(device, frame, mesh, indices=indices if how == "list" else np.array(strips, np.uint16), **state,
                 topology="triangle_list" if how == "list" else "triangle_strip")
        stats = frame.end()
        assert stats.polygons == (rings - 1) * sides * 2 and 0 < stats.culled < stats.polygons
        pictures.append(picture(link))
    assert len(np.unique(pictures[0])) > 50
    # (Strips cut the squares along the other diagonal, so the ball is a slightly other one: its outline is the same.)
    assert (pictures[0] == pictures[1]).all() and (pictures[0] == pictures[3]).all()
    assert ((pictures[0] == 0) == (pictures[2] == 0)).mean() > 0.995 and np.abs(pictures[0] - pictures[2]).astype(bool).mean() < 0.5


@pytest.mark.parametrize("cull, front, seen", [("none", "ccw", True), ("back", "ccw", True), ("front", "ccw", False), ("back", "cw", False), ("front", "cw", True)])
def test_culling(cull, front, seen):
    for turned in (False, True):
        link, device = new_device()
        frame = device.begin_pass(clear_color=(0, 0, 0))
        corners = rectangle()
        if turned:
            corners = {name: column[::-1] for name, column in corners.items()}
        draw(device, frame, corners, **QUAD, cull=cull, front_face=front)
        stats = frame.end()
        there = seen if not turned or cull == "none" else not seen
        assert picture(link).any() == there and stats.culled == (not there)


def noise(device):
    """A texture whose mip levels all look different."""
    return device.create_texture(np.random.default_rng(3).uniform(0, 1, (64, 64, 3)))


def floor(near, far, y=-5.0):
    return np.array([(-9 * near, y, -near), (9 * near, y, -near), (9 * far, y, -far), (-9 * far, y, -far)])


FLOOR_AT = np.array([(0, 0), (4, 0), (4, 30), (0, 30)], float)


def test_trilinear_only_where_the_level_changes():
    """A wall seen straight on, all of it from one level, is drawn as with bilinear filtering, and a floor that goes far away as with trilinear;
    "auto" gives the wall and the floor each its own filter, as two draws of one multi_draw."""
    wall = np.array([(-3, 0, -10), (3, 0, -10), (3, 3, -10), (-3, 3, -10)], float)
    at_wall = np.array([(0, 0), (.2, 0), (.2, .1), (0, .1)])
    pictures = {}
    for mip in ("auto", "linear", "nearest", "none"):
        link, device = new_device()
        frame = device.begin_pass(clear_color=(0, 0, 0), clear_depth=1.0)
        draw(device, frame, {"position": np.concatenate([floor(5, 200), wall]), "uv0": np.concatenate([FLOOR_AT, at_wall])}, [0, 4], [4, 4], {"transform": VIEW},
             [(noise(device), Sampler(mip=mip))], quads=True, depth_compare="less")
        frame.end()
        pictures[mip] = picture(link)
    upper, lower = slice(0, H // 2), slice(H // 2 + 2, H)
    assert (pictures["auto"][upper] == pictures["nearest"][upper]).all()
    assert (pictures["auto"][lower] == pictures["linear"][lower]).all()
    for one, other in (("linear", "nearest"), ("nearest", "none")):
        assert (pictures[one][lower] != pictures[other][lower]).any()


def test_parts_of_one_surface_get_one_filter(monkeypatch):
    """The near half of a floor alone would not need trilinear filtering; as part of a surface whose far half does, it gets it."""
    at = np.array([(0, 0), (.1, 0), (.1, .01), (0, .01), (0, .01), (4, .01), (4, 30), (0, 30)], float)
    smooth, was = [], gpu.Pass._filters

    def filters(*what):
        out = was(*what)
        smooth.append(out[0].tolist())
        return out

    monkeypatch.setattr(gpu.Pass, "_filters", staticmethod(filters))
    for groups in ([7, 7], [7, 8], None):
        _link, device = new_device()
        frame = device.begin_pass()
        frame.set_pipeline(device.create_pipeline())
        frame.set_uniforms(transform=VIEW)
        frame.set_vertex_buffer(device.create_buffer({"position": np.concatenate([floor(5, 6), floor(6, 200)]), "uv0": at}))
        frame.set_texture(0, noise(device), Sampler(mip="auto"))
        draw_quads(device, frame, [0, 4], [4, 4], groups)
        frame.end()
    assert smooth == [[True, True], [False, True], [False, True]]


def turned_wall(degrees, tall=3.0, width=2.0, away=12.0):
    """A wall that is turned away by so much, and texture coordinates with as many texels to a unit both ways."""
    a = np.radians(degrees)
    along = np.array([np.cos(a), 0, -np.sin(a)]) * width
    middle = np.array([0, 0, -away])
    places = np.array([middle - along + (0, -tall, 0), middle + along + (0, -tall, 0), middle + along + (0, tall, 0), middle - along + (0, tall, 0)])
    return places, np.array([(-width, tall), (width, tall), (width, -tall), (-width, -tall)]) / 2


def test_how_obliquely_a_surface_is_seen():
    """Far away, where the view changes little across it, a wall turned by an angle is squeezed by its cosine; however the texture lies on it."""
    for degrees in (0, 45, 60, 75, 83):
        for turned in (0, 30, 45):
            places, at = turned_wall(degrees, 1, 1, 400)
            t = np.radians(turned)
            at = at @ np.array([[np.cos(t), np.sin(t)], [-np.sin(t), np.cos(t)]])
            w = -places[:, 2]
            points = np.stack([32 + 32 * places[:, 0] / w, 24 - 32 * places[:, 1] / w, 0 * w], axis=1)
            assert abs(gpu_pass.squeezes(points, w, at * 64, np.array([4]))[0] + np.log2(np.cos(np.radians(degrees)))) < 0.03


def lod_words(link, call):
    """What is written to the register of the LOD biases meanwhile, the first texture's in sixteenths of a level."""
    words, write = [], link.write
    link.write = lambda addr, value: (words.append((value & 0xFFF ^ 0x800) - 0x800) if addr == raster.RAST_TEX_LOD else None, write(addr, value))
    call()
    link.write = write
    return words


def test_oblique_surfaces_are_sharper():
    """A wall seen from the side comes from a sharper mip level, by 0.6 of how much it is squeezed, in half levels, and at most by log2 of `anisotropy`; one seen straight on does not."""
    for degrees, most, want in ((0, 4, 0), (60, 1, 0), (60, 4, -8), (75, 4, -16), (86, 4, -32), (86, 2, -16), (86, 16, -40)):
        link, device = new_device()
        texture = noise(device)
        places, at = turned_wall(degrees, 1, 1, 60)

        def one_pass():
            frame = device.begin_pass(clear_color=(0, 0, 0), clear_depth=1.0)
            draw(device, frame, {"position": places, "uv0": at * 8}, uniforms={"transform": VIEW}, textures=[(texture, Sampler(anisotropy=most))], **QUAD)
            frame.end()

        assert abs((lod_words(link, one_pass) or [0])[-1] - want) == 0, (degrees, most)


def test_a_surface_in_parts_has_one_sharpness():
    """A long floor in two parts: as one surface they are drawn with the same bias, the larger part's nearly; as two each with its own. And the other way round
    in one draw call: walls with different biases, that only the depth test decides about, are the same picture as in calls of their own."""
    at = np.array([(0, 0), (4, 0), (4, 1), (0, 1), (0, 1), (4, 1), (4, 30), (0, 30)], float)
    biases = {}
    for name, groups in (("one", [7, 7]), ("two", [7, 8])):
        link, device = new_device()
        texture = noise(device)

        def one_pass():
            frame = device.begin_pass()
            frame.set_pipeline(device.create_pipeline(depth_compare="less"))
            frame.set_uniforms(transform=VIEW)
            frame.set_vertex_buffer(device.create_buffer({"position": np.concatenate([floor(5, 8), floor(8, 200)]), "uv0": at}))
            frame.set_texture(0, texture, Sampler(anisotropy=1024))
            draw_quads(device, frame, [0, 4], [4, 4], groups)
            frame.end()

        biases[name] = lod_words(link, one_pass)
    assert len(biases["one"]) == 1 and len(biases["two"]) == 2 and min(biases["two"]) < biases["one"][0] < max(biases["two"])
    walls = [turned_wall(degrees, 2, 1.5) for degrees in (80, 0, 70, 80, 30)]
    pictures = []
    for together in (True, False):
        link, device = new_device()
        texture = noise(device)
        frame = device.begin_pass(clear_color=(0, 0, 0), clear_depth=1.0)
        all_of_them = {"position": np.concatenate([places + (n - 2, 0, n / 3) for n, (places, _at) in enumerate(walls)]), "uv0": np.concatenate([at / 4 for _places, at in walls])}
        for first, count in [([0, 4, 8, 12, 16], [4] * 5)] if together else [(4 * n, 4) for n in range(5)]:
            draw(device, frame, all_of_them, first, count, {"transform": VIEW}, [(texture, Sampler(mip="auto", anisotropy=8))], quads=True, depth_compare="less")
        frame.end()
        pictures.append(picture(link))
    assert (pictures[0] == pictures[1]).all() and len(np.unique(pictures[0])) > 50

    # Those with the same bias are drawn together: five walls and two biases, one change.
    link, device = new_device()
    texture = noise(device)
    walls = [turned_wall(degrees, 1, 1, 60) for degrees in (75, 0, 75, 0, 75)]

    def one_call():
        frame = device.begin_pass(clear_color=(0, 0, 0), clear_depth=1.0)
        draw(device, frame, {"position": np.concatenate([places for places, _at in walls]), "uv0": np.concatenate([at * 8 for _places, at in walls])}, [0, 4, 8, 12, 16], [4] * 5,
             {"transform": VIEW}, [(texture, Sampler(anisotropy=8))], quads=True, depth_compare="less")
        frame.end()

    assert len([word for word in lod_words(link, one_call) if word]) == 1 and len(lod_words(link, one_call)) <= 2


def test_auto_looks_at_the_level_that_is_drawn():
    """A bias moves the lines between the levels, and "auto" has to know: trilinear filtering where two levels are to be seen, and only there."""
    matters = {"given": 0, "oblique": 0}
    for given, squeezed, scale in itertools.product((-0.75, 0, 0.5), (1, 8), (0.5, 0.75, 1.1, 1.6)):
        places, at = turned_wall(55, 2, 1.5, 20)
        at = at * scale
        low, high, oblique = levels_drawn(places, at * 64, given, squeezed)
        two = lambda bias: int(max(low + bias, 0) + 0.5) != int(max(high + bias, 0) + 0.5)  # noqa: E731
        pictures = {}
        for mip in ("auto", "linear") if two(given + oblique) else ("auto", "nearest"):
            link, device = new_device()
            texture = noise(device)

            def one_pass():
                frame = device.begin_pass(clear_color=(0, 0, 0), clear_depth=1.0)
                draw(device, frame, {"position": places, "uv0": at}, uniforms={"transform": VIEW}, textures=[(texture, Sampler(mip=mip, lod_bias=given, anisotropy=squeezed))], **QUAD)
                frame.end()

            assert (lod_words(link, one_pass) or [0])[-1] == 16 * (given + oblique)
            pictures[mip] = picture(link)
        assert (pictures["auto"] == pictures["linear" if two(given + oblique) else "nearest"]).all(), (given, squeezed, scale)
        matters["given"] += two(given + oblique) != two(oblique)
        matters["oblique"] += two(given + oblique) != two(given)
    assert min(matters.values()) >= 2, matters


def levels_drawn(places, texels, given, squeezed):
    """A wall's least and most LOD, with the margin that "auto" keeps, and the bias it gets for being seen obliquely."""
    w = -places[:, 2]
    points = np.stack([W / 2 + W / 2 * places[:, 0] / w, H / 2 - W / 2 * places[:, 1] / w, 0 * w], axis=1)
    counts = np.array([4])
    low, high = (float(lod[0]) for lod in gpu_pass.lod_range(points, w, texels, counts))
    steps = np.rint(gpu_pass.BIAS_STEPS * min(gpu_pass.SHARPER * gpu_pass.squeezes(points, w, texels, counts)[0], np.log2(squeezed)))
    return low - gpu_pass.LOD_MARGIN, high + gpu_pass.LOD_MARGIN, -steps / gpu_pass.BIAS_STEPS if high + given > 0 else 0.0


@pytest.mark.parametrize("state", [{}, {"depth_compare": "less", "depth_write": False}, {"depth_compare": "lequal"}, {"depth_compare": "less", "blend": "alpha"}])
def test_the_filter_does_not_change_the_order(state):
    """Two polygons one over the other in one draw, the first with trilinear filtering: where the order decides, the second stays on top."""
    pictures = []
    for together in (True, False):
        link, device = new_device()
        frame = device.begin_pass(clear_color=BLUE, clear_depth=1.0)
        both = {"position": np.concatenate([floor(5, 200)] * 2), "uv0": np.concatenate([FLOOR_AT, np.full((4, 2), 0.01)])}
        for first, count in [(0, 8)] if together else [(0, 4), (4, 4)]:
            draw(device, frame, both, first, count, {"transform": VIEW, "color": (1, 1, 1, 0.5)}, [(noise(device), Sampler(mip="auto"))], quads=True, **state)
        frame.end()
        pictures.append(picture(link))
    assert (pictures[0] == pictures[1]).all()


def box(size):
    """A room around 0: its six sides, seen from inside."""
    out = []
    for axis in range(3):
        for side in (-1, 1):
            a, b = np.eye(3)[(axis + 1) % 3], np.eye(3)[(axis + 2) % 3]
            out += [(np.eye(3)[axis] * side + x * a + y * b) * size for x, y in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
    return np.array(out)


def test_a_room_around_the_eye_covers_every_pixel_once():
    """Whichever way the eye looks: the sides are cut at the picture's edges and behind the eye, without gaps or double pixels."""
    rnd = random.Random(5)
    for _ in range(12):
        link, device = new_device()
        frame = device.begin_pass(clear_color=BLUE, clear_depth=1.0)
        device.raster.clear_stats()
        view = view_matrix(np.array([rnd.uniform(-60, 60) for _ in range(3)]), rnd.uniform(0, 360), rnd.uniform(-90, 90))
        draw(device, frame, {"position": box(100)}, uniforms={"transform": VIEW @ view, "color": RED}, quads=True, depth_compare="less")
        frame.end()
        done = device.raster.stats()
        assert (picture(link) == 0xF800).all()
        assert done["written"] == W * H and done["pixels"] <= W * H * 1.3


def test_what_is_out_of_view_is_not_sent():
    _link, device = new_device()
    frame = device.begin_pass()
    for x, z in ((0, 9), (-50, -9), (50, -9)):                        # behind, left and right
        square = np.array([(-1, -1, 0), (1, -1, 0), (1, 1, 0), (-1, 1, 0)], float) + (x, 0, z)
        draw(device, frame, {"position": square}, uniforms={"transform": VIEW}, **QUAD)
    stats = frame.end()
    assert stats[:6] == (3, 3, 0, 0, 0, 0) and stats.words == 0
    assert device.begin_pass().end()[:2] == (0, 0)


def test_each_draw_has_its_own_state():
    """Three squares over each other: opaque, half transparent, and one that is behind them both; and one beside them, moved there by its matrix."""
    link, device = new_device()
    frame = device.begin_pass(clear_color=(0, 0, 0), clear_depth=1.0)
    draw(device, frame, rectangle(right=0, z=0.2), uniforms={"color": RED}, **QUAD, depth_compare="less")
    draw(device, frame, rectangle(right=0, z=0.1), uniforms={"color": (*BLUE, 0.5)}, **QUAD, depth_compare="less", blend="alpha")
    draw(device, frame, rectangle(right=0, z=0.3), uniforms={"color": GREEN}, **QUAD, depth_compare="less")
    move = np.eye(4)
    move[0, 3] = 1
    draw(device, frame, rectangle(right=0, z=0.3), uniforms={"transform": move}, **QUAD, depth_compare="less")
    frame.end()
    left, right = colours(link)[:, :W // 2], colours(link)[:, W // 2:]
    assert np.abs(left - (0.5, 0, 0.5)).max() < 0.03 and (right == GREEN).all()


def test_draws_with_one_pipeline_have_their_own_matrix_and_viewport():
    link, device = new_device()
    frame = device.begin_pass(clear_color=(0, 0, 0))
    frame.set_pipeline(device.create_pipeline())
    frame.set_vertex_buffer(device.create_buffer(rectangle(-0.25, -0.25, 0.25, 0.25)))
    for x in (-0.5, 0.5):
        move = np.eye(4)
        move[0, 3] = x
        frame.set_uniforms(transform=move)
        draw_quads(device, frame)
    frame.set_viewport(0, 0, W // 2, H // 2)
    draw_quads(device, frame)
    frame.end()
    want = np.zeros((H, W), bool)
    for x in (W // 4, 3 * W // 4):
        want[H // 2 - H // 8:H // 2 + H // 8, x - W // 8:x + W // 8] = True
    want[H // 4 - H // 16:H // 4 + H // 16, 3 * W // 8 - W // 16:3 * W // 8 + W // 16] = True
    assert ((picture(link) != 0) == want).all()


def test_polygons_stay_in_order_when_some_are_cut():
    """Five draws, each with a colour of its own: those cut at the picture's edge and those wholly in it, in turn."""
    link, device = new_device()
    frame = device.begin_pass(clear_color=(0, 0, 0))
    five = [RED, GREEN, BLUE, (1, 1, 0), (0, 1, 1)]
    for n, colour in enumerate(five):
        left, right = -2 if n == 0 else 0.4 * n - 1, 2 if n == 4 else 0.4 * n - 0.6
        draw(device, frame, rectangle(left, -0.3, right, 0.3), uniforms={"color": colour}, **QUAD)
    assert frame.end().clipped == 2
    row = colours(link)[H // 2]
    assert [tuple(row[int(W / 2 + W / 2 * x)]) for x in (-0.8, -0.4, 0, 0.4, 0.8)] == five


def test_depth():
    """Each compare function, with what is nearer, as far and farther; writing or not; nothing but the depth."""
    for compare, passes in {"never": "", "less": "n", "equal": "e", "lequal": "ne", "greater": "f", "notequal": "nf", "gequal": "ef", "always": "nef"}.items():
        for z, name in ((-0.5, "n"), (0, "e"), (0.5, "f")):
            link, device = new_device()
            frame = device.begin_pass(clear_color=(0, 0, 0), clear_depth=0.5)
            draw(device, frame, rectangle(z=z), **QUAD, depth_compare=compare)
            frame.end()
            assert picture(link).all() == picture(link).any() == (name in passes), (compare, name)
    for write, only, want in ((True, False, RED), (False, False, BLUE), (True, True, (0, 0, 0))):
        link, device = new_device()
        frame = device.begin_pass(clear_color=(0, 0, 0), clear_depth=1.0)
        draw(device, frame, rectangle(z=-0.5), uniforms={"color": RED}, **QUAD, depth_compare="less", depth_write=write, color_write="" if only else "rgb")
        draw(device, frame, rectangle(z=0.5), uniforms={"color": BLUE}, **QUAD, depth_compare="less")
        frame.end()
        assert (colours(link) == want).all()


# ---- what the PC does in the FPGA's place ----------------------------------------------
def test_a_strip_of_lines_starts_anew():
    """At the highest index, as a strip of triangles does."""
    link, device = new_device()
    frame = device.begin_pass(clear_color=(0, 0, 0))
    places = np.array([(-0.5, 0.5, 0), (0.5, 0.5, 0), (0.5, -0.5, 0), (-0.5, -0.5, 0)])
    draw(device, frame, {"position": places}, indices=np.array([0, 1, 65535, 2, 3], np.uint16), topology="line_strip", line_width=4)
    assert frame.end().polygons == 2
    seen = picture(link) != 0
    assert seen[H // 4, W // 2] and seen[3 * H // 4, W // 2] and not seen[H // 2].any()


def test_lines():
    """Of a width in pixels, wherever they go, and cut at the near plane."""
    link, device = new_device()
    frame = device.begin_pass(clear_color=(0, 0, 0))
    draw(device, frame, {"position": np.array([(-0.5, 0, 0), (0.5, 0, 0), (0.75, -0.5, 0), (0.75, 0.5, 0)])}, topology="line_list", line_width=4)
    frame.end()
    want = np.zeros((H, W), bool)
    want[H // 2 - 2:H // 2 + 2, W // 4:3 * W // 4] = True
    want[H // 4:3 * H // 4, 7 * W // 8 - 2:7 * W // 8 + 2] = True
    assert ((picture(link) != 0) == want).all()
    # Straight on from behind the eye to far away, a little below: from the bottom of the picture to its middle.
    link, device = new_device()
    frame = device.begin_pass(clear_color=(0, 0, 0))
    draw(device, frame, {"position": np.array([(0, -1, 50), (0, -1, -5000), (0, -1, 50), (0, -1, 9)], float)}, uniforms={"transform": VIEW}, topology="line_list", line_width=2)
    assert frame.end().drawn == 1                                   # (the second is all behind the eye)
    rows, columns = np.nonzero(picture(link))
    assert set(columns) == {W // 2 - 1, W // 2} and rows.min() == H // 2 and rows.max() == H // 2 + W // 8 - 1


def test_points_and_sprites():
    for sprite in (False, True):
        link, device = new_device()
        frame = device.begin_pass(clear_color=(0, 0, 0))
        picture_of = np.zeros((8, 8, 3))
        picture_of[:4, :4], picture_of[4:, 4:] = RED, GREEN
        texture = device.create_texture(picture_of, mipmaps=False) if sprite else None
        draw(device, frame, {"position": np.array([(-0.5, 0, 0), (0.5, 0, 0)])}, topology="point_list", point_size=8, textures=[(texture, Sampler(mag="nearest", min="nearest"))])
        frame.end()
        seen = colours(link)
        want = np.zeros((H, W, 3))
        for x in (W // 4, 3 * W // 4):
            want[H // 2 - 4:H // 2 + 4, x - 4:x + 4] = picture_of if sprite else 1
        assert (seen == want).all()
    # As large far away as near by.
    link, device = new_device()
    frame = device.begin_pass(clear_color=(0, 0, 0))
    draw(device, frame, {"position": np.array([(-3.0, 0, -6), (50, 0, -100)])}, uniforms={"transform": VIEW}, topology="point_list", point_size=8)
    frame.end()
    assert (picture(link)[:, :W // 2] != 0).sum() == (picture(link)[:, W // 2:] != 0).sum() == 64


def test_a_point_has_its_size_in_every_viewport():
    link, device = new_device()
    frame = device.begin_pass(clear_color=(0, 0, 0))
    frame.set_pipeline(device.create_pipeline(topology="point_list", point_size=8))
    frame.set_vertex_buffer(device.create_buffer({"position": np.zeros((1, 3))}))
    for viewport in ((0, 0, W // 2, H), (W // 2, 0, W // 4, H // 2)):
        frame.set_viewport(*viewport)
        frame.draw(0, 1)
    frame.end()
    want = np.zeros((H, W), bool)
    want[H // 2 - 4:H // 2 + 4, W // 4 - 4:W // 4 + 4] = want[H // 4 - 4:H // 4 + 4, 5 * W // 8 - 4:5 * W // 8 + 4] = True
    assert ((picture(link) != 0) == want).all()


def test_a_pass_asks_the_board_nothing():
    """An answer comes only when all the drawing before it is done: one question a pass cost 3 ms of 17."""
    link, device = new_device()
    texture = device.create_texture(np.ones((4, 4, 3)))
    for n in range(3):
        if n == 1:                                                  # (the first may find out what the design has)
            link.read = lambda addr: pytest.fail(f"reads register {addr:#x}")
        frame = device.begin_pass(clear_color=(0, 0, 0), clear_depth=1.0)
        for desc in ({}, {"blend": "alpha"}, {"color_combine": "add"}, {"alpha_test": ("less", 0.5)}, {"perspective_color": False}, {"texture_combine": "mix_texture_alpha"}):
            draw(device, frame, rectangle(color=np.eye(4)), textures=[texture, texture], **QUAD, **desc)
        frame.end()


def test_state_that_was_changed_below_is_set_again():
    """`raster` may be used between passes."""
    link, device = new_device()
    pipeline, buffer = device.create_pipeline(), device.create_buffer(rectangle())
    for _ in range(2):
        frame = device.begin_pass(clear_color=(0, 0, 0))
        frame.set_pipeline(pipeline)
        frame.set_vertex_buffer(buffer)
        draw_quads(device, frame)
        frame.end()
        assert picture(link).all()
        device.raster.scissor(0, 0, 1, 1)
        device.raster.blend(True, alpha=0)
        device.raster.depth(True, True, "never")


def test_triangles_as_lines():
    """The edges of each triangle: of a square also the one across it, whatever its faces are."""
    link, device = new_device()
    frame = device.begin_pass(clear_color=(0, 0, 0))
    draw(device, frame, rectangle(-0.5, -0.5, 0.5, 0.5), **QUAD, fill="lines", line_width=2)
    assert frame.end().polygons == 6
    seen = picture(link) != 0
    want = np.zeros((H, W), bool)
    want[H // 4 - 1:3 * H // 4 + 1, W // 4 - 1:3 * W // 4 + 1] = True
    want[H // 4 + 1:3 * H // 4 - 1, W // 4 + 1:3 * W // 4 - 1] = False
    y, x = np.mgrid[:H, :W] + 0.5
    off = np.abs((x - W / 2) * H / 2 + (y - H / 2) * W / 2) / np.hypot(W / 2, H / 2)         # from the line across
    want |= (off < 1) & (np.abs(x - W / 2) < W / 4)
    assert (seen != want).sum() <= 8                                # (the corners)


def test_flat_shading_takes_the_first_corner():
    link, device = new_device()
    frame = device.begin_pass(clear_color=(0, 0, 0))
    corners = np.array([(-1, 1, 0), (-1, -1, 0), (1, 1, 0), (1, -1, 0)], float)
    draw(device, frame, {"position": corners, "color": np.array([RED, GREEN, BLUE, BLUE])}, topology="triangle_strip", shade="flat")
    frame.end()
    seen = colours(link)
    assert (seen[2, 2] == RED).all() and (seen[-3, -3] == GREEN).all() and len(np.unique(picture(link))) == 2


def test_depth_bias():
    """A picture on a wall in the wall's own plane: with a bias it is over it everywhere; a wall seen at an angle needs the slope's part."""
    wall = np.array([(-20, -9, -8), (20, -9, -90), (20, 9, -90), (-20, 9, -8)], float)
    part = wall[[0, 0, 0, 0]] + np.array([(.1, .3), (.7, .2), (.9, .8), (.2, .6)]) @ np.array([wall[1] - wall[0], wall[3] - wall[0]])
    for bias in (0, -3, 3):
        for slope in (0, -1, 1):
            link, device = new_device()
            frame = device.begin_pass(clear_color=(0, 0, 0), clear_depth=1.0)
            draw(device, frame, {"position": wall}, uniforms={"transform": VIEW, "color": BLUE}, **QUAD, depth_compare="less")
            draw(device, frame, {"position": part}, uniforms={"color": RED}, **QUAD, depth_compare="always", depth_write=False)
            frame.end()
            place = (colours(link) == RED).all(axis=2)
            frame = device.begin_pass(clear_color=(0, 0, 0), clear_depth=1.0)
            draw(device, frame, {"position": wall}, uniforms={"transform": VIEW, "color": BLUE}, **QUAD, depth_compare="less")
            draw(device, frame, {"position": part}, uniforms={"color": RED}, **QUAD, depth_compare="less", depth_bias=bias, depth_bias_slope=slope)
            frame.end()
            seen = (colours(link) == RED).all(axis=2)
            assert place.sum() > 150 and not (seen & ~place).any()
            if slope == -1:
                assert (seen == place).all()
            elif slope == 1:
                assert not seen.any()
            elif bias:                                              # (here 3 steps are little: the wall's depth changes by 340 a pixel)
                assert not seen.any() if bias > 0 else 0 < seen.sum() < place.sum()


def test_depth_bias_is_glpolygonoffsets():
    points = np.array([(0, 0, 100), (10, 0, 130), (10, 20, 210), (0, 20, 180)], float)          # 3 a pixel across, 4 down
    assert np.allclose(gpu_pass.depth_slopes(points, np.array([4])), 4)


def test_a_vertex_program():
    """One that does what the fixed stage does gives its picture; one that bends the floor and lights it does that."""
    def same(fields, uniforms):
        return {"position": np.hstack([fields["place"], np.ones((len(fields["place"]), 1))]) @ uniforms["both"].T, "color": fields["tint"]}

    mesh, indices, _size = ball()
    pictures = []
    for program in (None, same):
        link, device = new_device()
        frame = device.begin_pass(clear_color=(0, 0, 0), clear_depth=1.0)
        given = mesh if program is None else {"place": mesh["position"], "tint": mesh["color"]}
        draw(device, frame, given, indices=indices, uniforms={"transform": VIEW, "both": VIEW}, depth_compare="less", vertex=program)
        frame.end()
        pictures.append(picture(link))
    assert (pictures[0] == pictures[1]).all() and pictures[0].any()
    # The same with other names for the columns, and the fixed stage.
    link, device = new_device()
    frame = device.begin_pass(clear_color=(0, 0, 0), clear_depth=1.0)
    draw(device, frame, {"place": mesh["position"], "tint": mesh["color"]}, indices=indices, uniforms={"transform": VIEW}, depth_compare="less",
         attributes={"position": "place", "color": "tint"})
    frame.end()
    assert (picture(link) == pictures[0]).all()


def test_colours_and_texture_coordinates_of_the_fixed_stage():
    """The vertices' colours times `color`, in bytes or fractions; and u, v moved and scaled."""
    link, device = new_device()
    frame = device.begin_pass(clear_color=(0, 0, 0))
    draw(device, frame, rectangle(color=np.full((4, 3), 255, np.uint8)), uniforms={"color": (0, 1, 1)}, **QUAD)
    frame.end()
    assert (colours(link) == (0, 1, 1)).all()
    stripes = np.zeros((8, 8, 3))
    stripes[:, 4:] = 1
    link, device = new_device()
    frame = device.begin_pass(clear_color=RED)
    draw(device, frame, rectangle(), uniforms={"uv0_transform": [(0.5, 0, 0.5), (0, 1, 0)]}, textures=[(device.create_texture(stripes, mipmaps=False), Sampler(mag="nearest", min="nearest"))], **QUAD)
    frame.end()
    assert (colours(link) == 1).all()                              # only the right half is seen


# ---- blending, tests, textures ---------------------------------------------------------
def by_formula(blend, s, d, a):
    s, d = np.array(s, float), np.array(d, float)
    factors = {"zero": 0, "one": 1, "src_color": s, "one_minus_src_color": 1 - s, "dst_color": d, "one_minus_dst_color": 1 - d, "src_alpha": a,
               "one_minus_src_alpha": 1 - a, "dst_alpha": 1, "one_minus_dst_alpha": 0, "src_alpha_saturate": 0}
    if blend.op in ("min", "max"):
        return getattr(np, blend.op + "imum")(s, d)
    x, y = s * factors[blend.source], d * factors[blend.destination]
    return np.clip({"add": x + y, "subtract": x - y, "reverse_subtract": y - x}[blend.op], 0, 1)


EXACT = [Blend(*what) for what in itertools.product(gpu.BLEND_FACTORS, gpu.BLEND_FACTORS, ("add", "subtract", "reverse_subtract"))
         if gpu.blend_mode(Blend(*what))[1] == 0]


def test_every_blend_that_is_called_exact_is():
    """Drawn by the model, and by the formula: all of them side by side, for some colours, what is there, and alpha."""
    assert len(EXACT) > 40 and {gpu.blend_mode(blend)[0] for blend in EXACT} == {"off", "keep", "over", "add", "add_all", "multiply", "premultiplied"}
    for s, d, a in (((0.2, 0.5, 0.9), (0.6, 0.3, 0.8), 0.4), ((1, 0, 0.5), (0.2, 0.9, 0.5), 0.8), ((0.1, 0.4, 0.3), (0.9, 0.1, 0.6), 0.0)):
        link, device = new_device()
        frame = device.begin_pass(clear_color=d)
        for n, blend in enumerate(EXACT):
            left, bottom = n % 16 / 8 - 1, n // 16 / 6 - 1
            draw(device, frame, rectangle(left, bottom, left + 1 / 8, bottom + 1 / 6), uniforms={"color": (*s, a)}, **QUAD, blend=blend)
        frame.end()
        seen = colours(link)
        for n, blend in enumerate(EXACT):
            assert np.abs(seen[H - 2 - 4 * (n // 16), n % 16 * 4 + 1] - by_formula(blend, s, d, a)).max() < 0.05, (blend, s, d, a)


def test_blends_that_are_not_there():
    """The nearest is taken and said, or nothing is drawn; never opaque, and never quietly."""
    for blend, name in ((Blend("one_minus_dst_color", "one"), "blend.near"), (Blend("dst_color", "src_color"), "blend.near"),
                        (Blend("zero", "one_minus_src_color"), "blend.other"), (Blend("one", "one", "reverse_subtract"), "blend.other")):
        link, device = new_device()
        pipeline = device.create_pipeline(blend=blend)
        assert name in [note.feature for note in pipeline.notes] and pipeline.native.blend != "off" and pipeline.native.skip == (name == "blend.other")
        frame = device.begin_pass(clear_color=(0.5, 0.5, 0.5))
        before = picture(link)
        draw(device, frame, rectangle(), uniforms={"color": (0.5, 0.5, 0.5)}, **QUAD, blend=blend)
        frame.end()
        assert (picture(link) == before).all() == (name == "blend.other")
        assert device.wanted[name] == 1 and any(name in line for line in device.report())
        with pytest.raises(gpu.Missing):
            new_device(strict=True)[1].create_pipeline(blend=blend)


def test_near_is_never_opaque_and_never_nothing():
    for what in itertools.product(gpu.BLEND_FACTORS, gpu.BLEND_FACTORS, gpu.BLEND_OPS):
        mode, error = gpu.blend_mode(Blend(*what))
        assert error == 0 or mode not in ("off", "keep"), what


def test_one_and_one_leaves_every_alpha_out():
    """The vertices' and the texture's."""
    clear = np.ones((4, 4, 4))
    clear[..., 3] = 0.2
    link, device = new_device()
    texture = device.create_texture(clear, mipmaps=False)
    frame = device.begin_pass(clear_color=(0.25, 0, 0))
    draw(device, frame, rectangle(right=0, color=np.array([(0.5, 0.5, 0, part) for part in (0, 0.3, 0.6, 1)])), **QUAD, blend="add_all")
    draw(device, frame, rectangle(left=0), uniforms={"color": (0.5, 0.5, 0, 1)}, textures=[texture], **QUAD, blend="add_all")
    frame.end()
    assert np.abs(colours(link) - (0.75, 0.5, 0)).max() < 0.05


def test_with_an_alpha_test_the_alpha_cannot_be_left_out():
    assert gpu.blend_mode(gpu.BLENDS["add_all"])[1] == 0 and gpu.blend_mode(gpu.BLENDS["add_all"], alpha_counts=True)[1] > 0


def test_alpha_from_texture_vertices_and_colour():
    alpha = np.ones((8, 8, 4))
    alpha[:, :4, 3] = 0
    for how in ("test", "blend", "vertices"):
        link, device = new_device()
        frame = device.begin_pass(clear_color=BLUE)
        texture = device.create_texture(alpha, mipmaps=False)
        assert texture.native.format == "argb1555"
        nearest = Sampler(mag="nearest", min="nearest")
        if how == "vertices":
            draw(device, frame, rectangle(color=np.array([(*RED, 0), (*RED, 1), (*RED, 1), (*RED, 0)], float)), **QUAD, blend="alpha")
        else:
            draw(device, frame, rectangle(), uniforms={"color": RED}, textures=[(texture, nearest)], **QUAD, **({"alpha_test": ("gequal", 0.5)} if how == "test" else {"blend": "alpha"}))
        frame.end()
        row = colours(link)[H // 2]
        assert np.abs(row[1] - BLUE).max() < 0.06 and np.abs(row[-2] - RED).max() < 0.06
        assert how != "vertices" or np.abs(row[W // 2] - (0.5, 0, 0.5)).max() < 0.06


def test_pictures_of_every_kind():
    _link, device = new_device()
    grey = np.array([[0, 128], [255, 64]], np.uint8)
    for picture_of, format, notes in ((grey, "rgb565", ()), (np.dstack([grey, grey]), "argb4444", ("texture.alpha",)), (np.dstack([grey] * 3), "rgb565", ()),
                                      (np.ones((2, 2, 4)), "rgb565", ()), (np.ones((48, 320, 3)), "rgb565", ("texture.large",)), (np.ones((48, 40, 3)), "rgb565", ("texture.size",))):
        texture = device.create_texture(picture_of)
        assert texture.native.format == format and texture.notes == notes and texture.size == np.shape(picture_of)[1::-1]
    assert raster.sides(texture.native.size) == (32, 64)
    assert np.allclose(gpu.with_alpha(grey)[1, 0], 1) and np.allclose(gpu.with_alpha(np.dstack([grey, grey]))[0, 1], 128 / 255)


def test_writing_part_of_a_texture():
    """As if it had been made so at once, mip levels and all; and only what changes is sent."""
    rnd = np.random.default_rng(8)
    whole, part = rnd.uniform(0, 1, (64, 32, 3)), rnd.uniform(0, 1, (5, 9, 3))
    link, device = new_device()
    texture = device.create_texture(whole)
    sent = []
    write = link.mem_write
    link.mem_write = lambda addr, words: (sent.append(len(words)), write(addr, words))
    registers, was = [], link.write
    link.write = lambda addr, value: (registers.append((addr, value)), was(addr, value))
    texture.write(part, x=20, y=40)
    assert (raster.RAST_CTRL, raster.CTRL_FLUSH_TEX) in registers              # the FPGA may have the old texels in its cache
    assert 0 < sum(sent) < 64 * 32
    whole[40:45, 20:29] = part
    other = device.create_texture(whole)
    room = raster.texture_room((32, 64))
    assert link.mem_read(texture.native.base, room) == link.mem_read(other.native.base, room)
    with pytest.raises(ValueError):
        texture.write(part, x=30, y=0)


@pytest.mark.parametrize("size", [(32, 32), (64, 32), (16, 64)])
def test_writing_single_texels(size):
    """As if it had been made so at once; only the blocks they are in are sent."""
    rnd = np.random.default_rng(4)
    width, height = size
    whole = rnd.uniform(0, 1, (height, width, 3))
    link, device = new_device()
    texture = device.create_texture(whole, mipmaps=False)
    sent, write = [], link.mem_write
    link.mem_write = lambda addr, words: (sent.append(len(words)), write(addr, words))
    places = rnd.permutation(width * height)[:7]
    x, y, colors = places % width, places // width, rnd.uniform(0, 1, (7, 3))
    texture.write_texels(x, y, colors)
    assert 0 < sum(sent) <= 7 * 64
    whole[y, x] = colors
    other = device.create_texture(whole, mipmaps=False)
    room = raster.texture_room((width, height), False)
    assert link.mem_read(texture.native.base, room) == link.mem_read(other.native.base, room)
    sent.clear()
    texture.write_texels(x, y, colors)
    assert not sent                                                              # nothing new
    texture.write(whole[:4, :4][::-1], x=0, y=0)                                 # the two kinds of writing know of each other
    whole[:4, :4] = whole[:4, :4][::-1].copy()
    other = device.create_texture(whole, mipmaps=False)
    assert link.mem_read(texture.native.base, room) == link.mem_read(other.native.base, room)
    for wrong in (lambda: texture.write_texels([width], [0], [(0, 0, 0)]), lambda: device.create_texture(whole).write_texels([0], [0], [(0, 0, 0)])):
        with pytest.raises(ValueError):
            wrong()


def test_drawing_into_a_texture():
    link, device = new_device()
    target = device.create_texture(size=(32, 16), mipmaps=False)
    frame = device.begin_pass(target, clear_color=GREEN, clear_depth=1.0)
    draw(device, frame, rectangle(right=0), uniforms={"color": RED}, **QUAD)
    frame.end()
    frame = device.begin_pass(clear_color=(0, 0, 0), clear_depth=1.0)
    draw(device, frame, rectangle(), textures=[(target, Sampler(mag="nearest", min="nearest"))], **QUAD)
    frame.end()
    seen = colours(link)
    assert (seen[:, :W // 2] == RED).all() and (seen[:, W // 2:] == GREEN).all()


def test_viewport_and_scissor():
    link, device = new_device()
    frame = device.begin_pass(clear_color=(0, 0, 0), clear_depth=1.0)
    frame.set_viewport(8, 4, 32, 16)
    draw(device, frame, rectangle(-3, -3, 3, 3), uniforms={"color": RED}, **QUAD)
    frame.set_scissor(30, 10, 99, 5)
    draw(device, frame, rectangle(-3, -3, 3, 3), uniforms={"color": GREEN}, **QUAD)
    frame.set_viewport(0, 0, W, H, near=0.5, far=0.75)
    frame.set_scissor()
    draw(device, frame, rectangle(-1, -1, 1, -0.5, z=1), uniforms={"color": BLUE}, **QUAD, depth_compare="less")
    draw(device, frame, rectangle(-1, -1, 0, -0.5, z=0), uniforms={"color": (1, 1, 1)}, **QUAD, depth_compare="less")
    frame.end()
    want = np.zeros((H, W, 3))
    want[4:20, 8:40] = RED
    want[10:15, 30:40] = GREEN
    want[36:], want[36:, :W // 2] = BLUE, 1
    assert (colours(link) == want).all()


def test_fog():
    link, device = new_device()
    frame = device.begin_pass(clear_color=(0, 0, 0), clear_depth=1.0)
    frame.set_fog(BLUE, gpu.fog_by_distance(lambda distance: (distance - 10) / 40, near=4))
    for x, distance in ((-3, 8), (0, 30), (3, 60)):
        square = np.array([(-1, -1), (1, -1), (1, 1), (-1, 1)]) * distance / 4 + (x * distance / 5, 0)
        draw(device, frame, {"position": np.hstack([square, np.full((4, 1), -distance)])}, uniforms={"transform": VIEW, "color": RED}, **QUAD, fog="depth")
    frame.end()
    row = colours(link)[H // 2]
    for x, amount in ((-3, 0), (0, 0.5), (3, 1)):
        assert np.abs(row[int(W / 2 + W / 2 * x / 5)] - (1 - amount, 0, amount)).max() < 0.06


def test_how_textures_are_combined():
    link, device = new_device()
    first, second = (device.create_texture(np.full((4, 4, 3), value), mipmaps=False, unit=unit) for unit, value in enumerate((0.6, 0.5)))
    cases = [("modulate", "modulate", 0.6 * 0.5 * 0.8), ("modulate2x", "modulate", 0.6 * 0.8), ("add", "modulate", 0.8), ("modulate", "replace", 0.3),
             ("modulate", "add", 1.0), ("add_signed", "modulate2x", 0.96), ("dot3", "subtract", 0.24)]
    frame = device.begin_pass(clear_color=(0, 0, 0))
    for n, (textures, colour, _want) in enumerate(cases):
        draw(device, frame, rectangle(n / 4 - 1, -1, n / 4 - 0.75, 1), uniforms={"color": (0.8, 0.8, 0.8)}, textures=[first, second], **QUAD, texture_combine=textures, color_combine=colour)
    frame.end()
    row = colours(link)[H // 2]
    for n, (_textures, _colour, want) in enumerate(cases):
        assert np.abs(row[8 * n + 4] - want).max() < 0.05, cases[n]
    assert device.wanted == {"combine.other": 1}


# ---- what is not there -------------------------------------------------------------------
def test_every_answer_is_in_the_specification():
    spec = (ROOT / "docs" / "gpu-spec.md").read_text()
    for name, feature in gpu.FEATURES.items():
        assert feature.answer in gpu.ANSWERS and re.search(rf"^\| {feature.spec} \|", spec, re.M), name
        assert feature.needs is None or feature.needs in raster.CAPABILITIES, name


def test_the_table_in_the_document_is_this_one():
    assert "\n".join(gpu.feature_table()) in (ROOT / "docs" / "graphics-api.md").read_text(), "print(*gpu.feature_table(), sep='\\n') has it"


def test_everything_that_can_be_said_gets_an_answer():
    """Every value of every setting makes a pipeline that can be drawn with, and what it is not is noted."""
    values = {"topology": gpu.TOPOLOGIES, "cull": ("back", "front"), "front_face": ("cw",), "fill": ("lines",), "shade": ("flat",), "depth_compare": gpu.COMPARES,
              "depth_bias": (5,), "depth_bias_slope": (1,), "blend": tuple(gpu.BLENDS) + tuple(Blend(a, b, op) for a, b, op in zip(gpu.BLEND_FACTORS, gpu.BLEND_FACTORS[::-1], itertools.cycle(gpu.BLEND_OPS))),
              "color_write": ("rgba", "r", ""), "alpha_test": tuple((compare, 0.5) for compare in gpu.COMPARES), "stencil": (Stencil(), Stencil("equal", passed="increment")),
              "texture_combine": raster.TEXTURE_COMBINES + gpu.OTHER_COMBINES, "color_combine": raster.COLOR_COMBINES + ("replace",) + gpu.OTHER_COMBINES,
              "texture_alpha": (False,), "vertex_alpha": (False,), "perspective_color": (False,), "fog": ("depth", "vertex"), "dither": (False,), "logic_op": ("xor",), "samples": (4,),
              "line_width": (2,), "point_size": (3,), "depth_write": (False,), "vertex": (gpu.fixed_vertex_stage,), "attributes": ({"color": "position"},)}
    assert set(values) == {field.name for field in dataclasses.fields(gpu.PipelineDesc)}
    link, device = new_device()
    texture = device.create_texture(np.ones((4, 4, 3)))
    frame = device.begin_pass(clear_color=(0, 0, 0), clear_depth=1.0)
    asked = 0
    for name, some in values.items():
        for value in some:
            draw(device, frame, rectangle(), count=4, textures=[texture, texture], **{name: value})
            asked += 1
    stats = frame.end()
    assert stats.calls == asked > 80
    assert set(device.wanted) == {name for name, feature in gpu.FEATURES.items() if feature.answer in ("approximate", "missing")
                                  and name.split(".")[0] in ("blend", "stencil", "logic_op", "multisample", "combine", "color_write", "fog")}
    for name in ("topology", "blend", "stencil", "fog"):
        with pytest.raises(ValueError):
            device.create_pipeline(**{name: "no such thing"})


def test_stencil_draws_nothing_that_would_do_harm():
    link, device = new_device()
    frame = device.begin_pass(clear_color=(0, 0, 0))
    draw(device, frame, rectangle(right=0), **QUAD, stencil=Stencil("always", passed="replace"))
    draw(device, frame, rectangle(left=0), **QUAD, stencil=Stencil("equal", 1))
    frame.end()
    assert picture(link)[:, :W // 2].all() and not picture(link)[:, W // 2:].any()
    assert device.wanted == {"stencil": 2}


def test_samplers():
    """Clamped, repeating, and those that are not there: noted for each polygon drawn with them, once."""
    stripes = np.zeros((8, 8, 3))
    stripes[:, 4:] = 1
    for wrap, want in (("repeat", [0, 1, 0, 1]), ("clamp", [0, 1, 1, 1]), ("border", [0, 1, 1, 1]), ("mirror", [0, 1, 0, 1])):
        link, device = new_device()
        frame = device.begin_pass(clear_color=RED)
        texture = device.create_texture(stripes, mipmaps=False)
        draw(device, frame, rectangle(uv0=np.array([(0, 1), (2, 1), (2, 0), (0, 0)], float)), textures=[(texture, Sampler(wrap_u=wrap, min="nearest", mag="nearest"))], **QUAD)
        frame.end()
        row = colours(link)[H // 2]
        assert [row[x, 0] for x in (8, 24, 40, 56)] == want
        assert device.wanted == ({f"sampler.{wrap}": 1} if wrap in ("border", "mirror") else {})
    _link, strict = new_device(strict=True)
    frame = strict.begin_pass()
    for sampler in (Sampler(wrap_v="mirror"), Sampler(min="nearest"), Sampler(anisotropy=8), Sampler(lod_max=2)):
        with pytest.raises(gpu.Missing):
            frame.set_texture(0, None, sampler)
    with pytest.raises(gpu.Missing):
        strict_frame = frame
        strict_frame.set_texture(2, object())


def test_a_design_without_something():
    """What the FPGA could do, but the design at hand does not have."""
    _link, device = new_device()
    device.has = [name for name in device.has if name not in ("texture_mix", "alpha_test")]
    pipeline = device.create_pipeline(texture_combine="mix_texture_alpha", alpha_test=("less", 0.5))
    assert pipeline.wants == ("alpha_test", "texture_combine.mix")


def test_mistakes_are_refused():
    _link, device = new_device()
    texture = device.create_texture(np.ones((4, 4, 3)))
    triangle = device.create_buffer({"position": np.zeros((3, 3))})
    frame = device.begin_pass()
    for wrong in (lambda: frame.draw(0, 3), lambda: device.begin_pass(), lambda: texture.write(np.ones((4, 4, 3))), lambda: device.present()):
        with pytest.raises(ValueError):                             # no pipeline; and what cannot be done within a pass
            wrong()
    frame.set_pipeline(device.create_pipeline())
    frame.set_vertex_buffer(triangle)
    frame.set_index_buffer(device.create_buffer(np.array([0, 1, 3], np.uint16)))
    for wrong in (lambda: frame.draw(1, 3), lambda: frame.draw_indexed(1, 3), lambda: device.create_buffer({"position": np.zeros((3, 3)), "uv0": np.zeros((2, 2))}),
                  lambda: device.create_buffer([0.5, 1.5]), lambda: device.create_buffer([0, 1, 2]), lambda: device.create_buffer(np.zeros(3, np.uint8)), lambda: triangle.write({"position": np.zeros((2, 3))}, first=2)):
        with pytest.raises(ValueError):
            wrong()
    frame.draw_indexed(0, 3)
    with pytest.raises(ValueError):
        frame.end()                                                 # index 3 of 3 vertices
    with pytest.raises(ValueError):
        frame.draw(0, 3)
    device.begin_pass().end()                                       # and the device is well again


def test_buffers_are_copies_and_can_be_written():
    places = rectangle()["position"]
    link, device = new_device()
    buffer = device.create_buffer(np.array([(tuple(place), (255, 0, 0, 255)) for place in places.tolist()], [("position", "<f4", 3), ("color", "u1", 4)]))
    places[:] = 0
    frame = device.begin_pass(clear_color=(0, 0, 0))
    frame.set_pipeline(device.create_pipeline())
    frame.set_vertex_buffer(buffer)
    draw_quads(device, frame)
    frame.end()
    assert (colours(link) == RED).all()
    buffer.write({"position": np.array([(0.0, 1, 0), (0, -1, 0)])}, first=2)
    buffer.write({"position": np.array([(-1.0, -1, 0), (-1, 1, 0)])}, first=0)
    frame = device.begin_pass(clear_color=(0, 0, 0))
    frame.set_pipeline(device.create_pipeline())
    frame.set_vertex_buffer(buffer)
    draw_quads(device, frame)
    frame.end()
    assert (colours(link)[:, :W // 2] == RED).all() and not picture(link)[:, W // 2:].any()
