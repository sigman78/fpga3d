"""sw/host/gl.py, bsp.py and walk.py on the reference model: the drawing layer against the
library's slower ways to the same words, and a level of two rooms that is made here. (No data of the game: it
does not belong in this repository.)"""

import io
import random
import struct
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "sw" / "host"))

import bsp  # noqa: E402
import gfx  # noqa: E402
import gl as opengl  # noqa: E402
import raster  # noqa: E402
import walk  # noqa: E402
from corridor import ModelLink, clipped  # noqa: E402

W, H = 64, 48


def new_gl():
    link = ModelLink()
    return link, opengl.GL(link, 0, W, H, fmt="indexed")


def picture(link):
    return link.mem_read(0, W * H)


# ---- the drawing layer -------------------------------------------------------------
@pytest.mark.parametrize("size", [(8, 8), (16, 4), (2, 32), (1, 1), (64, 64)])
def test_texture_words_are_the_librarys(size):
    rnd = np.random.default_rng(1)
    parts = rnd.integers(0, (32, 64, 32), (size[1], size[0], 3))
    rows = (parts[..., 0] << 11 | parts[..., 1] << 5 | parts[..., 2]).tolist()
    ours, theirs = opengl.image_words(parts / (31, 63, 31)).tolist(), raster.texture_words(rows)
    assert ours[:size[0] * size[1]] == theirs[:size[0] * size[1]]
    # (A mean just between two colours may be rounded to either: of two texels every second mean is.)
    apart = [max(abs((a >> at & most) - (b >> at & most)) for at, most in ((11, 31), (5, 63), (0, 31))) for a, b in zip(ours, theirs)]
    assert len(ours) == len(theirs) and max(apart) <= 1 and (size[0] != size[1] or sum(apart) <= len(ours) / 50)


def test_vertex_words_are_the_librarys():
    rnd = np.random.default_rng(2)
    counts = np.array([3, 5, 4])
    n, starts = int(counts.sum()), np.cumsum(counts) - counts
    points = rnd.uniform((-300, -300, 0), (900, 900, 65535), (n, 3))
    ws, uvs, uvs2, colours = rnd.uniform(4, 900, n), rnd.uniform(-900, 900, (n, 2)), rnd.uniform(-9, 256, (n, 2)), rnd.integers(0, 256, (n, 4))
    table = raster.vertex_table(points, ws, uvs, uvs2, colours, starts)
    for polygon, (start, count) in enumerate(zip(starts, counts)):
        for row in range(start, start + count):
            vert = raster.make_vertex([round(points[row, 0] * 16), round(points[row, 1] * 16), round(points[row, 2])], colours[row].tolist(),
                                      [round(part * 256) / 256 for part in uvs[row]], round(2 ** 31 * ws[start:start + count].min() / ws[row]),
                                      [round(part * 256) / 256 for part in uvs2[row]])
            assert table[row].tolist() == raster.vertex_words(vert), (polygon, row)


@pytest.mark.parametrize("change", [{"ws": 0}, {"uvs": 2049}, {"points": 3000}])
def test_what_does_not_fit_a_vertex_is_refused(change):
    given = {"points": np.full((3, 3), 5.0), "ws": np.full(3, 5.0), "uvs": np.zeros((3, 2)), "uvs2": np.zeros((3, 2)), "colors": np.zeros((3, 4))}
    for name, value in change.items():
        given[name] = given[name] * 0 + value
    with pytest.raises(ValueError):
        raster.vertex_table(**given, starts=np.array([0]))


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
    got, got_counts, which = opengl.clip(corners, counts, planes)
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


