"""bsp.py and walk.py on the reference model: a level of two rooms that is made here, read and drawn. (No data of the game: it
does not belong in this repository.) The interface they draw through has tests of its own: test_gpu.py."""

import dataclasses
import io
import random
import struct
import sys
import types
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "sw" / "host"))

import actors  # noqa: E402
import alive  # noqa: E402
import bsp  # noqa: E402
import gfx  # noqa: E402
import gpu  # noqa: E402
import pad  # noqa: E402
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


def small_level(door="-40 0 8", angle="90", lip="8", glass=bsp.SURF_TRANS33, more="", animated=False, others=()):
    """A .pak with a level of two rooms side by side, open to each other: A, x from -64 to 64, and B, from 64 to 192. Both are 128
    wide and high. B has sky for a ceiling and glass across it. From A only A is seen (so the file says), from B both. In A there is a door, whose place is
    given by its origin, and a trigger; and a light that is switched off lights A's floor. `glass`: what that surface is; `more` things; `animated`:
    the walls show the glass's picture in turn with their own; `others`: more files."""
    planes, points, edges, surf_edges, faces, lighting = [], [], [(0, 0)], [], [], bytearray()
    texinfo = [("wall", 0), ("sky", bsp.SURF_SKY | bsp.SURF_NODRAW), ("glass", glass), ("hidden", bsp.SURF_NODRAW)]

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
    leaves = [(1, -1, 0, 0, 0, 1), (0, 0, 0, 5, 0, 0), (0, 1, 5, 6, 0, 0), (1, -1, 0, 0, 1, 1), (1, -1, 0, 0, 2, 1)]     # rock, A, B, and what the door and the trigger are
    # 26 clusters, of which only two are somewhere. A row has four bytes, and two of them that are 0 are packed: a 0 and how many.
    vis = struct.pack("<i52i", 26, 212, 212, *[216, 216] * 25) + bytes([1, 0, 2, 2, 3, 0, 2, 2])
    things = """{ "classname" "worldspawn" "sky" "s_" } { "classname" "info_player_start" "origin" "0 0 24" "angle" "180" }
        { "classname" "info_player_start" "origin" "128 0 24" "targetname" "back" }
        { "classname" "light" "origin" "0 0 90" "style" "32" "spawnflags" "1" "targetname" "lamp" }
        { "classname" "func_door" "angle" "ANGLE" "lip" "LIP" "model" "*1" "origin" "DOOR" } { "classname" "trigger_once" "model" "*2" } MORE""".replace("MORE", more).replace("DOOR", door).replace("ANGLE", angle).replace("LIP", lip)
    # Brushes: the rock under the floor, the door (8 thick, 32 wide and high), and the trigger.
    brushes, sides = [], []
    for low, high in (((-64, -64, -40), (192, 64, 0)), ((-8, -16, 0), (0, 16, 32)), ((-8, -16, 0), (0, 16, 32))):
        brushes.append((len(sides), 6, 1))
        sides += [plane([sign * (n == axis) for n in range(3)], high[axis] if sign > 0 else -low[axis]) for axis in range(3) for sign in (1, -1)]
    axes = [((0, 1, 0, 0), (0, 0, -1, 0)), ((1, 0, 0, 0), (0, 0, -1, 0)), ((1, 0, 0, 0), (0, -1, 0, 0))]
    lumps = {
        "entities": things.encode(), "planes": b"".join(planes), "vertices": b"".join(struct.pack("<3f", *p) for p in points), "visibility": vis,
        "nodes": b"".join(nodes), "faces": b"".join(faces), "lighting": bytes(lighting),
        "texinfo": b"".join(struct.pack("<8f2i32si", *s, *t, what, 0, name.encode(), {0: 4 * n + 2, 2: 4 * n}.get(k, -1) if animated else -1)
                            for n, (s, t) in enumerate(axes) for k, (name, what) in enumerate(texinfo)),
        "leaves": b"".join(struct.pack("<i2h6h4H", contents, cluster, 0, *[0] * 6, *rest) for contents, cluster, *rest in leaves),
        "leaf_brushes": struct.pack("<3H", 0, 1, 2), "brushes": b"".join(struct.pack("<3i", *brush) for brush in brushes),
        "brush_sides": b"".join(struct.pack("<Hh", side, 0) for side in sides),
        "leaf_faces": struct.pack("<11H", *range(11)), "edges": b"".join(struct.pack("<2H", *edge) for edge in edges),
        "surf_edges": struct.pack(f"<{len(surf_edges)}i", *surf_edges),
        "models": b"".join(struct.pack("<9f3i", *box, 0, 0, 0, head, first, count)
                           for box, head, first, count in (((-64, -64, 0, 192, 64, 128), 0, 0, 11), ((-9, -17, -1, 1, 17, 33), -4, 11, 1), ((-9, -17, -1, 1, 17, 33), -5, 12, 1))),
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
    files.update(others)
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
    (thing,) = level.things
    assert numbers(level, thing.faces) == [door] and thing.places.tolist() == [0]
    assert np.allclose(thing.travel, (0, 24, 0))                       # it is 32 wide, less a lip of 8


def test_a_door_is_seen_from_where_it_goes(tmp_path):
    """It stands in A, and opens into B."""
    (tmp_path / "other.pak").write_bytes(small_level("50 0 8", "0", "-40"))
    assert bsp.Level(bsp.Pak(tmp_path / "other.pak"), "small").things[0].places.tolist() == [0, 1]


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


def test_the_sky_is_drawn_only_where_it_shows(level):
    """The same picture as with all of it, for a fraction of the pixels; and nothing of it when none is in view."""
    rnd = random.Random(6)
    part = nothing = 0
    for _n in range(10):
        eye, yaw, pitch = (rnd.uniform(70, 185), rnd.uniform(-55, 55), rnd.uniform(10, 118)), rnd.uniform(0, 360), rnd.uniform(-50, 80)
        pictures, pixels = [], []
        for everywhere in (True, False):
            link, device = new_device()
            view = walk.View(device, level)
            view.projection = gpu.perspective(90, W / H, walk.NEAR)
            seen = view._sky_seen
            if everywhere:
                view._sky_seen = lambda faces, transform: (0, 0, W, H)
            device.raster.clear_stats()
            view.draw(np.array(eye), yaw, pitch)
            pixels.append(device.raster.stats()["pixels"])
            pictures.append(picture(link))
        assert pictures[0] == pictures[1] and pixels[1] <= pixels[0]
        faces = view.faces(np.array(eye))
        where = seen(faces[level.kind[faces] == bsp.SKY], view.projection @ walk.view_matrix(np.array(eye), yaw, pitch))
        nothing += where is None
        part += where is not None and pixels[1] < pixels[0] - 100
    assert part > 1 and nothing > 1


def test_each_side_of_the_sky_is_where_it_belongs(level):
    link, device = new_device()
    view = walk.View(device, level)
    view.projection = gpu.perspective(90, W / H, walk.NEAR)
    for side, yaw, pitch in (("rt", 0, 0), ("bk", 90, 0), ("lf", 180, 0), ("ft", 270, 0), ("up", 0, 90), ("dn", 0, -90)):
        frame = device.begin_pass(clear_color=(0.5, 0.5, 0.5), clear_depth=1.0)
        view._draw_sky(frame, walk.view_matrix(np.array([5.0, 6, 7]), yaw, pitch))
        frame.end()
        assert set(picture(link)) == {gpu.rgb(*SKY_COLOURS[side])}, side


# ---- what moves, and flying --------------------------------------------------------------------------
class ScreenLink(ModelLink):
    """The model with what the live program also needs: a screen. FRAMES counts on at every third read, and what is on the screen then changes;
    and with `slow` also during each frame, before it is shown."""

    def __init__(self):
        super().__init__()
        self.reads = self.looks = self.wanted = self.clashes = 0
        self.slow = False
        self.on_screen, self.drawn_into = [], []

    def write(self, addr, value):
        super().write(addr, value)
        if addr == raster.RAST_DST_BASE:
            self.drawn_into.append(value)
            self.clashes += bool(self.on_screen) and value == self.on_screen[-1]
        if addr == gfx.FB_BASE:
            if self.slow:
                self.reads += 3
                self.on_screen.append(self.wanted)
            self.wanted = value

    def read(self, addr):
        if addr != gpu.FRAMES:
            return super().read(addr)
        self.looks += 1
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
    monkeypatch.setattr(gpu, "REFRESH_MS", 1e9)
    monkeypatch.setattr(walk, "W", 64)
    monkeypatch.setattr(walk, "H", 48)
    link = ScreenLink()
    size = walk.W * walk.H
    view = walk.View(gpu.Device(link, walk.W, walk.H, pages=walk.PAGES, fmt="indexed"), level)
    link.drawn_into.clear()
    link.slow, link.looks = slow, 0
    for n in range(8):
        page = view.device.page
        given, present = [], view.device.present
        monkeypatch.setattr(view.device, "present", lambda began: given.append(present(began)) or given[-1])
        timing = walk.timed_frame(view, np.array([180.0, 0, 60]), 70 * n, 0).timing
        monkeypatch.setattr(view.device, "present", present)
        assert abs(timing.lit - given[0].refresh - (35 + 240) * 0.032 / 1000) < 1e-6        # 35 lines before the picture, and half of it
        assert link.wanted == link.drawn_into[-1] == page * size
        assert slow or link.on_screen[-1] == link.wanted                  # a quick one is waited for
        assert timing.triangles > 0 and timing.pixels >= size
        assert abs(timing.total - sum(timing[:5])) < 0.01                 # the parts are all of it
    assert len(link.drawn_into) == 8 and len(set(link.drawn_into)) == 3 and link.clashes == 0
    if slow:
        assert link.looks < 8 * 2                                         # and a slow one is not
    assert all(any(link.mem_read(base * size, size)) for base in range(3))


def test_in_a_wall_the_view_is_what_it_was_before(level):
    view = walk.View(new_device()[1], level)
    inside = view.faces(np.array([0.0, 0, 60]))
    assert view.level.cluster(np.array([0.0, 0, -5000])) == -1
    assert view.clusters == view.level.eye_clusters(np.array([0.0, 0, 60])) != [-1]
    seen = view.level.visible(*view.clusters)
    view.faces(np.array([0.0, 0, -5000]))
    assert view.level.visible(*view.clusters) is seen and len(inside)


@pytest.mark.parametrize("kind", [bsp.LIT, bsp.CLEAR])
def test_a_door_is_drawn_where_it_is_now(tmp_path, level, kind):
    """The same picture as of a level whose door is there from the start; and none when it is gone."""
    (tmp_path / "other.pak").write_bytes(small_level("-20 10 28"))
    pictures = []
    for one, offset in ((bsp.Level(bsp.Pak(tmp_path / "other.pak"), "small"), None), (level, (20, 10, 20)), (level, None), (level, "gone")):
        faces = one.things[0].faces
        was = one.kind[faces].copy(), one.alpha[faces].copy(), one.texture[faces].copy()
        one.texture[faces] = one.texture_names.index("glass")                      # another colour than the wall behind it
        one.kind[faces], one.alpha[faces] = kind, 0.66 if kind == bsp.CLEAR else 1
        link, device = new_device()
        view = walk.View(device, one)
        view.projection = gpu.perspective(90, W / H, walk.NEAR)
        solids = walk.Solids(one)
        if offset == "gone":
            solids.remove(0)
        elif offset:
            solids.place(0, offset)
        view.follow(solids)
        view.draw(np.array([20.0, 0, 40]), 180)
        pictures.append(picture(link))
        one.kind[faces], one.alpha[faces], one.texture[faces] = was
    assert pictures[0] == pictures[1] != pictures[2] != pictures[3] != pictures[0]


def test_a_door_that_moved_past_the_eye_turns_its_back(level):
    """Which side of a face the eye is on is that of where it is now."""
    view, solids = walk.View(new_device()[1], level), walk.Solids(level)
    eye, door = np.array([-30.0, 0, 40]), level.things[0].faces[0]
    assert door in view.faces(eye)
    solids.place(0, (20, 0, 0))
    view.follow(solids)
    assert door not in view.faces(eye)


def test_brushes_of_the_level_and_its_things(level):
    solids = walk.Solids(level)
    assert solids.there.tolist() == [True, True, False] and solids.owner.tolist() == [-1, 0, -1]          # what only triggers is not in the way
    assert solids.low[1].tolist() == [-48, -16, 8] and solids.high[1].tolist() == [-40, 16, 40]           # the door, at its origin
    assert solids.low[0].tolist() == [-64, -64, -40]
    assert np.allclose(bsp.travel({"classname": "func_door", "angle": "90", "lip": "4"}, np.zeros(3), np.array([8.0, 32, 32])), (0, 28, 0))
    assert np.allclose(bsp.travel({"classname": "func_door", "angle": "-2"}, np.zeros(3), np.array([8.0, 32, 30])), (0, 0, -22))
    assert not bsp.travel({"classname": "func_wall", "angle": "90"}, np.zeros(3), np.array([8.0, 32, 32])).any()


class ClockLink(ScreenLink):
    """A screen with a clock of its own, in seconds, of which each read of FRAMES takes a quarter of a millisecond; and what is on it and what will be next."""

    def __init__(self, period):
        super().__init__()
        self.now, self.period, self.shown = 0.0, period, [(0.0, 0)]
        self.there, self.back = 0.000125, 0.000125            # how long a read takes to the FPGA, and its answer

    def refresh(self, moment):
        return int((moment + 7) / self.period)

    def write(self, addr, value):
        super().write(addr, value)
        if addr == gfx.FB_BASE:
            self.shown.append((self.now, value))

    def read(self, addr):
        if addr != gpu.FRAMES:
            return super().read(addr)
        self.now += self.there
        answer = self.refresh(self.now)
        self.now += self.back
        return answer

    def taken(self):
        """The pictures that are on the screen or will be at the next refresh."""
        before = [base for when, base in self.shown if self.refresh(when) < self.refresh(self.now)]
        return {before[-1] if before else 0, self.shown[-1][1]}


@pytest.fixture
def clocked(monkeypatch):
    link = ClockLink(gpu.REFRESH_MS / 1000)
    monkeypatch.setattr(gpu, "time", types.SimpleNamespace(perf_counter=lambda: link.now))
    return link, gpu.Device(link, 16, 16, pages=3, fmt="indexed")


@pytest.mark.parametrize("busy, frames", [(5, 60), (14, 60), (16.3, 59), (25, 38), (40, 24)])
def test_pictures_get_on_the_screen_in_time(clocked, busy, frames):
    """Frames of which each takes `busy` ms, beginning half a millisecond after the last: `refresh` is when the one with the picture begins; and how many there are in 60 refreshes."""
    link, device = clocked
    device.present()
    start, count = link.now, 0
    while link.now < start + 60 * link.period:
        link.now += 0.0005
        began = link.now
        link.now += busy / 1000
        shown = link.now
        done = device.present(began)
        assert abs(done.refresh - ((link.refresh(shown) + 1) * link.period - 7)) < 0.0005
        if link.refresh(shown) == link.refresh(began):
            assert done.ended >= done.refresh - 0.0005                    # in time: waits for its refresh
        else:
            assert done.ended - shown < 0.0006                            # too late: does not wait
        assert device.page * 256 not in link.taken()
        count += 1
    assert abs(count - frames) <= 2


@pytest.mark.parametrize("busy", np.arange(14.6, 17.4, 0.2).round(1).tolist())
def test_a_frame_that_just_misses_does_not_wait(clocked, busy):
    """Answers that are on their way for most of a millisecond, as the FT232H's are: when a refresh began is then known less well than whether one did."""
    link, device = clocked
    link.there, link.back = 0.0001, 0.0009
    device.present()
    for _ in range(100):
        link.now += 0.0002
        began = link.now
        link.now += busy / 1000
        shown = link.now
        done = device.present(began)
        if link.refresh(shown) > link.refresh(began):
            assert done.ended - shown < 0.0015
        assert device.page * 256 not in link.taken()


def test_after_a_pause_a_quick_frame_waits(clocked):
    """The refreshes of a pause between two frames are not taken for one during the frame."""
    link, device = clocked
    device.present()
    for n in range(50):
        link.now += 0.04 + n / 3000
        began = link.now
        link.now += 0.003
        shown = link.now
        done = device.present(began)
        if link.refresh(began + 0.001) == link.refresh(shown + 0.001) == link.refresh(began - 0.001):
            assert done.ended >= (link.refresh(shown) + 1) * link.period - 7


def test_nothing_is_drawn_where_somebody_looks(clocked):
    """Whatever frames take."""
    link, device = clocked
    rnd = random.Random(4)
    for _ in range(600):
        began = link.now
        link.now += rnd.choice([1, 8, 15, 17, 20, 50]) * rnd.uniform(0.8, 1.2) / 1000
        device.present(began)
        assert device.page * 256 not in link.taken()


class QueueLink(ClockLink):
    """And an FPGA that draws what it was sent while the PC goes on: work() is what a frame's commands take, and all behind them waits. Everything is noted, by the clock.
    Its clock runs `fast` ms a second faster than the PC's."""

    def __init__(self, period, fast=0.0):
        super().__init__(period / (1 + fast / 1000))
        self.free, self.clocks, self.sent, self.begun = 0.0, 0, 0, []         # begun: when the drawing of each page began, and which

    def sleep(self, seconds):
        assert seconds > 0
        self.now += seconds

    def work(self, page, sending, busy, rest):
        """The PC sends for so long, in ms; the FPGA is busy for `busy` from the first word on, and done `rest` later."""
        begins = max(self.now, self.free)
        self.begun.append((begins, page))
        self.free = max(begins + (busy + rest) / 1000, self.now + sending / 1000)
        self.clocks = round(busy / 1000 * raster.CLOCK_HZ)
        self.now += sending / 1000

    def write(self, addr, value):
        ModelLink.write(self, addr, value)
        if addr == gfx.FB_BASE:
            self.shown.append((max(self.now, self.free), value))

    def _answers(self, addrs):
        at = max(self.now + self.there, self.free)
        return at + self.back, [self.refresh(at) if addr == gpu.FRAMES else self.clocks if addr == raster.RAST_COUNTERS + 4 * raster.COUNTERS.index("clocks") else 0 for addr in addrs]

    def read_many(self, addrs):
        self.now, values = self._answers(addrs)
        return values

    def read(self, addr):
        return self.read_many([addr])[0] if addr == gpu.FRAMES else ModelLink.read(self, addr)

    def ask(self, addrs):
        there, values = self._answers(addrs)

        def answer():
            self.now = max(self.now, there)
            return values
        return answer

    def on_screen(self, count):
        """What is on the screen in each refresh."""
        when = [self.refresh(moment) for moment, _page in self.shown]
        return [self.shown[np.searchsorted(when, n) - 1] for n in range(when[0] + 1, count)]


def queued(monkeypatch, fast=0.0, pages=3):
    link = QueueLink(gpu.REFRESH_MS / 1000, fast)
    monkeypatch.setattr(gpu, "time", types.SimpleNamespace(perf_counter=lambda: link.now, sleep=link.sleep))
    link.there, link.back = 0.0001, 0.0009
    return link, gpu.Device(link, 16, 16, pages=pages, fmt="indexed")


def a_frame(link, device, prepare, sending, busy, rest=None):
    """Returns when it began, and its Presented."""
    link.now += 0.0002
    began = link.now
    link.now += prepare / 1000
    device._first_word = link.now
    link.sent += 1000 * sending
    link.work(256 * device.page, sending, busy, gpu.IDLE_MS + gpu.IDLE_MS_KB * sending if rest is None else rest)
    return began, device.present(began)


def nothing_was_seen_being_drawn(link):
    """No page is drawn into from the refresh that puts it on the screen until the one that takes it off."""
    shown = link.shown[1:]
    for (moment, page), (gone, _next) in zip(shown, shown[1:]):
        first, last = (link.refresh(moment) + 1) * link.period - 7, (link.refresh(gone) + 1) * link.period - 7
        if last > first:
            assert not [begins for begins, into in link.begun if into == page and moment < begins < last], (moment, gone, page)


def said_when(link, done, shown):
    """How many of the pictures were on the screen when present() said. The others: a refresh began between the picture and the look at FRAMES, and it says one too late."""
    off = np.array([each.refresh - ((link.refresh(moment) + 1) * link.period - 7) for each, (moment, _page) in zip(done, shown)])
    right = np.abs(off) < 0.0015
    assert np.all(right | (np.abs(off - link.period) < 0.0015))
    return right.mean()


@pytest.mark.parametrize("fast", [0.0, 0.1, -0.1])
@pytest.mark.parametrize("prepare, sending, busy, fps", [(3, 3, 6, 59.5), (6, 8, 10, 59.5), (5, 7, 13, 59.5), (6.5, 8, 15, 59.5), (8, 12, 10, 50), (4, 6, 22, 43)])
def test_frames_that_begin_early(monkeypatch, prepare, sending, busy, fps, fast):
    """Frames that take longer than a refresh, but of which neither the PC's part nor the FPGA's does, are there for each refresh; every picture is seen; and light ones begin with a refresh as ever."""
    link, device = queued(monkeypatch, fast)
    device.present()
    frames, start = [], link.now
    while link.now < start + 20:
        frames.append(a_frame(link, device, prepare, sending, busy))
    device.finish()
    assert abs(len(frames) / 20 - fps) < 1
    nothing_was_seen_being_drawn(link)
    refreshes = [link.refresh(moment) for moment, _page in link.shown[2:]]
    assert (np.diff(refreshes) > 0).mean() > 0.995                              # no picture takes the place of one that nobody has seen
    done = [each for _began, each in frames]
    assert all(each.counters["clocks"] == round(busy / 1000 * raster.CLOCK_HZ) for each in done)
    assert all(abs(each.drawn - moment) < 0.0015 for each, (moment, _page) in zip(done[5:], link.shown[2:][5:]))
    assert said_when(link, done[5:], link.shown[2:][5:]) > 0.98
    waited = np.mean([each.waited for each in done[5:]])
    assert waited == 1 if prepare + busy < 12 else waited < 0.05
    # The lag, from the beginning of a frame to the refresh with it: no more than what it takes, and SPARE_MS, and what comes of the link.
    if fps == 59.5:
        lag = [1000 * (each.refresh - began) for began, each in frames[5:]]
        assert np.median(lag) < max(gpu.REFRESH_MS, prepare + busy + 1.2 + gpu.SPARE_MS) + 1


def test_one_slow_frame_does_not_hold_up_the_next(monkeypatch):
    """The first one after loading, or one in which somebody else had the processor, says nothing about those that come."""
    link, device = queued(monkeypatch)
    device.present()
    for n in range(200):
        slow = n in (0, 100)
        _began, done = a_frame(link, device, 6, 160 if slow else 8, 10)
        assert done.ended - done.sent < 0.017 and slow or done.ended - _began < 0.034, n


def test_frames_that_are_not_all_alike(monkeypatch):
    """Every tenth takes 1.5 ms more of the PC and 1 ms more of the FPGA, as when light maps change: they are in time all the same."""
    link, device = queued(monkeypatch, 0.05)
    device.present()
    for n in range(1200):
        more = n % 10 == 9
        a_frame(link, device, 6 + 1.5 * more, 7, 9 + more)
    device.finish()
    stood = np.diff([link.refresh(moment) for moment, _page in link.shown[2:]])
    assert (stood > 1).mean() < 0.01


@pytest.mark.parametrize("pages", [3, 2])
def test_frames_of_any_length(monkeypatch, pages):
    """Whatever comes: nothing is drawn where somebody looks, a picture that nobody waited for is seen, and what was when is what present() says. With two pages each frame waits."""
    for seed in range(6):
        link, device = queued(monkeypatch, 0.05 * (seed - 3), pages)
        rnd, frames = random.Random(seed), []
        device.present()
        work = [5, 6, 9]
        for n in range(1500):
            if rnd.random() < 0.06:
                work = [rnd.uniform(1, 9), rnd.uniform(1, 12), rnd.uniform(1, 25)]
            if rnd.random() < 0.01:
                link.now += rnd.uniform(0, 0.3)                                 # (somebody else had the processor)
            frames.append(a_frame(link, device, *(part * rnd.uniform(0.8, 1.2) for part in work), rnd.uniform(0.3, 2.5)))
        device.finish()
        nothing_was_seen_being_drawn(link)
        assert said_when(link, [each for _began, each in frames], link.shown[2:]) > 0.98
        stood = np.diff([link.refresh(moment) for moment, _page in link.shown[2:]])
        assert all(each.waited for (_began, each), refreshes in zip(frames, stood) if refreshes < 1)
        late = [each.drawn - moment for (_began, each), (moment, _page) in zip(frames, link.shown[2:])]
        assert np.abs(np.percentile(late, (1, 99))).max() < 0.004              # (`rest` is up to 1.5 ms off, for each of the frames that follow each other)
        waited = np.mean([each.waited for _began, each in frames])
        assert waited == 1 if pages == 2 else 0.1 < waited < 0.9


def test_the_parts_of_a_frame_are_all_of_it(monkeypatch):
    """Also of one that was held back, or that nobody waited for."""
    link, device = queued(monkeypatch)
    device.present()
    for _ in range(300):
        began, done = a_frame(link, device, 4, 6, 22)
        frame = walk.Frame(began, 0.001, types.SimpleNamespace(prepare=0.003, triangles=5, words=100), done)
        assert frame.known == done.waited
        if done.held and not done.waited:
            break
    device.finish()
    timing = frame.timing
    assert done.held > 0 and not done.waited
    assert abs(timing.total - sum(timing[:5])) < 1e-6 and timing.send < 6.1 and abs(timing.fpga - 22) < 0.01
    assert min(timing[:5]) > -1e-9 and timing.draw == 0 and timing.wait >= 1000 * done.held


class LateLink(ScreenLink):
    """Over which every frame begins while the one before is drawn (with a REFRESH_MS of next to nothing)."""

    def ask(self, addrs):
        return lambda: self.read_many(addrs)


def test_a_window_and_a_ride_with_frames_on_their_way(level, gamepad, monkeypatch, tmp_path, capsys):
    """What the FPGA counted of the last frame comes later: the window tells of those before, the ride waits for it."""
    pygame = pytest.importorskip("pygame")
    monkeypatch.setenv("SDL_VIDEODRIVER", "dummy")
    monkeypatch.setattr(gpu, "REFRESH_MS", 0.01)
    view = walk.View(gpu.Device(LateLink(), 64, 48, pages=walk.PAGES, fmt="indexed"), level)
    frames, reports, was, report = [], [], walk.timed_frame, walk.report

    def timed_frame(*args):
        frames.append(was(*args))
        if len(frames) == 25:
            pygame.event.post(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_ESCAPE))
        return frames[-1]

    def reported(timings, name, looks=()):
        reports.append((len(timings), len(looks)))
        return report(timings, name, looks)

    monkeypatch.setattr(walk, "timed_frame", timed_frame)
    monkeypatch.setattr(walk, "report", reported)
    walk.visit(view, walk.Visit(view, (0, 0, 46.5), 180), str(tmp_path / "way.txt"))
    assert reports == [(9, 9), (19, 19)] and not frames[-1].known
    walk.ride(view, walk.Route.load(tmp_path / "way.txt"))
    assert "frames in" in capsys.readouterr().out and all(frame.known for frame in frames)


