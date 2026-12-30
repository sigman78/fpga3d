"""Reads the levels of Quake 2: a .pak file, and in it a level (.bsp, version 38), its
textures (.wal), and the pictures of its sky.

    pak = Pak("~/games/quake2-demo/baseq2/pak0.pak")
    level = Level(pak, "demo1")
    faces = level.visible(*level.eye_clusters(eye))   # what can be seen from there, as numbers of faces

The formats are as id Software published them with the game's source. None of the game's
data is in this repository, and what is made from it (pictures too) does not belong here: its licence
does not allow that.

A level is a binary tree that divides the space by planes. Its leaves are convex rooms or
parts of rooms; leaves are gathered in clusters, and for each cluster the file
says which others can be seen from anywhere in it. A face is a flat convex polygon with a texture, and most
have a light map: how much light falls on it, a texel for every 16 units.

All of a level's faces are kept in numpy arrays, one after the other and sorted by how they
are drawn: `kind`, then texture, then light map page. So the faces of any
choice, taken in rising order, already lie together as they are best drawn.
"""

import collections
import io
import re
import struct
from pathlib import Path

import numpy as np

# What a surface is (texinfo flags).
SURF_SKY, SURF_WARP, SURF_TRANS33, SURF_TRANS66, SURF_NODRAW = 0x4, 0x8, 0x10, 0x20, 0x80

# What a leaf or a brush is: rock, in which nothing can be; glass; lava, slime and water; what only stops players; what can be climbed.
CONTENTS_SOLID, CONTENTS_WINDOW, CONTENTS_LAVA, CONTENTS_SLIME, CONTENTS_WATER = 0x1, 0x2, 0x8, 0x10, 0x20
CONTENTS_PLAYERCLIP, CONTENTS_LADDER = 0x10000, 0x20000000

# How a face is drawn: with its light map; as it is (water, lava); what is behind shows through; not at all, the sky shows.
LIT, PLAIN, CLEAR, SKY, HIDDEN = range(5)

PAGE = 256             # the light maps are parts of textures of 256 x 256
LUXEL = 16             # units of texture to a texel of a light map

LUMPS = ("entities", "planes", "vertices", "visibility", "nodes", "texinfo", "faces", "lighting", "leaves", "leaf_faces",
         "leaf_brushes", "edges", "surf_edges", "models", "brushes", "brush_sides", "pop", "areas", "area_portals")

PLANE = np.dtype([("normal", "<3f4"), ("dist", "<f4"), ("type", "<i4")])
NODE = np.dtype([("plane", "<i4"), ("children", "<2i4"), ("mins", "<3i2"), ("maxs", "<3i2"), ("first", "<u2"), ("count", "<u2")])
TEXINFO = np.dtype([("s", "<4f4"), ("t", "<4f4"), ("flags", "<i4"), ("value", "<i4"), ("name", "S32"), ("next", "<i4")])
FACE = np.dtype([("plane", "<u2"), ("side", "<i2"), ("first_edge", "<i4"), ("edges", "<i2"), ("texinfo", "<i2"),
                 ("styles", "u1", 4), ("light", "<i4")])
LEAF = np.dtype([("contents", "<i4"), ("cluster", "<i2"), ("area", "<i2"), ("mins", "<3i2"), ("maxs", "<3i2"),
                 ("first_face", "<u2"), ("faces", "<u2"), ("first_brush", "<u2"), ("brushes", "<u2")])
BRUSH = np.dtype([("first", "<i4"), ("count", "<i4"), ("contents", "<i4")])
SIDE = np.dtype([("plane", "<u2"), ("texinfo", "<i2")])
MODEL = np.dtype([("mins", "<3f4"), ("maxs", "<3f4"), ("origin", "<3f4"), ("head", "<i4"), ("first_face", "<i4"), ("faces", "<i4")])


class Pak:
    """The files in a .pak, by name: `pak["maps/demo1.bsp"]` is its bytes."""

    def __init__(self, path):
        self.data = Path(path).expanduser().read_bytes()
        magic, at, size = struct.unpack_from("<4sii", self.data)
        if magic != b"PACK":
            raise ValueError(f"{path} is not a .pak file")
        self.files = {}
        for entry in range(at, at + size, 64):
            name, start, length = struct.unpack_from("<56sii", self.data, entry)
            self.files[name.split(b"\0")[0].decode("latin1").lower()] = (start, length)

    def __contains__(self, name):
        return name.lower() in self.files

    def __getitem__(self, name):
        start, length = self.files[name.lower()]
        return self.data[start:start + length]

    def names(self, pattern):
        return sorted(name for name in self.files if re.fullmatch(pattern, name))