def test_triangles_are_drawn_as_the_library_draws_them():
    """100 triangles in view, more vertices than the FPGA's buffer has, with two textures: the same picture as from
    Raster.triangle, given places worked out here."""
    rnd = np.random.default_rng(4)
    places = rnd.uniform((-0.9, -0.65, 0), (0.9, 0.65, 0), (300, 3))
    away = rnd.uniform(5, 90, 300)
    places = places * away[:, None] - np.outer(away, (0, 0, 1))
    at, at2 = rnd.uniform(-3, 3, (300, 2)), rnd.uniform(0, 1, (300, 2))
    images = rnd.uniform(0, 1, (2, 16, 16, 3))
    pictures = []
    for ours in (True, False):
        link, gl = new_gl()
        first, second = gl.tex_image_2d(images[0]), gl.tex_image_2d(images[1], mipmap=False, second=True)
        gl.clear()
        if ours:
            gl.load_matrix("projection", opengl.perspective(90, W / H, 4))
            gl.enable("depth_test")
            gl.bind_texture(0, first)
            gl.bind_texture(1, second)
            gl.multi_draw_arrays([3] * 5, places[:15], at[:15], at2[:15])
            gl.multi_draw_arrays([3] * 95, places[15:], at[15:], at2[15:])
            stats = gl.flush()
            assert (stats.calls, stats.polygons, stats.drawn, stats.clipped, stats.triangles) == (2, 100, 100, 0, 100)
        else:
            r = gl.raster
            r.trilinear(True)
            r.texture(first.texture)
            r.texture2(second.texture)
            for n in range(0, 300, 3):
                r.triangle(*[(W / 2 + W / 2 * x / -z, H / 2 - W / 2 * y / -z, 65535 * (1 - 4 / -z)) for x, y, z in places[n:n + 3]],
                           uvs=(at[n:n + 3] * 16).tolist(), uvs2=(at2[n:n + 3] * 16).tolist(), ws=(-places[n:n + 3, 2]).tolist())
        pictures.append(picture(link))
    assert len(set(pictures[0])) > 100
    assert pictures[0] == pictures[1]



def noise(gl):
    """A texture whose mip levels all look different."""
    return gl.tex_image_2d(np.random.default_rng(3).uniform(0, 1, (64, 64, 3)))


def floor(near, far, y=-5.0):
    return np.array([(-9 * near, y, -near), (9 * near, y, -near), (9 * far, y, -far), (-9 * far, y, -far)])