def test_a_window_with_keys(level, gamepad, monkeypatch, tmp_path, capsys):
    """Walk, fly, print the place, end: with keys from here and a window that nobody sees; the way is kept. (`gamepad`: none, whatever is plugged in here.)"""
    pygame = pytest.importorskip("pygame")
    monkeypatch.setenv("SDL_VIDEODRIVER", "dummy")
    monkeypatch.setattr(walk, "W", 64)
    monkeypatch.setattr(walk, "H", 48)
    view = walk.View(gpu.Device(ScreenLink(), 64, 48, pages=walk.PAGES, fmt="indexed"), level)
    somebody = walk.Visit(view, (0, 0, 46.5), 180)
    presses = {2: [pygame.K_n], 4: [pygame.K_n, pygame.K_f], 6: [pygame.K_p], 12: [pygame.K_ESCAPE]}
    flying, flashes, frames, was = [], [], [], walk.timed_frame

    def timed_frame(view, eye, yaw, pitch, flash=False):
        flying.append(somebody.flying)
        flashes.append(flash)
        frames.append(eye)
        for key in presses.get(len(frames), ()):
            pygame.event.post(pygame.event.Event(pygame.KEYDOWN, key=key))
        return was(view, eye, yaw, pitch, flash)

    monkeypatch.setattr(walk, "timed_frame", timed_frame)
    walk.visit(view, somebody, str(tmp_path / "way.txt"), flash=True)
    assert flying == [False] * 2 + [True] * 2 + [False] * 8 and flashes == [n in (2, 4, 6) for n in range(12)]
    said = capsys.readouterr().out
    assert "--at 0 0 46 --yaw 180 --pitch 0" in said and "way.txt" in said and view.filter == "trilinear"
    assert np.allclose(walk.Route.load(tmp_path / "way.txt").eyes, (0, 0, 46), atol=0.6)


