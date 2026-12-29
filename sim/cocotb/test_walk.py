"""bsp.py and walk.py on the reference model: a level of two rooms that is made here, read and drawn. (No data of the game: it
does not belong in this repository.) The interface they draw through has tests of its own: test_gpu.py."""

import dataclasses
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
import gpu  # noqa: E402
import raster  # noqa: E402
import walk  # noqa: E402
from corridor import ModelLink  # noqa: E402

W, H = 64, 48


def new_device(**more):
    link = ModelLink()
    return link, gpu.Device(link, W, H, fmt="indexed", **more)


def picture(link):
    return link.mem_read(0, W * H)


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
    link, device = new_device()
    view = walk.View(device, level, gamma)
    for name in ("solid", "glass", "behind"):
        setattr(view, name, device.create_pipeline(**{**dataclasses.asdict(getattr(view, name).desc), "dither": False}))
    view.projection = gpu.perspective(90, W / H, walk.NEAR)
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


def test_what_is_clear_is_drawn_from_far_to_near(level, monkeypatch):
    view = walk.View(new_device()[1], level)
    monkeypatch.setattr(level, "kind", np.where(level.kind == bsp.LIT, bsp.CLEAR, level.kind))
    drawn_ones = []
    monkeypatch.setattr(view, "_draw", lambda _frame, faces, faded=False: drawn_ones.append((faces, faded)))
    eye = np.array([100.0, 10, 60])
    view.draw(eye, 0)
    faces, faded = drawn_ones[-1]
    away = np.linalg.norm(level.middles[faces] - eye, axis=1)
    assert faded and len(faces) > 4 and (np.diff(away) <= 0).all() and away[0] > away[-1]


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
    link, device = new_device()
    view = walk.View(device, level)
    view.projection = gpu.perspective(90, W / H, walk.NEAR)
    for side, yaw, pitch in (("rt", 0, 0), ("bk", 90, 0), ("lf", 180, 0), ("ft", 270, 0), ("up", 0, 90), ("dn", 0, -90)):
        frame = device.begin_pass(clear_color=(0.5, 0.5, 0.5), clear_depth=1.0)
        view._draw_sky(frame, walk.view_matrix(np.array([5.0, 6, 7]), yaw, pitch))
        frame.end()
        assert set(picture(link)) == {gpu.rgb(*SKY_COLOURS[side])}, side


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
        if addr != gpu.FRAMES:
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
    monkeypatch.setattr(gpu, "REFRESH_MS", 0 if slow else 1e9)
    monkeypatch.setattr(walk, "W", 64)
    monkeypatch.setattr(walk, "H", 48)
    link = ScreenLink()
    size = walk.W * walk.H
    view = walk.View(gpu.Device(link, walk.W, walk.H, pages=walk.PAGES, fmt="indexed"), level)
    link.drawn_into.clear()
    for n in range(8):
        page = view.device.page
        timing = walk.timed_frame(view, np.array([180.0, 0, 60]), 70 * n, 0)
        assert link.wanted == link.drawn_into[-1] == page * size
        assert slow or link.on_screen[-1] == link.wanted                  # a quick one is waited for
        assert timing.triangles > 0 and timing.pixels >= size
        assert abs(timing.total - sum(timing[:5])) < 0.01                 # the parts are all of it
    assert len(link.drawn_into) == 8 and len(set(link.drawn_into)) == 3 and link.clashes == 0
    if slow:
        assert link.reads < 8 * 3                                         # and a slow one is not
    assert all(any(link.mem_read(base * size, size)) for base in range(3))


def test_in_a_wall_the_view_is_what_it_was_before(level):
    view = walk.View(new_device()[1], level)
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