def test_trilinear_only_where_the_level_changes():
    """A wall seen straight on, all of it from one level, is drawn as with bilinear filtering, and a floor that goes far away as with trilinear;
    "auto" walks as many pixels, and gives the wall and the floor each its own filter within one call."""
    wall = np.array([(-3, 0, -10), (3, 0, -10), (3, 3, -10), (-3, 3, -10)], float)
    at_wall, at_floor = np.array([(0, 0), (.2, 0), (.2, .1), (0, .1)]), np.array([(0, 0), (4, 0), (4, 30), (0, 30)], float)
    pictures = {}
    for name in opengl.FILTERS:
        link, gl = new_gl()
        gl.filter = name
        gl.load_matrix("projection", opengl.perspective(90, W / H, 4))
        gl.enable("depth_test")
        gl.bind_texture(0, noise(gl))
        gl.clear()
        gl.multi_draw_arrays([4, 4], np.concatenate([floor(5, 200), wall]), np.concatenate([at_floor, at_wall]))
        gl.flush()
        pictures[name] = np.array(picture(link)).reshape(H, W)
    upper, lower = slice(0, H // 2), slice(H // 2 + 2, H)
    assert (pictures["auto"][upper] == pictures["bilinear"][upper]).all()
    assert (pictures["auto"][lower] == pictures["trilinear"][lower]).all()
    assert (pictures["trilinear"][lower] != pictures["bilinear"][lower]).any()


def test_parts_of_one_surface_get_one_filter():
    """The near half of a floor alone would not need trilinear filtering; as part of a surface whose far half does, it gets it."""
    halves = np.concatenate([floor(5, 6), floor(6, 200)])
    at = np.array([(0, 0), (.1, 0), (.1, .01), (0, .01), (0, .01), (4, .01), (4, 30), (0, 30)], float)
    smooth = []
    for surfaces in ([7, 7], [7, 8]):
        _link, gl = new_gl()
        gl.filter = "auto"
        gl.load_matrix("projection", opengl.perspective(90, W / H, 4))
        gl.bind_texture(0, noise(gl))
        was = gl._smooth
        gl._smooth = lambda *what, was=was: smooth.append(was(*what).tolist()) or np.array(smooth[-1])
        gl.multi_draw_arrays([4, 4], halves, at, surfaces=surfaces)
        gl.flush()
    assert smooth == [[True, True], [False, True]]


@pytest.mark.parametrize("state", ["no depth test", "no depth mask", "lequal", "blend"])
def test_the_filter_does_not_change_the_order(state):
    """Two polygons one over the other in one call, the first with trilinear filtering: where the order decides, the second stays on top."""
    pictures = []
    for name in ("auto", "one by one"):
        link, gl = new_gl()
        gl.filter = "auto"
        gl.load_matrix("projection", opengl.perspective(90, W / H, 4))
        gl.enable("depth_test", state != "no depth test")
        gl.depth_mask(state != "no depth mask")
        gl.depth_func("lequal" if state == "lequal" else "less")
        gl.enable("blend", state == "blend")
        gl.blend_func("src_alpha", "one_minus_src_alpha")
        gl.color(1, 1, 1, 0.5)
        gl.bind_texture(0, noise(gl))
        gl.clear((0, 0, 1))
        first, second = floor(5, 200), floor(5, 200)
        at = np.array([(0, 0), (4, 0), (4, 30), (0, 30)], float), np.full((4, 2), 0.01)
        if name == "auto":
            gl.multi_draw_arrays([4, 4], np.concatenate([first, second]), np.concatenate(at))
        else:
            gl.multi_draw_arrays([4], first, at[0])
            gl.multi_draw_arrays([4], second, at[1])
        gl.flush()
        pictures.append(picture(link))
    assert pictures[0] == pictures[1]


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
        link, gl = new_gl()
        gl.load_matrix("projection", opengl.perspective(90, W / H, 4))
        gl.load_matrix("modelview", walk.view_matrix(np.array([rnd.uniform(-60, 60) for _ in range(3)]), rnd.uniform(0, 360), rnd.uniform(-90, 90)))
        gl.enable("depth_test")
        gl.color(1, 0, 0)
        gl.clear((0, 0, 1))
        gl.raster.clear_stats()
        gl.multi_draw_arrays([4] * 6, box(100))
        gl.flush()
        done = gl.raster.stats()
        assert set(picture(link)) == {0xF800}
        assert done["written"] == W * H and done["pixels"] <= W * H * 1.3


def test_what_is_out_of_view_is_not_sent():
    _link, gl = new_gl()
    gl.load_matrix("projection", opengl.perspective(90, W / H, 4))
    square = np.array([(-1, -1, 0), (1, -1, 0), (1, 1, 0), (-1, 1, 0)], float)
    for x, z in ((0, 9), (-50, -9), (50, -9)):                        # behind, left and right
        gl.multi_draw_arrays([4], square + (x, 0, z))
    assert gl.flush()[:5] == (3, 3, 0, 0, 0)
    assert gl.flush().calls == 0                                      # and nothing is kept for the next time


def test_state_is_that_of_each_call():
    """Three squares over each other: opaque, half transparent, and one that is behind them both."""
    link, gl = new_gl()
    gl.load_matrix("projection", opengl.perspective(90, W / H, 4))
    square = np.array([(-90, -90, 0), (90, -90, 0), (90, 90, 0), (-90, 90, 0)], float)
    gl.raster.dither(False)
    gl.clear()
    gl.enable("depth_test")
    gl.color(1, 0, 0)
    gl.multi_draw_arrays([4], square + (0, 0, -20))
    gl.enable("blend")
    gl.blend_func("src_alpha", "one_minus_src_alpha")
    gl.color(0, 0, 1, 0.5)
    gl.multi_draw_arrays([4], square + (0, 0, -10))
    gl.disable("blend")
    gl.color(0, 1, 0)
    gl.multi_draw_arrays([4], square + (0, 0, -30))
    gl.flush()
    (word,) = set(picture(link))
    assert abs((word >> 11) - 15.5) < 1 and word >> 5 & 63 == 0 and abs((word & 31) - 15.5) < 1


def test_polygons_stay_in_order_when_some_are_cut():
    """Five calls, each with a colour of its own: those cut at the picture's edge and those wholly in it, in turn."""
    link, gl = new_gl()
    gl.load_matrix("projection", opengl.perspective(90, W / H, 4))
    gl.raster.dither(False)
    gl.clear()
    colours = [(1, 0, 0), (0, 1, 0), (0, 0, 1), (1, 1, 0), (0, 1, 1)]
    for n, colour in enumerate(colours):
        left, right = -20 if n == 0 else 4 * n - 10, 20 if n == 4 else 4 * n - 6
        gl.color(*colour)
        gl.multi_draw_arrays([4], np.array([(left, -3, -10), (right, -3, -10), (right, 3, -10), (left, 3, -10)], float))
    assert gl.flush().clipped == 2
    row = picture(link)[W * H // 2:W * H // 2 + W]
    assert [row[int(W / 2 + 3.2 * x)] for x in (-8, -4, 0, 4, 8)] == [0xF800, 0x07E0, 0x001F, 0xFFE0, 0x07FF]


def test_each_call_has_its_matrix():
    link, gl = new_gl()
    gl.load_matrix("projection", opengl.perspective(90, W / H, 4))
    gl.clear()
    square = np.array([(-2, -2, -10), (2, -2, -10), (2, 2, -10), (-2, 2, -10)], float)
    for x, colour in ((-6, (1, 0, 0)), (6, (0, 0, 1))):
        move = np.eye(4)
        move[0, 3] = x
        gl.load_matrix("modelview", move)
        gl.color(*colour)
        gl.multi_draw_arrays([4], square)
    gl.flush()
    row = picture(link)[W * H // 2:W * H // 2 + W]
    assert (row[W // 2 - 19], row[W // 2], row[W // 2 + 19]) == (0xF800, 0, 0x001F)


def test_without_the_depth_mask_no_depth_is_written():
    link, gl = new_gl()
    gl.load_matrix("projection", opengl.perspective(90, W / H, 4))
    gl.clear()
    gl.enable("depth_test")
    square = np.array([(-90, -90, 0), (90, -90, 0), (90, 90, 0), (-90, 90, 0)], float)
    gl.depth_mask(False)
    gl.color(1, 0, 0)
    gl.multi_draw_arrays([4], square + (0, 0, -10))
    gl.depth_mask(True)
    gl.color(0, 0, 1)
    gl.multi_draw_arrays([4], square + (0, 0, -20))
    gl.flush()
    assert set(picture(link)) == {0x001F}


def test_what_is_missing_says_so():
    _link, gl = new_gl()
    for what in (lambda: gl.enable("stencil_test"), lambda: gl.blend_func("one", "one"), lambda: gl.tex_env("dot3"),
                 lambda: gl.tex_image_2d(np.zeros((4, 4, 4)))):
        with pytest.raises(opengl.Missing):
            what()


def test_a_texture_of_another_size_is_resized():
    link, gl = new_gl()
    image = gl.tex_image_2d(np.full((48, 320, 3), 255, np.uint8))
    assert raster.sides(image.texture.size) == (256, 32 if round(np.log2(48)) == 5 else 64)
    assert set(link.mem_read(image.texture.base, 256)) == {0xFFFF}


# ---- a level -----------------------------------------------------------------------
SKY_COLOURS = {"rt": (255, 0, 0), "lf": (0, 255, 0), "bk": (255, 255, 0), "ft": (0, 255, 255), "up": (0, 0, 255), "dn": (255, 0, 255)}


def small_level():
    """A .pak with a level of two rooms side by side, open to each other: A, x from -64 to 64, and B, from 64 to 192. Both are 128
    wide and high. B has sky for a ceiling and glass across it. From A only A is seen (so the file says), from B both. In A there is a door, whose place is
    given by its origin, and a trigger; and a light that is switched off lights A's floor."""
    planes, points, edges, surf_edges, faces, lighting = [], [], [(0, 0)], [], [], bytearray()
    texinfo = [("wall", 0), ("sky", bsp.SURF_SKY | bsp.SURF_NODRAW), ("glass", bsp.SURF_TRANS33), ("hidden", bsp.SURF_NODRAW)]

    def plane(normal, dist):
        planes.append(struct.pack("<4fi", *normal, dist, 0))
        return len(planes) - 1

    def face(axis, at, facing, low, high, texture=0, styles=(0,), light=(128,)):
        """A rectangle across `axis` at `at`; `low` and `high` are its corners in the other two."""
        a, b = [n for n in range(3) if n != axis]
        ring = []
        for u, v in ((low[0], low[1]), (high[0], low[1]), (high[0], high[1]), (low[0], high[1])):
            place = [0.0] * 3
            place[axis], place[a], place[b] = at, u, v
            ring.append(place)
        first = len(surf_edges)
        for n in range(4):
            points.append(ring[n])
            edges.append((len(points) - 1, len(points) if n < 3 else len(points) - 4))
            surf_edges.append(len(edges) - 1)
        if len(faces) % 2:                                             # in every second face, two edges are used backwards
            for n in range(first, first + 4, 2):
                edges[surf_edges[n]] = edges[surf_edges[n]][::-1]
                surf_edges[n] = -surf_edges[n]
        normal = [0.0] * 3
        normal[axis] = 1.0
        start = -1 if texture else len(lighting)
        if not texture:
            size = (int((high[0] - low[0]) // 16) + 1) * (int((high[1] - low[1]) // 16) + 1)
            for value in light:
                values = range(60, 60 + size) if value == "rising" else [value] * size
                lighting.extend(b"".join(bytes([part, part, part // 2]) for part in values))
        info = 4 * axis + texture
        faces.append(struct.pack("<HhihH4Bi", plane(normal, at), 0 if facing > 0 else 1, first, 4, info, *(tuple(styles) + (255,) * 4)[:4], start))

    A, B = ((-64, 0), (64, 128)), ((64, 0), (192, 128))
    face(0, -64, 1, (-64, 0), (64, 128))                               # A: 0 to 4
    face(1, -64, 1, *A)
    face(1, 64, -1, *A, light=("rising",))
    face(2, 0, 1, (-64, -64), (64, 64), styles=(0, 32), light=(100, 90))
    face(2, 128, -1, (-64, -64), (64, 64), styles=(0, 1), light=(200, 100))
    face(0, 192, -1, (-64, 0), (64, 128))                              # B: 5 to 10
    face(1, -64, 1, *B)
    face(1, 64, -1, *B)
    face(2, 0, 1, (64, -64), (192, 64))
    face(2, 128, -1, (64, -64), (192, 64), 1)
    face(0, 128, -1, (-64, 0), (64, 128), 2)
    face(0, 0, 1, (-16, 0), (16, 32))                                    # the door, 11, and a trigger, 12
    face(0, 0, 1, (-16, 0), (16, 32), 3)

    walls = [plane((1, 0, 0), -64), plane((-1, 0, 0), -192), plane((0, 1, 0), -64), plane((0, -1, 0), -64), plane((0, 0, 1), 0), plane((0, 0, -1), -128)]
    middle = plane((1, 0, 0), 64)
    nodes = [struct.pack("<3i6h2H", wall, n + 1, -1, *[0] * 6, 0, 0) for n, wall in enumerate(walls)] + [struct.pack("<3i6h2H", middle, -3, -2, *[0] * 6, 0, 0)]
    leaves = [(1, -1, 0, 0), (0, 0, 0, 5), (0, 1, 5, 6)]              # rock, A, B
    # 26 clusters, of which only two are somewhere. A row has four bytes, and two of them that are 0 are packed: a 0 and how many.
    vis = struct.pack("<i52i", 26, 212, 212, *[216, 216] * 25) + bytes([1, 0, 2, 2, 3, 0, 2, 2])
    things = """{ "classname" "worldspawn" "sky" "s_" } { "classname" "info_player_start" "origin" "0 0 24" "angle" "180" }
        { "classname" "info_player_start" "origin" "128 0 24" "targetname" "back" }
        { "classname" "light" "origin" "0 0 90" "style" "32" "spawnflags" "1" "targetname" "lamp" }
        { "classname" "func_door" "model" "*1" "origin" "-40 0 8" } { "classname" "trigger_once" "model" "*2" }"""
    axes = [((0, 1, 0, 0), (0, 0, -1, 0)), ((1, 0, 0, 0), (0, 0, -1, 0)), ((1, 0, 0, 0), (0, -1, 0, 0))]
    lumps = {
        "entities": things.encode(), "planes": b"".join(planes), "vertices": b"".join(struct.pack("<3f", *p) for p in points), "visibility": vis,
        "nodes": b"".join(nodes), "faces": b"".join(faces), "lighting": bytes(lighting),
        "texinfo": b"".join(struct.pack("<8f2i32si", *s, *t, what, 0, name.encode(), -1) for s, t in axes for name, what in texinfo),
        "leaves": b"".join(struct.pack("<i2h6h4H", contents, cluster, 0, *[0] * 6, first, count, 0, 0) for contents, cluster, first, count in leaves),
        "leaf_faces": struct.pack("<11H", *range(11)), "edges": b"".join(struct.pack("<2H", *edge) for edge in edges),
        "surf_edges": struct.pack(f"<{len(surf_edges)}i", *surf_edges),
        "models": b"".join(struct.pack("<9f3i", *box, 0, 0, 0, 0, first, count)
                           for box, first, count in (((-64, -64, 0, 192, 64, 128), 0, 11), ((0, -16, 0, 0, 16, 32), 11, 1), ((0, -16, 0, 0, 16, 32), 12, 1))),
    }
    head, body = b"IBSP" + struct.pack("<i", 38), b""
    for name in bsp.LUMPS:
        lump = lumps.get(name, b"")
        head += struct.pack("<2i", 8 + 8 * len(bsp.LUMPS) + len(body), len(lump))
        body += lump + bytes(-len(lump) % 4)

    def wal(name, colour):
        return struct.pack("<32s2I4I32s3i", name.encode(), 32, 16, 100, 0, 0, 0, b"", 0, 0, 0) + bytes([colour]) * 512

    from PIL import Image
    skies = {}
    for side, colour in SKY_COLOURS.items():
        skies[side] = io.BytesIO()
        Image.new("RGB", (8, 8), colour).save(skies[side], "TGA")
    palette = bytearray(768)
    palette[3:6], palette[6:9] = bytes([200, 100, 50]), bytes([0, 255, 0])
    files = {"maps/small.bsp": head + body, "textures/wall.wal": wal("wall", 1), "textures/glass.wal": wal("glass", 2), "pics/colormap.pcx": bytes(palette)}
    files.update({f"env/s_{side}.tga": sky.getvalue() for side, sky in skies.items()})
    data, table = b"", b""
    for name, content in files.items():
        table += struct.pack("<56s2i", name.encode(), 12 + len(data), len(content))
        data += content
    return b"PACK" + struct.pack("<2i", 12 + len(data), len(table)) + data + table


@pytest.fixture(scope="module")
def level(tmp_path_factory):
    path = tmp_path_factory.mktemp("level") / "small.pak"
    path.write_bytes(small_level())
    return bsp.Level(bsp.Pak(path), "small")


def test_where_things_are(level):
    eye, yaw = level.start()
    assert (eye.tolist(), yaw) == ([0, 0, 46], 180)                    # (not the start that has a name)
    assert [level.cluster(np.array(place)) for place in ((0, 0, 50), (100, 0, 50), (0, 0, 200), (-70, 0, 9))] == [0, 1, -1, -1]
    assert np.flatnonzero(level.clusters_seen(0)).tolist() == [0, 25] and np.flatnonzero(level.clusters_seen(1)).tolist() == [0, 1, 25]
    assert level.clusters_seen(-1).all()


def numbers(level, faces):
    """The faces' numbers in the file."""
    return sorted(np.argsort(level.place_of)[faces].tolist())


def test_what_is_seen_from_where(level):
    door = 11                                                          # (12, the trigger, never)
    assert numbers(level, level.visible(0)) == [0, 1, 2, 3, 4, door]
    assert numbers(level, level.visible(1)) == list(range(11)) + [door]
    assert numbers(level, level.visible(0, 1)) == list(range(11)) + [door]
    assert (np.diff(level.visible(1)) > 0).all()
    ((faces, clusters),) = level.things
    assert numbers(level, faces) == [door] and clusters.tolist() == [0]


def test_an_eye_near_water_looks_from_both_sides(level):
    """The leaves made into air above water, by their contents only: B is 16 units from A's edge."""
    def clusters(contents, place, other):
        class Leaves(bsp.Level):
            def __init__(self):
                self.leaves = np.zeros(2, bsp.LEAF)
                self.leaves["contents"], self.leaves["cluster"] = contents, (0, 1)

            def leaf(self, at):
                return 0 if at[2] >= 0 else 1
        return Leaves().eye_clusters(np.array((0, 0, place), float)) == other
    water = 32
    assert clusters((0, water), 5, [0, 1]) and clusters((0, water), 20, [0])
    assert clusters((0, water), -5, [1, 0]) and clusters((0, water), -20, [1])
    assert clusters((0, bsp.CONTENTS_SOLID), 5, [0])


def test_faces_lie_and_look_where_the_file_says(level):
    at = level.place_of
    for number, normal, kind in ((0, (1, 0, 0), bsp.LIT), (2, (0, -1, 0), bsp.LIT), (4, (0, 0, -1), bsp.LIT), (9, (0, 0, -1), bsp.SKY), (10, (-1, 0, 0), bsp.CLEAR)):
        face = at[number]
        points = level.points[level.starts[face]:level.starts[face] + level.counts[face]]
        assert level.normals[face].tolist() == list(normal) and level.kind[face] == kind
        assert np.allclose(points @ level.normals[face], level.dists[face])
        assert len(np.unique(points, axis=0)) == 4
    assert level.alpha[at[10]] == 0.33 and level.alpha[at[0]] == 1
    door = level.points[level.starts[at[11]]:level.starts[at[11]] + 4]
    assert door.min(axis=0).tolist() == [-40, -16, 8] and door.max(axis=0).tolist() == [-40, 16, 40] and level.dists[at[11]] == -40


def test_light_maps(level):
    """Each corner of a face is at the centre of its light map's corner texel; before it is the same texel again. The floor
    has the steady light alone, since the other one is off; the ceiling has two, more than white, and is as bright as can be in the
    light's own colour."""
    for number, value in ((0, 128), (3, 100), (8, 128), (4, 255)):
        face = level.place_of[number]
        corners = level.light_coords[level.starts[face]:level.starts[face] + 4] * bsp.PAGE
        low, high = corners.min(axis=0), corners.max(axis=0)
        assert (high - low).tolist() == [8, 8] and (low % 1).tolist() == [0.5, 0.5]
        x, y = (low - 1.5).astype(int)
        part = level.pages[level.page[face], y:y + 10, x:x + 10]
        assert np.abs(part - (value, value, value / 2)).max() <= 0.5
    assert (level.page >= 0).tolist() == (level.kind == bsp.LIT).tolist()


def test_a_light_map_is_the_right_way_round(level):
    face = level.place_of[2]
    x, y = (level.light_coords[level.starts[face]:level.starts[face] + 4].min(axis=0) * bsp.PAGE - 1.5).astype(int)
    rows = 60 + np.arange(81).reshape(9, 9)
    want = np.pad(rows, ((1, 0), (1, 0)), "edge")                     # the first column and row are there twice
    assert (level.pages[level.page[face], y:y + 10, x:x + 10, 0] == want).all()
    # The first texel is that of the lowest coordinates: x = -64 and, as t goes down, z = 128.
    corners = {tuple(point[[0, 2]].tolist()): (at * bsp.PAGE - 1.5 - (x, y)).round().tolist() for point, at in
               zip(level.points[level.starts[face]:], level.light_coords[level.starts[face]:level.starts[face] + 4])}
    assert corners == {(-64, 128): [0, 0], (64, 128): [8, 0], (64, 0): [8, 8], (-64, 0): [0, 8]}


def test_light_maps_do_not_overlap():
    rnd, packer, used = random.Random(6), bsp.Packer(), set()
    sizes = sorted(((rnd.randint(2, 18), rnd.randint(2, 18)) for _ in range(900)), key=lambda size: -size[1])
    for width, height in sizes:
        page, x, y = packer.place(width, height)
        assert x + width <= bsp.PAGE and y + height <= bsp.PAGE
        place = {(page, x + a, y + b) for a in range(width) for b in range(height)}
        assert not place & used
        used |= place
    assert packer.pages == 2


def drawn(level, eye, yaw, pitch=0.0, gamma=1.0):
    link, gl = new_gl()
    gl.raster.dither(False)
    view = walk.View(gl, level, gamma)
    view.projection = opengl.perspective(90, W / H, walk.NEAR)
    stats, _made = view.draw(eye, yaw, pitch)
    return np.array([(w >> 11, w >> 5 & 63, w & 31) for w in picture(link)]).reshape(H, W, 3), stats


def test_a_wall_with_its_light(level):
    """Texture times light map times two."""
    colours, stats = drawn(level, (-20, 0, 80), 180)
    assert (stats.calls, stats.drawn, stats.clipped) == (1, 1, 1)
    want = np.array([200 * 128, 100 * 128, 50 * 64]) * 2 / 255 ** 2 * (31, 63, 31)
    assert np.abs(colours[:20] - want).max() <= 1.1


def test_gamma_is_that_of_the_whole_picture(level):
    plain, bright = drawn(level, (-20, 0, 80), 180)[0], drawn(level, (-20, 0, 80), 180, gamma=1.7)[0]
    want = (np.array([200 * 128, 100 * 128, 50 * 64]) * 2 / 255 ** 2) ** (1 / 1.7) * (31, 63, 31)
    assert np.abs(bright[:20] - want).max() <= 1.6 and (bright[:20] > plain[:20] + 1).all()


def test_sky_and_glass(level):
    """From B up at the sky, and through the glass at the wall behind it."""
    colours, _stats = drawn(level, (100, 0, 60), 0, 80)
    assert (colours[H // 2 - 5:H // 2 + 5, W // 2 - 5:W // 2 + 5] == (0, 0, 31)).all()
    colours, _stats = drawn(level, (100, 0, 60), 0)
    wall = np.array([200 * 128, 100 * 128, 50 * 64]) * 2 / 255 ** 2
    want = (0.67 * wall + 0.33 * np.array([0, 1, 0])) * (31, 63, 31)
    assert np.abs(colours[H // 2, W // 2] - want).max() <= 1.6


def test_the_sky_has_no_seams_and_is_behind_everything(level):
    """Every way the eye looks from B, every pixel is drawn, and no wall lets the sky through."""
    for yaw in range(0, 360, 60):
        for pitch in (-60, 0, 60):
            colours, _stats = drawn(level, (100, 20, 40), yaw, pitch)
            assert colours.any(axis=2).all(), (yaw, pitch)
            for side, colour in SKY_COLOURS.items():                   # only the ceiling is open
                seen = (colours == np.rint(np.array(colour) / 255 * (31, 63, 31))).all(axis=2).any()
                assert not seen or side == "up" and pitch > -60, (yaw, pitch, side)


def test_each_side_of_the_sky_is_where_it_belongs(level):
    link, gl = new_gl()
    view = walk.View(gl, level)
    gl.load_matrix("projection", opengl.perspective(90, W / H, walk.NEAR))
    for side, yaw, pitch in (("rt", 0, 0), ("bk", 90, 0), ("lf", 180, 0), ("ft", 270, 0), ("up", 0, 90), ("dn", 0, -90)):
        gl.load_matrix("modelview", walk.view_matrix(np.array([5.0, 6, 7]), yaw, pitch))
        gl.clear((0.5, 0.5, 0.5))
        view._draw_sky(np.array([5.0, 6, 7]))
        gl.flush()
        assert set(picture(link)) == {opengl.rgb(*SKY_COLOURS[side])}, side


# ---- flying --------------------------------------------------------------------------
class ScreenLink(ModelLink):
    """The model with what the live program also needs: a screen. FRAMES counts on at every third read, and what is on the screen then changes."""

    def __init__(self):
        super().__init__()
        self.reads = self.wanted = self.clashes = 0
        self.on_screen, self.drawn_into = [], []

    def write(self, addr, value):
        super().write(addr, value)
        if addr == raster.RAST_DST_BASE:
            self.drawn_into.append(value)
            self.clashes += bool(self.on_screen) and value == self.on_screen[-1]
        if addr == gfx.FB_BASE:
            self.wanted = value

    def read(self, addr):
        if addr != walk.FRAMES:
            return super().read(addr)
        self.reads += 1
        if self.reads % 3 == 0:
            self.on_screen.append(self.wanted)
        return self.reads // 3

    def read_many(self, addrs):
        return [self.read(addr) for addr in addrs]

    def flush(self):
        pass


@pytest.mark.parametrize("slow", [False, True])
def test_a_frame_is_drawn_where_nobody_looks_and_then_shown(level, monkeypatch, slow):
    """Whether or not it takes longer than a refresh of the screen."""
    monkeypatch.setattr(walk, "REFRESH_MS", 0 if slow else 1e9)
    monkeypatch.setattr(walk, "W", 64)
    monkeypatch.setattr(walk, "H", 48)
    link = ScreenLink()
    size = walk.W * walk.H
    view = walk.View(opengl.GL(link, 0, walk.W, walk.H, textures=walk.Pages.COUNT * size, fmt="indexed"), level)
    pages = walk.Pages(view)
    link.drawn_into.clear()
    for n in range(8):
        timing = pages.frame(np.array([180.0, 0, 60]), 70 * n, 0)
        assert link.wanted == link.drawn_into[-1] == pages.page * size
        assert slow or link.on_screen[-1] == link.wanted                  # a quick one is waited for
        assert timing.triangles > 0 and timing.pixels >= size
        assert abs(timing.total - sum(timing[:5])) < 0.01                 # the parts are all of it
    assert len(link.drawn_into) == 8 and len(set(link.drawn_into)) == 3 and link.clashes == 0
    if slow:
        assert link.reads < 8 * 3                                         # and a slow one is not
    assert all(any(link.mem_read(base * size, size)) for base in range(3))


def test_in_a_wall_the_view_is_what_it_was_before(level):
    view = walk.View(new_gl()[1], level)
    inside = view.faces(np.array([0.0, 0, 60]))
    assert view.level.cluster(np.array([0.0, 0, -5000])) == -1
    assert view.clusters == view.level.eye_clusters(np.array([0.0, 0, 60])) != [-1]
    seen = view.level.visible(*view.clusters)
    view.faces(np.array([0.0, 0, -5000]))
    assert view.level.visible(*view.clusters) is seen and len(inside)


def test_flying():
    flyer = walk.Flyer((0, 0, 0), 90)
    flyer.move(1, forward=1)
    assert np.allclose(flyer.eye, (0, flyer.SPEED, 0))                    # yaw 90 looks along y
    flyer.move(1, right=1)
    assert np.allclose(flyer.eye, (flyer.SPEED, flyer.SPEED, 0))
    flyer.move(0.5, up=-1, fast=True)
    assert np.allclose(flyer.eye, (flyer.SPEED, flyer.SPEED, -1.5 * flyer.SPEED))
    flyer = walk.Flyer((0, 0, 0), 350)
    flyer.turn(20, 200)
    assert (flyer.yaw, flyer.pitch) == (10, 89)
    flyer.move(1, forward=1, right=1)
    assert np.isclose(np.linalg.norm(flyer.eye), flyer.SPEED)             # two keys are not faster than one
    assert flyer.eye[2] > 0