def test_a_stick():
    assert pad.stick(0.1, -0.1) == (0, 0)                                 # at rest it is never quite in the middle
    assert np.allclose(pad.stick(0, -0.96), (0, -1)) and np.allclose(pad.stick(1, 1), (0.5 ** 0.5,) * 2)
    x, y = pad.stick(0.3, 0.4)
    assert np.isclose(y / x, 4 / 3) and np.isclose(np.hypot(x, y), (0.5 - pad.DEAD) / (pad.FULL - pad.DEAD))
    assert np.isclose(np.hypot(*pad.stick(0.3, 0.4, power=2)), np.hypot(x, y) ** 2)
    assert np.hypot(*pad.stick(pad.DEAD + 0.001, 0)) < 0.01               # no jump where it begins


class FakeController:
    """Stands in for pygame's module of gamepads, and for the one gamepad that it has."""

    def __init__(self):
        self.there, self.known, self.axes, self.buttons, self.name = False, True, {}, set(), "a pad"

    def init(self):
        pass

    def get_count(self):
        return int(self.there)

    def is_controller(self, n):
        return self.known

    def Controller(self, n):  # noqa: N802
        return self

    def attached(self):
        return self.there

    def get_axis(self, n):
        return self.axes.get(n, 0)

    def get_button(self, n):
        return n in self.buttons