def entities(text):
    """The level's things, each a dict of its keys: where the player starts, doors, lights."""
    return [dict(re.findall(r'"([^"]*)"\s*"([^"]*)"', block)) for block in re.findall(r"\{([^}]*)\}", text)]


def vector(text):
    return np.array([float(part) for part in text.split()])


# A part of the level that is a thing of its own, as it is at the start: its number, its entity, its faces, the corners of its box, and the clusters it can be
# in (None: in none). `travel`: how far and in which direction it goes when it opens.
Thing = collections.namedtuple("Thing", "number entity faces low high places travel")


def travel(entity, low, high):
    """Where a door or a button goes: the way its angle says (-1 up, -2 down), as far as it is long, but for its lip."""
    lips = {"func_door": 8, "func_button": 4}
    if entity["classname"] not in lips:
        return np.zeros(3)
    angle = float(entity.get("angle", 0))
    way = np.array([0, 0, 1.0] if angle == -1 else [0, 0, -1.0] if angle == -2 else [np.cos(np.radians(angle)), np.sin(np.radians(angle)), 0]).round(6)
    return way * max(np.abs(way) @ (high - low) - float(entity.get("lip", lips[entity["classname"]])), 0)


NOT_MEDIUM = 0x200                # the spawn flag of what is not there at medium skill


def flags(entity):
    return int(entity.get("spawnflags", 0))


class Packer:
    """Finds room for the light maps in pages of PAGE x PAGE: on shelves, from the highest to the lowest."""

    def __init__(self):
        self.pages = 0
        self.x = self.y = self.shelf = PAGE

    def place(self, width, height):
        if self.x + width > PAGE:
            self.x, self.y, self.shelf = 0, self.y + self.shelf, height
        if self.y + height > PAGE or not self.pages:
            self.pages, self.x, self.y, self.shelf = self.pages + 1, 0, 0, height
        at = self.pages - 1, self.x, self.y
        self.x += width
        return at