@pytest.fixture
def gamepad(monkeypatch):
    pytest.importorskip("pygame")
    import pygame._sdl2

    fake = FakeController()
    monkeypatch.setitem(sys.modules, "pygame._sdl2.controller", fake)
    monkeypatch.setattr(pygame._sdl2, "controller", fake, raising=False)
    return fake


def test_a_gamepad_comes_and_goes(gamepad):
    import pygame

    one, full = pad.Pad(), pad.FULL_SCALE
    came, went = (pygame.event.Event(kind) for kind in (pygame.CONTROLLERDEVICEADDED, pygame.CONTROLLERDEVICEREMOVED))
    gamepad.axes = {pygame.CONTROLLER_AXIS_LEFTX: full, pygame.CONTROLLER_AXIS_RIGHTY: -full, pygame.CONTROLLER_AXIS_TRIGGERRIGHT: full}
    assert one.held() == pad.Held() and one.name is None
    gamepad.there, gamepad.known = True, False
    assert one.event(came) is None and one.name is None                   # a joystick, but no gamepad
    gamepad.known = True
    one.event(came)
    assert one.name == "a pad" and np.allclose(one.held(), (1, 0, 0, 1, 0, True))         # up is up
    gamepad.axes = {pygame.CONTROLLER_AXIS_LEFTY: -full, pygame.CONTROLLER_AXIS_RIGHTX: -full}
    gamepad.buttons = {pygame.CONTROLLER_BUTTON_B}
    assert np.allclose(one.held(), (0, 1, 1, 0, -1, False))
    assert one.event(pygame.event.Event(pygame.CONTROLLERBUTTONDOWN, button=pygame.CONTROLLER_BUTTON_X)) == pygame.CONTROLLER_BUTTON_X
    gamepad.there = False
    one.event(went)
    assert one.held() == pad.Held()                                       # and nobody goes on walking