class Level:
    def __init__(self, pak, name):
        data = pak[f"maps/{name}.bsp"]
        magic, version = struct.unpack_from("<4si", data)
        if magic != b"IBSP" or version != 38:
            raise ValueError(f"{name} is not a level of Quake 2")
        lumps = {}
        for n, lump in enumerate(LUMPS):
            at, size = struct.unpack_from("<ii", data, 8 + 8 * n)
            lumps[lump] = data[at:at + size]

        def read(lump, dtype):
            return np.frombuffer(lumps[lump], dtype)

        self.pak, self.name = pak, name
        # (As the game does when one plays alone at medium skill: some things are only there at other skills or in deathmatch.)
        self.entities = [thing for n, thing in enumerate(entities(lumps["entities"].decode("latin1"))) if not n or not flags(thing) & NOT_MEDIUM]
        self.planes, self.nodes, self.leaves = read("planes", PLANE), read("nodes", NODE), read("leaves", LEAF)
        self.models = read("models", MODEL)
        self.leaf_faces = read("leaf_faces", "<u2")
        self.leaf_brushes, self.brushes = read("leaf_brushes", "<u2"), read("brushes", BRUSH)
        self.side_planes = self.planes[read("brush_sides", SIDE)["plane"]]                     # one after the other for each brush
        self.vis = lumps["visibility"]
        self.clusters = struct.unpack_from("<i", self.vis)[0] if self.vis else 0
        texinfo, faces = read("texinfo", TEXINFO), read("faces", FACE)

        # The corners of all faces, one after the other.
        counts = faces["edges"].astype(int)
        starts = np.cumsum(counts) - counts
        rows = np.repeat(faces["first_edge"] - starts, counts) + np.arange(int(counts.sum()))
        turns = read("surf_edges", "<i4")[rows]
        edges = read("edges", "<u2").reshape(-1, 2)
        points = read("vertices", "<f4").reshape(-1, 3).astype(float)[np.where(turns >= 0, edges[np.abs(turns), 0], edges[np.abs(turns), 1])]
        info = np.repeat(faces["texinfo"], counts)
        s = (points * texinfo["s"][info, :3]).sum(axis=1) + texinfo["s"][info, 3]
        t = (points * texinfo["t"][info, :3]).sum(axis=1) + texinfo["t"][info, 3]

        # How each is drawn, and with which texture.
        what = texinfo["flags"][faces["texinfo"]]
        kind = np.full(len(faces), LIT)
        kind[(faces["light"] < 0) | (what & SURF_WARP != 0)] = PLAIN
        kind[what & (SURF_TRANS33 | SURF_TRANS66) != 0] = CLEAR
        kind[what & SURF_NODRAW != 0] = HIDDEN
        kind[what & SURF_SKY != 0] = SKY             # (also one marked as not drawn, and many are: the sky is seen there)
        names = [name.decode("latin1").lower() for name in texinfo["name"]]
        self.texture_names = sorted(set(names))
        numbers = {texture: n for n, texture in enumerate(self.texture_names)}
        texture = np.array([numbers[texture] for texture in names])[faces["texinfo"]]
        sizes = np.array([self.texture_size(texture) for texture in self.texture_names], float)

        page, light = self._light_maps(faces, starts, counts, s, t, kind, np.frombuffer(lumps["lighting"], np.uint8))
        order = np.lexsort((np.arange(len(faces)), page, texture, kind))
        self.kind, self.texture, self.page, self.counts = kind[order], texture[order], page[order], counts[order]
        self.alpha = np.where(what & SURF_TRANS33, 0.33, np.where(what & SURF_TRANS66, 0.66, 1.0))[order]
        self.starts = np.cumsum(self.counts) - self.counts
        rows = np.repeat(starts[order] - self.starts, self.counts) + np.arange(len(points))
        self.points = points[rows]
        self.tex_coords = (np.stack([s, t], axis=1) / sizes[np.repeat(texture, counts)])[rows]
        self.light_coords = light[rows]
        self.warps = (what & SURF_WARP != 0)[order]           # the surfaces of water, slime and lava
        side = np.where(faces["side"] != 0, -1.0, 1.0)[order]
        self.normals = self.planes["normal"][faces["plane"]][order] * side[:, None]
        self.dists = self.planes["dist"][faces["plane"]][order] * side
        # Faces that are parts of one flat surface, with the same texture on it: the compiler cuts large ones up.
        self.surfaces = np.unique(np.stack([faces["plane"].astype(int) * 2 + (faces["side"] != 0), faces["texinfo"].astype(int)], axis=1), axis=0, return_inverse=True)[1].ravel()[order]
        self.middles = np.add.reduceat(self.points, self.starts) / self.counts[:, None]
        self.place_of = np.empty(len(faces), int)            # where a face of the file is in these arrays
        self.place_of[order] = np.arange(len(faces))
        self.changing = self.place_of[self.changing]
        self._pictures_in_turn(texinfo, names, numbers)
        self._things()
        self._seen = {}

    def _pictures_in_turn(self, texinfo, names, numbers):
        """Animated textures. `turns`: for each texture, the numbers of the pictures it goes through, itself first."""
        self.turns = {}
        for n, name in enumerate(names):
            turn, at = [n], int(texinfo["next"][n])
            while at > 0 and at not in turn:
                turn.append(at)
                at = int(texinfo["next"][at])
            if len(turn) > 1:
                self.turns.setdefault(numbers[name], [numbers[names[k]] for k in turn])

    # -- light
    def styles(self):
        """How bright each of the 256 light styles is. The first 32 flicker or not, and count
        as steady here; the others are switched by something in the level, and are as they are at its start."""
        level = np.ones(256)
        for thing in self.entities:
            if thing.get("classname", "").startswith("light") and int(thing.get("style", 0)) >= 32 and flags(thing) & 1:
                level[int(thing["style"])] = 0
        return level

    def _light_maps(self, faces, starts, counts, s, t, kind, lighting):
        """Put the light maps into pages. Returns each face's page (-1: none) and each corner's place in it, 0 to 1.
        The texels of those whose light can change are kept too, for light_of(): `changing` are these faces, `light_styles` their
        four styles each, `luxel_first` and `luxel_count` which rows of `luxels` are theirs; a row is a page, x, y and the light of each style.

        A light map's first texel is the light at the first multiple of 16 of the texture's coordinates
        below the face. Before the first column and row they are there once more: a coordinate can come out of the FPGA's division
        a sixteenth of a texel too small, though rarely (docs/two-textures.md)."""
        low = [np.floor(np.minimum.reduceat(at, starts) / LUXEL).astype(int) for at in (s, t)]
        sides = [np.ceil(np.maximum.reduceat(at, starts) / LUXEL).astype(int) - first + 1 for at, first in zip((s, t), low)]
        page, corner = np.full(len(faces), -1), np.zeros((len(faces), 2))
        packer, places, level = Packer(), {}, self.styles()
        lit = np.flatnonzero(kind == LIT)
        for n in lit[np.lexsort((-sides[0][lit], -sides[1][lit]))].tolist():
            page[n], x, y = places[n] = packer.place(int(sides[0][n]) + 1, int(sides[1][n]) + 1)
            corner[n] = x, y
        self.pages = np.zeros((packer.pages, PAGE, PAGE, 3), np.uint8)
        changing, where, lights = [], [], []
        for n, (at, x, y) in places.items():
            width, height = int(sides[0][n]), int(sides[1][n])
            styles, start, size = faces["styles"][n].tolist(), int(faces["light"][n]), 3 * width * height
            styles = styles[:styles.index(255)] if 255 in styles else styles
            each = np.zeros((height + 1, width + 1, 4, 3), np.uint8)
            for k in range(len(styles)):
                each[:, :, k] = np.pad(lighting[start + k * size:start + (k + 1) * size].reshape(height, width, 3), ((1, 0), (1, 0), (0, 0)), "edge")
            each = each.reshape(-1, 4, 3)
            self.pages[at, y:y + height + 1, x:x + width + 1] = self._added(each, level[styles + [255] * (4 - len(styles))]).reshape(height + 1, width + 1, 3)
            if any(styles):
                changing.append(n)
                v, u = np.mgrid[y:y + height + 1, x:x + width + 1].reshape(2, -1)
                where.append(np.stack([np.full(len(u), at), u, v], axis=1))
                lights.append(each)
        self.changing, self.light_styles = np.array(changing, int), faces["styles"][changing].astype(int).reshape(-1, 4)
        self.luxel_count = np.array([len(each) for each in lights], int)
        self.luxel_first = np.cumsum(self.luxel_count) - self.luxel_count
        self.luxels = np.concatenate(where) if where else np.empty((0, 3), int), np.concatenate(lights) if lights else np.empty((0, 4, 3), np.uint8)
        of = np.repeat(np.arange(len(faces)), counts)
        at = np.stack([s / LUXEL - low[0][of], t / LUXEL - low[1][of]], axis=1)       # 0: the centre of the first texel
        return page, (at + corner[of] + 1.5) / PAGE

    @staticmethod
    def _added(lights, strengths):
        """Light maps' texels, 0 to 255: the light of up to four styles, each as strong as it is. `strengths`: four numbers, or four for each texel."""
        light = (lights * np.asarray(strengths, np.float32)[..., None]).sum(axis=-2)
        light *= 255 / np.maximum(light.max(axis=-1, keepdims=True), 255)            # too bright: as bright as can be, in its own colour
        return np.rint(light)

    def light_of(self, which, strengths):
        """The light maps of the faces changing[which] with the 256 styles as bright as `strengths` says. Returns pages, x, y and colours, 0 to 255, a row for each texel."""
        counts = self.luxel_count[which]
        rows = np.repeat(self.luxel_first[which] - (np.cumsum(counts) - counts), counts) + np.arange(int(counts.sum()))
        where, lights = self.luxels
        return (*where[rows].T, self._added(lights[rows], np.repeat(strengths[self.light_styles[which]], counts, axis=0)))

    def light_below(self, place):
        """The light on the first surface straight below: of up to four styles (a row each: red, green, blue, 0 to 255), and which styles these are."""
        up = self.normals[:, 2]
        with np.errstate(divide="ignore", invalid="ignore"):
            deep = np.where(np.abs(up) > 1e-3, (self.normals @ place - self.dists) / up, -1.0)
        for face in np.flatnonzero((deep >= 0) & (self.kind == LIT) & (self.thing_of < 0))[np.argsort(deep[(deep >= 0) & (self.kind == LIT) & (self.thing_of < 0)])]:
            rows = slice(self.starts[face], self.starts[face] + self.counts[face])
            ring = self.points[rows][:, :2]
            along, there = np.roll(ring, -1, axis=0) - ring, place[:2] - ring
            side = along[:, 0] * there[:, 1] - along[:, 1] * there[:, 0]
            if not ((side >= -1e-3).all() or (side <= 1e-3).all()):
                continue
            # Where that is in the light map: as the corners say.
            table = np.concatenate([ring, np.ones((len(ring), 1))], axis=1)
            x, y = np.append(place[:2], 1) @ np.linalg.lstsq(table, self.light_coords[rows] * PAGE, rcond=None)[0]
            page, x, y = self.page[face], int(x), int(y)
            which = np.flatnonzero(self.changing == face)
            if len(which):
                k = which[0]
                mine = slice(self.luxel_first[k], self.luxel_first[k] + self.luxel_count[k])
                row = np.flatnonzero((self.luxels[0][mine] == (page, x, y)).all(axis=1))[0]
                return self.luxels[1][mine][row].astype(float), self.light_styles[k]
            return np.concatenate([self.pages[page, y, x][None], np.zeros((3, 3))]).astype(float), np.array([0, 255, 255, 255])
        return np.full((4, 3), 0.0) + np.array([[64.0], [0], [0], [0]]), np.array([0, 255, 255, 255])            # over nothing: a little

    # -- textures
    def texture_size(self, name):
        path = f"textures/{name}.wal"
        return struct.unpack_from("<II", self.pak[path], 32) if path in self.pak else (64, 64)

    def palette(self):
        return np.frombuffer(self.pak["pics/colormap.pcx"][-768:], np.uint8).reshape(256, 3)

    def picture(self, name):
        """A texture as an array of height x width x 3 bytes. One that is not in the file is a grey."""
        path = f"textures/{name}.wal"
        if path not in self.pak:
            return np.full((64, 64, 3), 128, np.uint8)
        data = self.pak[path]
        width, height, first = struct.unpack_from("<III", data, 32)
        return self.palette()[np.frombuffer(data, np.uint8, width * height, first).reshape(height, width)]

    def sky(self):
        """The six pictures of the sky, by what they are called: rt, bk, lf, ft, up, dn. None if they are not there."""
        from PIL import Image
        out, name = {}, self.entities[0].get("sky", "unit1_")
        for side in ("rt", "bk", "lf", "ft", "up", "dn"):
            path = next((p for p in (f"env/{name}{side}.tga", f"env/{name}{side}.pcx") if p in self.pak), None)
            if path is None:
                return None
            out[side] = np.asarray(Image.open(io.BytesIO(self.pak[path])).convert("RGB"))
        return out

    # -- what is where
    def start(self):
        """Where the player starts: the eye, and the direction in degrees."""
        starts = [thing for thing in self.entities if thing.get("classname") == "info_player_start"]
        thing = min(starts, key=lambda thing: "targetname" in thing)      # (those with a name are for coming from another level)
        return vector(thing["origin"]) + (0, 0, 22), float(thing.get("angle", 0))

    def leaf(self, place):
        """The number of the leaf that `place` is in."""
        node = 0
        while node >= 0:
            plane = self.planes[self.nodes["plane"][node]]
            node = int(self.nodes["children"][node][0 if place @ plane["normal"] >= plane["dist"] else 1])
        return -1 - node

    def cluster(self, place):
        """The cluster that `place` is in; -1: none, in a wall or outside."""
        return int(self.leaves["cluster"][self.leaf(place)])

    def eye_clusters(self, eye):
        """The clusters to look from: the one the eye is in, and that on the other side of a water surface
        16 units or less above or below it. (The game does this too: from a cluster in the water only what is
        in the water may count as seen, and the corners of the picture can already be outside.)"""
        leaf = self.leaves[self.leaf(eye)]
        near = self.leaves[self.leaf(eye + ((0, 0, 16) if leaf["contents"] else (0, 0, -16)))]
        out = [int(leaf["cluster"])]
        if not near["contents"] & CONTENTS_SOLID and near["cluster"] not in (-1, out[0]):
            out.append(int(near["cluster"]))
        return out

    def clusters_seen(self, cluster):
        """For each cluster, whether it can be seen from this one. From -1: all."""
        if cluster < 0 or not self.clusters:
            return np.ones(self.clusters, bool)
        at, size = struct.unpack_from("<i", self.vis, 4 + 8 * cluster)[0], (self.clusters + 7) // 8
        row = bytearray()
        while len(row) < size:                               # runs of 0 are a 0 and their length
            if self.vis[at]:
                row.append(self.vis[at])
                at += 1
            else:
                row += bytes(self.vis[at + 1])
                at += 2
        return np.unpackbits(np.frombuffer(bytes(row[:size]), np.uint8), bitorder="little")[:self.clusters].astype(bool)

    def visible(self, *clusters):
        """The numbers of the faces that may be seen from any of these clusters, rising: of the
        level itself, and of the doors and other parts of it that can move. Worked out once for each choice."""
        if clusters not in self._seen:
            seen = np.any([self.clusters_seen(cluster) for cluster in clusters], axis=0)
            leaves = self.leaves[(self.leaves["cluster"] >= 0) & np.append(seen, False)[self.leaves["cluster"]]]
            rows = [self.leaf_faces[first:first + count] for first, count in zip(leaves["first_face"].tolist(), leaves["faces"].tolist())]
            here = [self.place_of[np.concatenate(rows)]] if rows else []
            here += [thing.faces for thing in self.things if thing.places is None or seen[thing.places].any()]
            faces = np.unique(np.concatenate(here)) if here else np.empty(0, int)
            self._seen[clusters] = faces[self.kind[faces] != HIDDEN]
        return self._seen[clusters]

    def _things(self):
        """The parts of the level that are things of their own (doors, lifts, glass that breaks), where they are at the start.
        What only triggers something is not seen. `thing_of`: for each face, its place in `things`; -1: of the level itself."""
        self.things, self.thing_of = [], np.full(len(self.counts), -1)
        for thing in self.entities:
            name = thing.get("model", "")
            waits = thing.get("classname") in ("func_wall", "func_explosive", "func_object") and flags(thing) & 1
            if not name.startswith("*") or thing["classname"].startswith("trigger_") or waits:
                continue
            model, origin = self.models[int(name[1:])], vector(thing.get("origin", "0 0 0"))
            faces = self.place_of[model["first_face"]:model["first_face"] + model["faces"]]
            if not len(faces):
                continue
            if origin.any():
                self.points[np.isin(np.repeat(np.arange(len(self.counts)), self.counts), faces)] += origin
                self.dists[faces] += self.normals[faces] @ origin
                self.middles[faces] += origin
            self.thing_of[faces] = len(self.things)
            low, high = model["mins"] + origin, model["maxs"] + origin
            way = travel(thing, model["mins"] + 1, model["maxs"] - 1)                          # (the file's boxes are larger by 1)
            self.things.append(Thing(int(name[1:]), thing, faces, low, high, self.clusters_in(np.minimum(low, low + way), np.maximum(high, high + way)), way))

    def brushes_of(self, number):
        """The brushes of a part of the level: 0 is the level itself, others are Thing.number."""
        out, todo = [], [int(self.models["head"][number])]
        while todo:
            node = todo.pop()
            if node >= 0:
                todo += self.nodes["children"][node].tolist()
            else:
                leaf = self.leaves[-1 - node]
                out.append(self.leaf_brushes[leaf["first_brush"]:leaf["first_brush"] + leaf["brushes"]])
        return np.unique(np.concatenate(out)).astype(int)

    def clusters_in(self, mins, maxs):
        """The clusters that a box touches. None if it is in no cluster at all."""
        out, todo = set(), [0]
        while todo:
            node = todo.pop()
            if node < 0:
                out.add(int(self.leaves["cluster"][-1 - node]))
                continue
            plane, children = self.planes[self.nodes["plane"][node]], self.nodes["children"][node].tolist()
            middle, reach = (mins + maxs) / 2 @ plane["normal"] - plane["dist"], (maxs - mins) / 2 @ np.abs(plane["normal"]) + 1
            todo += children[:1] if middle > reach else children[1:] if middle < -reach else children
        out.discard(-1)
        return np.array(sorted(out)) if out else None