def test_a_window_with_a_gamepad(level, gamepad, monkeypatch, capsys):
    """The sticks walk and look around, the buttons do what the keys do; until Esc."""
    import pygame

    monkeypatch.setenv("SDL_VIDEODRIVER", "dummy")
    view = walk.View(gpu.Device(ScreenLink(), 64, 48, pages=walk.PAGES, fmt="indexed"), level)
    somebody = walk.Visit(view, (0, 0, 46.5), 180)
    gamepad.there = True
    full, seen, was = pad.FULL_SCALE, [], walk.timed_frame
    presses = {2: "Y", 4: "Y", 6: "X", 8: "BACK"}

    def timed_frame(view, eye, yaw, pitch, flash=False):
        seen.append((somebody.flying, flash, eye.copy(), yaw, pitch))
        if len(seen) in presses:
            pygame.event.post(pygame.event.Event(pygame.CONTROLLERBUTTONDOWN, button=getattr(pygame, "CONTROLLER_BUTTON_" + presses[len(seen)])))
        if len(seen) == 8:
            gamepad.axes = {pygame.CONTROLLER_AXIS_LEFTY: -full, pygame.CONTROLLER_AXIS_RIGHTX: -full, pygame.CONTROLLER_AXIS_RIGHTY: -full}
        if len(seen) == 16:
            pygame.event.post(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_ESCAPE))
        return was(view, eye, yaw, pitch, flash)

    monkeypatch.setattr(walk, "timed_frame", timed_frame)
    walk.visit(view, somebody, flash=True)
    flying, flashes, eyes, yaws, pitches = zip(*seen)
    assert flying == (False,) * 2 + (True,) * 2 + (False,) * 12 and flashes == tuple(n in presses for n in range(16))
    assert view.filter == "trilinear" and "--at 0 0 46 --yaw 180 --pitch 0" in capsys.readouterr().out
    assert np.allclose(eyes[7][:2], 0) and eyes[-1][0] < -1               # forward is where one looks
    assert yaws[7] == 180 < yaws[-1] and pitches[7] == 0 < pitches[-1]    # to the left, and up


def test_walking_and_flying_go_on_from_each_other(level):
    view = walk.View(new_device()[1], level)
    somebody = walk.Visit(view, (0, 0, 46.5), 180)
    for _ in range(12):
        somebody.move(1 / 60, forward=1)
    walked = somebody.eye.copy()
    assert walked[0] < -10 and np.isclose(walked[2], 46, atol=0.6)
    somebody.change()
    assert np.allclose(somebody.eye, walked)
    for _ in range(12):
        somebody.move(1 / 60, up=1)
    assert np.isclose(somebody.eye[2], walked[2] + 0.2 * walk.Flyer.SPEED)
    assert view.offsets[0].any()                                          # the door opens, and is drawn so
    somebody.change()
    assert np.allclose(somebody.eye[:2], walked[:2]) and np.isclose(somebody.eye[2], walked[2] + 0.2 * walk.Flyer.SPEED)


def test_a_ride(level, capsys):
    """Each frame shows where one is on the route when it begins."""
    view = walk.View(gpu.Device(ScreenLink(), 64, 48, pages=walk.PAGES, fmt="indexed"), level)
    way = walk.Route([0, 0.5], [(50, 0, 40), (-30, 0, 40)], [(180, 0), (180, 0)])
    walk.ride(view, way)
    said = capsys.readouterr().out.splitlines()
    assert "frames in 0." in said[0] and said[5].startswith("input latency") and view.offsets[0].any()      # the door has opened
    # A ride that we know all about: 60 frames, each lit 20 ms after its look, and one that took two refreshes and was slow.
    period = gpu.REFRESH_MS / 1000
    looks = np.append(np.arange(30), np.arange(31, 61)) * period
    table = np.zeros((60, len(walk.Timing._fields)))
    table[:, walk.Timing._fields.index("lit")] = looks + 0.020
    table[29, walk.Timing._fields.index("fpga")] = 25
    table[28, walk.Timing._fields.index("fpga")] = 24                                                       # (just before: the same place)
    lines = walk.ridden(way, looks, table, 0.0, 61 * period)
    assert "FPGA 24" not in "".join(lines)
    assert lines[0].startswith("60 frames in 1.0 s: 58.5 fps; 98.3% of the frames were on time, 1.7% missed one vsync, 0.0% missed more")
    assert abs(float(lines[5].split()[-1]) - (20 + 2 * gpu.REFRESH_MS)) < 2.5 and abs(float(lines[5].split()[2]) - (20 + gpu.REFRESH_MS / 2)) < 2
    assert "FPGA 25.0 ms" in lines[7]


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


# ---- what goes on by itself --------------------------------------------------------
def other_level(tmp_path, **how):
    (tmp_path / "other.pak").write_bytes(small_level(**how))
    return bsp.Level(bsp.Pak(tmp_path / "other.pak"), "small")


def test_light_styles_run_ten_letters_a_second(level):
    life = alive.Alive(level)
    assert life.strengths[0] == 1 and life.strengths[32] == 0                    # (the lamp is off at the start)
    seen = []
    for _ in range(60):
        seen.append(life.strengths[1])
        life.move(0.05)
    letters = "mmnmmommommnonmmonqnmmo"
    assert np.allclose(seen, [(ord(letters[n // 2 % 23]) - ord("a")) / 12 for n in range(60)])


def test_timers_relays_and_ramps_switch_lights(tmp_path):
    """A timer sets off two relays, one a little later: the lamp is on for that long. A second timer, set off by the first one's end, would
    switch it for good; a ramp makes another light slowly brighter."""
    more = """{ "classname" "func_timer" "spawnflags" "1" "wait" "2" "target" "both" }
        { "classname" "trigger_relay" "targetname" "both" "target" "lamp" } { "classname" "trigger_relay" "targetname" "both" "target" "lamp" "delay" "0.5" }
        { "classname" "light" "style" "33" "spawnflags" "1" "targetname" "slow" }
        { "classname" "target_lightramp" "message" "am" "speed" "2" "targetname" "go" "target" "slow" }
        { "classname" "trigger_always" "target" "go" "delay" "1" }"""
    life, on, slow = alive.Alive(other_level(tmp_path, more=more)), [], []
    for _ in range(80):
        life.move(0.1)
        on.append(life.strengths[32])
        slow.append(life.strengths[33])
    # The timer goes off at 3, 5 and 7 seconds.
    moments = 0.1 * np.arange(1, 81)
    middle = np.abs((moments + 0.05) * 10 % 5 - 0) > 0.6                         # (not at the very moment of a change)
    want = (moments > 3) & ((moments - 3) % 2 < 0.5)
    assert (np.array(on) == want)[middle].all() and 0 < want.sum() < 80
    assert np.allclose(slow, np.clip((moments - 1) / 2, 0, 1), atol=0.06)


def test_a_timer_that_is_switched_off_stays_off(tmp_path):
    more = """{ "classname" "func_timer" "spawnflags" "1" "wait" "1" "target" "lamp" "targetname" "clock" }
        { "classname" "trigger_always" "target" "clock" "delay" "2.5" }"""
    life, seen = alive.Alive(other_level(tmp_path, more=more)), []
    for _ in range(100):
        life.move(0.1)
        seen.append(life.strengths[32])
    assert seen[:18] == [0] * 18 and seen[21] == 1 and seen[23:] == [1] * 77


def test_a_trigger_is_set_off_when_it_is_touched(tmp_path):
    more = """{ "classname" "trigger_multiple" "model" "*2" "target" "lamp" } { "classname" "trigger_once" "model" "*2" "target" "lamp2" }
        { "classname" "light" "style" "34" "targetname" "lamp2" }"""
    life = alive.Alive(other_level(tmp_path, more=more))
    low, high = np.array([-5.0, -5, 0]), np.array([5.0, 5, 50])
    def there(far):
        life.move(0.1, low + (far, 0, 0), high + (far, 0, 0))
        return life.strengths[[32, 34]].tolist()
    assert there(-40) == [0, 1] and there(0) == [1, 0] and there(0) == [1, 0]    # once for each time it is entered
    assert there(-40) == [1, 0] and there(0) == [0, 0]                           # the one that works once has done so


def changed_view(level, **now):
    link, device = new_device()
    view = walk.View(device, level, 1.0)
    for name, value in now.items():
        setattr(view, name, value)
    return link, view


def test_light_maps_follow_their_lights(level):
    """The memory then holds what it would if the level had been read with the lights so; only faces that are seen are
    brought up to date, and only when their light changed."""
    link, view = changed_view(level)
    strengths = level.styles()
    strengths[[1, 32]] = 0.25, 0.5
    view.strengths = strengths
    sent, write = [], link.mem_write
    link.mem_write = lambda addr, words: (sent.append(len(words)), write(addr, words))
    view.draw((0, 0, 60), 0, 0)
    assert 0 < sum(sent) < 1500
    sent.clear()
    view.level = types.SimpleNamespace(**{name: getattr(level, name) for name in dir(level) if not name.startswith("__") and name != "light_of"})
    view.draw((0, 0, 60), 0, 0)                                                  # (not even worked out again)
    assert not sent
    view.level = level

    for number, value in ((3, 100 + 0.5 * 90), (4, 200 + 0.25 * 100)):           # the floor and the ceiling
        face = level.place_of[number]
        x, y = (level.light_coords[level.starts[face]:level.starts[face] + 4].min(axis=0) * bsp.PAGE - 1.5).astype(int)
        texture = view.pages[level.page[face]]
        assert np.allclose(texture.picture[y:y + 10, x:x + 10, 0], view.bright(np.array(value), view.light_scale), atol=0.003)
        room = raster.texture_room((bsp.PAGE, bsp.PAGE), False)
        fresh = view.device.create_texture(texture.picture[:, :, :3], mipmaps=False, unit=1)
        assert link.mem_read(texture.native.base, room) == link.mem_read(fresh.native.base, room)


def test_a_polygon_in_pieces():
    """The pieces cover it once, are small, have its plane's texture coordinates, and neighbours are cut at the same places."""
    ring = np.array([(10.0, 5, 0), (200, 20, 0), (230, 150, 0), (100, 220, 0), (15, 90, 0)])
    rows = np.concatenate([ring, ring[:, :2] * (0.5, -2) + 3], axis=1)
    pieces = alive.cut(rows)

    def area(points):
        a, b = points[:, :2], np.roll(points[:, :2], -1, axis=0)
        return ((a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]) / 2).sum()
    assert len(pieces) > 8 and np.isclose(sum(area(piece) for piece in pieces), area(ring)) and min(area(piece) for piece in pieces) > 0
    for piece in pieces:
        assert np.ptp(piece[:, :3], axis=0).max() <= 64 + 2 * 8 and np.allclose(piece[:, 3:], piece[:, :2] * (0.5, -2) + 3)
        inside = [value for value in np.unique(piece[:, :2]) if value % 64 == 0]
        assert inside                                                            # each has an edge on a plane that all share


def draws_of(view, monkeypatch, eye):
    """What a frame draws by index with a `groups`: (firsts, counts, groups) of each call."""
    calls, was = [], gpu.Pass.multi_draw_indexed

    def noted(self, firsts, counts, base_vertices=0, groups=None):
        if groups is not None:
            calls.append((np.asarray(firsts), np.asarray(counts), np.asarray(groups)))
        return was(self, firsts, counts, base_vertices, groups)

    monkeypatch.setattr(gpu.Pass, "multi_draw_indexed", noted)
    view.draw(eye, 0, 0)
    return calls


def test_faces_of_one_surface_are_chosen_for_together(tmp_path, level, monkeypatch):
    """The file cuts a wall into faces, and water is cut into pieces: how it is filtered is chosen for all of it, or there were seams."""
    _link, view = changed_view(level)
    calls = draws_of(view, monkeypatch, (0, 0, 60))
    face_of = {first: face for face, first in enumerate(view.first_index[:len(level.counts)].tolist())}
    assert calls and all(groups.tolist() == [level.surfaces[face_of[first]] for first in firsts.tolist()] for firsts, _counts, groups in calls)
    wet = other_level(tmp_path, glass=bsp.SURF_TRANS33 | bsp.SURF_WARP)
    _link, view = changed_view(wet, time=2.0)
    pieces = [groups for firsts, _counts, groups in draws_of(view, monkeypatch, (90, 0, 60)) if (firsts >= view.first_index[len(wet.counts)]).all()]
    assert [groups.tolist() for groups in pieces] == [[wet.surfaces[wet.place_of[10]]] * 4]


def test_water_sways(tmp_path):
    level = other_level(tmp_path, glass=bsp.SURF_TRANS33 | bsp.SURF_WARP)
    water, face = alive.Water(level), level.place_of[10]
    assert np.flatnonzero(water.pieces).tolist() == [face] and water.pieces[face] == 4 and level.warps.sum() == 1
    rest = water.texels
    moved = water.coordinates(2.0) * (32, 16)
    assert np.allclose(moved[:, 0], rest[:, 0] + 8 * np.sin(rest[:, 1] * 0.125 + 2)) and np.allclose(moved[:, 1], rest[:, 1] + 8 * np.sin(rest[:, 0] * 0.125 + 2))
    # It is drawn, in its pieces, with the texture coordinates of now.
    link, view = changed_view(level, time=2.0)
    view.draw((90, 0, 60), 0, 0)
    assert np.allclose(view.vertices.fields["uv0"][len(level.points):], water.coordinates(2.0))
    seen = np.array([(w >> 11, w >> 5 & 63, w & 31) for w in picture(link)]).reshape(H, W, 3)
    assert (seen[H // 2, :, 1] > seen[H // 2, :, 0]).all()                       # green, all the way across


def test_what_is_seen_under_water(level):
    """Each kind has its colour, over everything; in air there is none."""
    plain, view = changed_view(level)
    view.draw((0, 0, 60), 0, 0)
    dry = np.array([(w >> 11, w >> 5 & 63, w & 31) for w in picture(plain)]) * (255 / 31, 255 / 63, 255 / 31)
    wet_level = object.__new__(bsp.Level)
    wet_level.__dict__.update(level.__dict__)
    for contents, (red, green, blue, part) in alive.TINTS.items():
        wet_level.leaves = level.leaves.copy()
        wet_level.leaves["contents"][1] = contents
        assert alive.tint(wet_level, (0, 0, 60)) == (red, green, blue, part) and alive.tint(wet_level, (100, 0, 60)) is None
        link, view = changed_view(wet_level)
        view.draw((0, 0, 60), 0, 0)
        wet = np.array([(w >> 11, w >> 5 & 63, w & 31) for w in picture(link)]) * (255 / 31, 255 / 63, 255 / 31)
        assert np.abs(wet - (dry * (1 - part) + 255 * part * np.array([red, green, blue]))).max() < 20


def test_the_white_square(level):
    """--flash: over the middle of the view, whole, and nothing else changes."""
    pictures = []
    for flash in (False, True):
        link, view = changed_view(level)
        view.draw((0, 0, 60), 0, 0, flash)
        pictures.append(np.reshape(picture(link), (H, W)))
    square = np.zeros((H, W), bool)
    square[round(0.35 * H):round(0.65 * H), round(0.35 * W):round(0.65 * W)] = True
    assert (pictures[1][square] == 0xFFFF).all() and (pictures[1] == pictures[0])[~square].all() and not (pictures[0] == 0xFFFF)[square].all()


def test_animated_textures(tmp_path):
    """The walls show their own picture and the glass's, half a second each; the door does not, until it has the flag."""
    for more, door in (("", 0), ("16", 1)):
        level = other_level(tmp_path, animated=True)
        level.things[0].entity["spawnflags"] = more or "0"
        names = level.texture_names
        assert {names[a]: [names[b] for b in turn] for a, turn in level.turns.items()} == {"wall": ["wall", "glass"], "glass": ["glass", "wall"]}
        still = np.zeros((1, 3))
        assert [alive.texture_frames(level, time, still).tolist() for time in (0, 0.4, 0.6, 1.1)] == [[0, 0], [0, 0], [door, 1], [2 * door, 2]]
    link, view = changed_view(level)
    colours = []
    for time in (0, 0.6, 1.1):
        view.time = time
        view.frames = alive.texture_frames(level, time, still)
        view.draw((0, 0, 60), 90, 0)
        word = picture(link)[W * H // 2 + W // 2]
        colours.append((word >> 11) > (word >> 6 & 31))                          # the wall is orange, the glass green
    assert colours == [True, False, True]


def test_a_button_shows_that_it_is_pressed(level):
    button = types.SimpleNamespace(entity={"classname": "func_button"}, travel=np.array([0.0, 0, -8]))
    row = types.SimpleNamespace(things=[button])
    frames = [int(alive.texture_frames(row, time, np.array([[0, 0, z]]))[0]) for z in (0, -4, -8) for time in (0, 0.6)]
    assert frames == [0, 1, 0, 1, 2, 3]


def test_what_is_not_there_at_medium_skill(tmp_path):
    more = """{ "classname" "trigger_always" "target" "lamp" "spawnflags" "1792" } { "classname" "func_wall" "model" "*2" "spawnflags" "512" }
        { "classname" "item_health" "spawnflags" "1280" }"""
    level = other_level(tmp_path, more=more)
    assert [entity["classname"] for entity in level.entities[-2:]] == ["trigger_once", "item_health"] and len(level.things) == 1
    life = alive.Alive(level)
    life.move(1.0)
    assert life.strengths[32] == 0


# ---- what stands there -------------------------------------------------------------
BLOCK = np.array([(x, y, z) for x in (0, 1) for y in (0, 1) for z in (0, 1)])                      # a corner's number has the bits x, y, z


def small_model(names=("stand101", "stand102")):
    """A block 20 wide and 40 high around the origin, whose lower end is 24 below it; it is 10 farther to the front (x) in each pose. Its front is
    red: the skin's left half; the rest is green."""
    sides = [(4, 6, 7, 5, 0), (0, 1, 3, 2, 1), (2, 3, 7, 6, 1), (0, 4, 5, 1, 1), (1, 5, 7, 3, 1), (0, 2, 6, 4, 1)]      # counterclockwise from outside; the first: x = 1
    triangles = [((a, c, b), (half,) * 3) for a, b, c, half in [t for a, b, c, d, half in sides for t in ((a, b, c, half), (a, c, d, half))]]
    poses = b""
    for n, name in enumerate(names):
        poses += struct.pack("<6f16s", 0.1, 0.1, 0.2, -10 + 10 * n, -10, -24, name.encode()) + b"".join(bytes([*(200 * corner), 0]) for corner in BLOCK.tolist() for corner in [np.array(corner)])
    skin = b"models/monsters/soldier/s.pcx".ljust(64, b"\0") * 6
    uvs = struct.pack("<4h", 8, 8, 24, 8)
    table = b"".join(struct.pack("<6H", *corners, *at) for corners, at in triangles)
    at = 68
    head = [8, 32, 16, len(poses) // len(names), 6, 8, 2, 12, 0, len(names), at, at + len(skin), at + len(skin) + len(uvs), at + len(skin) + len(uvs) + len(table), 0, 0]
    return b"IDP2" + struct.pack("<16i", *head) + skin + uvs + table + poses


def small_skin():
    from PIL import Image
    pixels = np.zeros((16, 32), np.uint8)
    pixels[:, 16:] = 1
    image, out = Image.fromarray(pixels, "P"), io.BytesIO()
    image.putpalette([255, 0, 0, 0, 255, 0] + [0] * 762)
    image.save(out, "PCX")
    return out.getvalue()


def inhabited(tmp_path, more):
    poses = [f"stand{n}" for n in range(101, 131)]
    return other_level(tmp_path, more=more, others={"models/monsters/soldier/tris.md2": small_model(poses), "models/monsters/soldier/s.pcx": small_skin(),
                                                   "models/items/armor/shard/tris.md2": small_model(("a",))})


def test_a_model():
    model = actors.Model(small_model())
    assert model.poses == ["stand101", "stand102"] and len(model.skins) == 6 and model.triangles.shape == (12, 3)
    assert sorted(set(map(tuple, model.uv.tolist()))) == [(8.5 / 32, 8.5 / 16), (24.5 / 32, 8.5 / 16)]
    places, normals = model.pose(1)
    assert places.min(axis=0).tolist() == [0, -10, -24] and np.allclose(places.max(axis=0), (20, 10, 16))
    assert ((places - (10, 0, -4)) * normals > 0).all()                          # they look outwards
    with pytest.raises(ValueError):
        actors.Model(b"IDP3" + bytes(80))


def test_things_fall_to_the_floor(tmp_path):
    level = inhabited(tmp_path, """{ "classname" "monster_soldier" "origin" "0 0 60" "angle" "90" } { "classname" "item_armor_shard" "origin" "100 0 60" }
        { "classname" "monster_soldier" "origin" "0 0 60" "spawnflags" "512" } { "classname" "monster_medic" "origin" "0 0 60" }""")
    those = actors.Actors(level, walk.Solids(level))
    assert those.count == 2 and np.allclose(those.places, [(0, 0, 24), (100, 0, 15)], atol=0.1)      # (as far as their boxes reach down)
    assert those.clusters.tolist() == [[n == 0 for n in range(26)], [n == 1 for n in range(26)]]
    assert those.lights[0][:2].tolist() == [[100, 100, 50], [90, 90, 45]] and those.styles[0].tolist() == [0, 32, 255, 255]
    assert those.lights[1][0].tolist() == [128, 128, 64]


def test_a_monster_between_two_poses(tmp_path):
    """It moves from one pose to the next, looks where its angle says, and is as bright as the floor below it is now."""
    level = inhabited(tmp_path, '{ "classname" "monster_soldier" "origin" "0 0 60" "angle" "90" }')
    those = actors.Actors(level, walk.Solids(level))
    those.behind[:] = 0
    strengths = level.styles()
    for time, ahead in ((0, 0), (0.05, 5), (0.1, 10), (2.95, 145), (3.0, 0)):
        data, starts = those.pose(np.array([0]), time, strengths)
        low, high = data["position"].min(axis=0), data["position"].max(axis=0)
        assert starts == [0] and np.allclose(low, (-10, ahead - 10, 0), atol=0.1) and np.allclose(high, (10, ahead + 10, 40), atol=0.1)
    strengths[32] = 0
    dark = those.pose(np.array([0]), 0, strengths)[0]["light"]
    strengths[32] = 1
    assert np.allclose(those.pose(np.array([0]), 0, strengths)[0]["light"], np.clip(dark * 1.9, 0, 1)) and 0.2 < dark[:, 0].min() < 100 / 255 < dark[:, 0].max() < 0.8


def seen_in_the_middle(link, view, eye, yaw, column=W // 2):
    """How many triangles were turned away, and what is seen in the middle, or in another column of the middle row."""
    stats = view.draw(eye, yaw, 0)[0]
    word = picture(link)[W * H // 2 + column]
    return stats.culled, "red" if word >> 11 > 2 * (word >> 6 & 31) else "green" if (word >> 6 & 31) > 2 * (word >> 11) else "wall"


def still_view(level):
    link, view = changed_view(level)
    view.actors.poses[:] = 1
    return link, view


def test_monsters_are_seen(tmp_path):
    """From the front and from behind, not when one looks away, and not through a door."""
    link, view = still_view(inhabited(tmp_path, '{ "classname" "monster_soldier" "origin" "0 0 60" "angle" "0" }'))
    empty = seen_in_the_middle(link, view, (-30, 0, 30), 180)
    assert empty[1] == "wall"
    assert seen_in_the_middle(link, view, (60, 0, 30), 180) == (empty[0] + 10, "red")            # (of 12 triangles, two are the front)
    assert seen_in_the_middle(link, view, (-60, 0, 30), 0) == (empty[0] + 10, "green")
    link, view = still_view(inhabited(tmp_path, '{ "classname" "monster_soldier" "origin" "-55 0 24" "angle" "0" }'))
    assert seen_in_the_middle(link, view, (60, 0, 24), 180) == (empty[0] + 10, "wall")           # it is there, behind the door


def test_two_monsters_at_once(tmp_path):
    link, view = still_view(inhabited(tmp_path, """{ "classname" "monster_soldier" "origin" "0 -30 60" "angle" "0" }
        { "classname" "monster_soldier" "origin" "0 30 60" "angle" "180" }"""))
    # Looking along -x, y = -30 is on the left: 45 degrees are half the picture, so 30 of 50 are 0.6 of it.
    left, middle, right = (seen_in_the_middle(link, view, (60, 0, 30), 180, column)[1] for column in (W // 2 + 19, W // 2, W // 2 - 19))
    assert sorted((left, right)) == ["green", "red"] and middle == "wall"


def test_a_monster_turns_and_is_not_mirrored(tmp_path):
    level = inhabited(tmp_path, '{ "classname" "monster_soldier" "origin" "0 0 60" "angle" "90" }')
    those = actors.Actors(level, walk.Solids(level))
    those.poses[:] = 1
    x, y, z = those.models[0].pose(0)[0].T
    assert np.allclose(those.pose(np.array([0]), 0, level.styles())[0]["position"] - those.places[0], np.stack([-y, x, z], axis=1))


def test_who_is_there(tmp_path):
    """One in A, and one in B that comes when it is called; each is looked for only where its part of the level is seen, and in front of the eye."""
    level = inhabited(tmp_path, """{ "classname" "monster_soldier" "origin" "0 0 60" }
        { "classname" "monster_soldier" "origin" "100 0 60" "spawnflags" "2" "targetname" "come" } { "classname" "trigger_always" "target" "come" "delay" "1" }""")
    link, view = still_view(level)
    in_a, in_b, all_round = np.arange(26) == 0, np.arange(26) == 1, np.zeros((1, 3))
    who = lambda seen, planes=all_round, eye=(-50.0, 0, 30): view.actors.seen(seen, np.array(eye), planes).tolist()  # noqa: E731
    assert who(in_a) == [0] and who(in_b) == [] and who(in_a | in_b) == [0]
    life = alive.Alive(level)
    for seconds, there in ((0.5, []), (1.0, [1])):
        life.move(seconds)
        view.follow(walk.Solids(level), life)
        assert who(in_b) == there
    # Their poses reach 310 units to the front, and the ball around them holds them all.
    ahead, back = np.array([(1.0, 0, 0)]), np.array([(-1.0, 0, 0)])
    assert [who(in_a | in_b, ahead, (x, 0, 30)) for x in (-500.0, 290.0, 360.0, 500.0)] == [[0, 1], [0, 1], [1], []]
    assert who(in_a | in_b, back, (-500.0, 0, 30)) == []
