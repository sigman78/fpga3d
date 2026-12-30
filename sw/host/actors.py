"""What stands in a level of Quake 2: monsters, dead soldiers, barrels, and what can be picked up. Each is a model of triangles (.md2) with
the poses of its movements, drawn between two of them, and lit by the light on the floor below it.

    actors = Actors(level, solids)
    data = actors.pose(which, time, strengths)       # for those that are seen: vertices for a gpu.Buffer
"""

import io
import struct
import zlib

import numpy as np

from bsp import LIT, flags, vector

POSES = 10             # poses a second

# What each kind of thing looks like: the model, which of its skins, the pose it begins with and how many follow it before they start again. (The monsters': standing.)
MONSTERS = {
    "monster_soldier_light": ("monsters/soldier", 0, "stand101", 30), "monster_soldier": ("monsters/soldier", 2, "stand101", 30),
    "monster_soldier_ss": ("monsters/soldier", 4, "stand101", 30), "monster_infantry": ("monsters/infantry", 0, "stand50", 22),
    "monster_gunner": ("monsters/gunner", 0, "stand01", 30), "monster_tank": ("monsters/tank", 0, "stand01", 30),
    "monster_berserk": ("monsters/berserk", 0, "stand1", 5), "monster_flyer": ("monsters/flyer", 0, "stand01", 45),
    "monster_parasite": ("monsters/parasite", 0, "stand01", 17), "misc_explobox": ("objects/barrels", 0, 0, 1),
    "misc_banner": ("objects/banner", 0, 0, 16), "misc_deadsoldier": ("deadbods/dude", 0, 0, 1)}
FLOATING = ("monster_flyer", "misc_banner", "misc_deadsoldier")            # these stay where the file puts them; the others fall to the floor
DEAD = (2, 4, 8, 16, 32)                                                    # a dead soldier's spawn flags, for its poses from the second on

TURNING = {                                                                 # these turn round and round
    "item_armor_body": "items/armor/body", "item_armor_combat": "items/armor/combat", "item_armor_jacket": "items/armor/jacket",
    "item_armor_shard": "items/armor/shard", "item_quad": "items/quaddama", "item_invulnerability": "items/invulner", "item_silencer": "items/silencer",
    "item_breather": "items/breather", "item_enviro": "items/enviro", "item_ancient_head": "items/c_head", "item_adrenaline": "items/adrenal",
    "item_bandolier": "items/band", "item_pack": "items/pack", "key_data_cd": "items/keys/data_cd", "key_power_cube": "items/keys/power",
    "key_pyramid": "items/keys/pyramid", "key_data_spinner": "items/keys/spinner", "key_pass": "items/keys/pass", "key_blue_key": "items/keys/key",
    "key_red_key": "items/keys/red_key", "weapon_shotgun": "weapons/g_shotg", "weapon_supershotgun": "weapons/g_shotg2",
    "weapon_machinegun": "weapons/g_machn", "weapon_chaingun": "weapons/g_chain", "weapon_grenadelauncher": "weapons/g_launch",
    "weapon_rocketlauncher": "weapons/g_rocket", "weapon_hyperblaster": "weapons/g_hyperb", "weapon_railgun": "weapons/g_rail", "weapon_bfg": "weapons/g_bfg"}
LYING = {
    "ammo_shells": "items/ammo/shells/medium", "ammo_bullets": "items/ammo/bullets/medium", "ammo_cells": "items/ammo/cells/medium",
    "ammo_grenades": "items/ammo/grenades/medium", "ammo_rockets": "items/ammo/rockets/medium", "ammo_slugs": "items/ammo/slugs/medium",
    "item_health": "items/healing/medium", "item_health_small": "items/healing/stimpack", "item_health_large": "items/healing/large",
    "item_health_mega": "items/mega_h"}


class Model:
    """An .md2 file. `triangles`: three corners each; `vertex` and `uv`: which of a pose's vertices a corner is, and where in the skin."""

    HEAD = ("version", "skin_width", "skin_height", "pose_size", "skins", "vertices", "uvs", "triangles", "commands", "poses",
            "at_skins", "at_uvs", "at_triangles", "at_poses", "at_commands", "end")
    VERTEX = np.dtype([("place", "u1", 3), ("normal", "u1")])

    def __init__(self, data):
        if data[:4] != b"IDP2":
            raise ValueError("not a model of Quake 2 (.md2)")
        self.data, head = data, dict(zip(self.HEAD, struct.unpack_from("<16i", data, 4)))
        if head["version"] != 8:
            raise ValueError(f"a model of version {head['version']}, not 8")
        self.head = head
        name = lambda at, size: data[at:at + size].split(b"\0")[0].decode("latin1")  # noqa: E731
        self.skins = [name(head["at_skins"] + 64 * n, 64) for n in range(head["skins"])]
        self.poses = [name(head["at_poses"] + head["pose_size"] * n + 24, 16) for n in range(head["poses"])]
        table = np.frombuffer(data, "<u2", 6 * head["triangles"], head["at_triangles"]).reshape(-1, 2, 3).astype(int)
        pairs = np.stack([table[:, 0].ravel(), table[:, 1].ravel()], axis=1)
        corners, which = np.unique(pairs, axis=0, return_inverse=True)
        self.vertex, self.triangles = corners[:, 0], which.reshape(-1, 3)
        uvs = np.frombuffer(data, "<i2", 2 * head["uvs"], head["at_uvs"]).reshape(-1, 2)
        self.uv = (uvs[corners[:, 1]] + 0.5) / (head["skin_width"], head["skin_height"])
        self._made = {}

    def pose(self, number):
        """The corners of a pose, and which way the surface looks there: two arrays of x, y and z."""
        if number not in self._made:
            head = self.head
            at = head["at_poses"] + head["pose_size"] * number
            scale, move = np.frombuffer(self.data, "<f4", 6, at).reshape(2, 3)
            places = np.frombuffer(self.data, self.VERTEX, head["vertices"], at + 40)["place"] * scale + move
            a, b, c = (places[self.vertex[self.triangles[:, n]]] for n in range(3))
            across = np.cross(c - a, b - a)                                   # (the corners go round clockwise, seen from outside)
            normals = np.zeros((head["vertices"], 3))
            for n in range(3):
                np.add.at(normals, self.vertex[self.triangles[:, n]], across)
            normals /= np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-9)
            self._made[number] = places[self.vertex], normals[self.vertex]
        return self._made[number]


def skin(pak, path):
    """A skin as an array of height x width x 3 bytes. One that is not in the file is a grey."""
    if path not in pak:
        return np.full((64, 64, 3), 128, np.uint8)
    from PIL import Image
    return np.asarray(Image.open(io.BytesIO(pak[path])).convert("RGB"))


class Actors:
    """All that stands in the level. A row for each: `places`, `yaws`, `clusters` (of each cluster, whether it is there), `low` and `high` (its box), `model` and `skin` (numbers
    in `models` and `skins`), `waits` (the name by which it is called, if it is not there before; else None). `triangles`: those of all models, one after the other; `first` and `count`: which are a model's."""

    def __init__(self, level, solids):
        self.level, pak = level, level.pak
        self.models, self.skins, numbers, skins = [], [], {}, {}
        rows = []
        for entity in level.entities:
            kind = entity.get("classname", "")
            path, skin_number, start, poses = MONSTERS.get(kind) or (TURNING.get(kind) or LYING.get(kind), 0, 0, 1)
            if path is None or f"models/{path}/tris.md2" not in pak or "origin" not in entity:
                continue
            if path not in numbers:
                numbers[path] = len(self.models)
                self.models.append(Model(pak[f"models/{path}/tris.md2"]))
            model = self.models[numbers[path]]
            if kind == "misc_deadsoldier":
                start = next((n + 1 for n, flag in enumerate(DEAD) if flags(entity) & flag), 0)
            elif isinstance(start, str):
                start = model.poses.index(start)
            picture = model.skins[skin_number]
            if picture not in skins:
                skins[picture] = len(self.skins)
                self.skins.append(picture)
            place = vector(entity["origin"])
            if kind not in FLOATING:
                place = self._floor(solids, place, kind)
            rows.append((numbers[path], skins[picture], place, float(entity.get("angle", 0)), start, poses, kind in TURNING,
                         entity.get("targetname", "") if flags(entity) & (2 if kind.startswith("monster_") else kind.startswith(("item_", "weapon_", "ammo_", "key_"))) else None))
        self.count = len(rows)
        self.model, self.skin = np.array([row[0] for row in rows], int), np.array([row[1] for row in rows], int)
        self.places, self.yaws = np.array([row[2] for row in rows], float).reshape(-1, 3), np.array([row[3] for row in rows])
        self.start, self.poses = np.array([row[4] for row in rows], int), np.array([row[5] for row in rows], int)
        self.turning = np.array([row[6] for row in rows], bool)
        self.waits, self.there = [row[7] for row in rows], np.array([row[7] is None for row in rows], bool)
        self.behind = np.array([zlib.crc32(f"{n}".encode()) % 1000 / 1000 for n in range(self.count)]) * self.poses     # so that they do not all move alike
        self.sizes = np.array([len(model.triangles) for model in self.models], int)
        self.first = np.cumsum(self.sizes) - self.sizes
        self.triangles = np.concatenate([model.triangles for model in self.models]) if rows else np.empty((0, 3), int)
        # A ball that holds it in each pose and direction, for whether it is in view; and the clusters its box touches.
        self.middle, self.radius, self.clusters = np.zeros((self.count, 3)), np.zeros(self.count), np.zeros((self.count, level.clusters), bool)
        self.lights, self.styles = np.zeros((self.count, 4, 3)), np.full((self.count, 4), 255)
        for n in range(self.count):
            every = np.concatenate([self.models[self.model[n]].pose(self.start[n] + k)[0] for k in range(self.poses[n])])
            low, high = every.min(axis=0), every.max(axis=0)
            far = np.hypot(*np.maximum(-low, high)[:2])
            self.middle[n] = self.places[n] + (0, 0, (low[2] + high[2]) / 2)
            self.radius[n] = np.hypot(far, (high[2] - low[2]) / 2)
            box = np.array([min(far, 16.0), min(far, 16.0), 0])
            touched = level.clusters_in(self.places[n] - box + (0, 0, low[2]), self.places[n] + box + (0, 0, high[2]))
            self.clusters[n, slice(None) if touched is None else touched] = True
            self.lights[n], self.styles[n] = level.light_below(self.places[n])

    @staticmethod
    def _floor(solids, place, kind):
        """Where it comes to lie: it falls until its box touches something."""
        low, high = ((-16, -16, -24), (16, 16, 32)) if kind.startswith("monster_") else ((-16, -16, 0), (16, 16, 40)) if kind == "misc_explobox" else ((-15,) * 3, (15,) * 3)
        low, high, start, way = np.array(low, float), np.array(high, float), place + (0, 0, 1), np.array([0.0, 0, -256])
        hit = solids.near(start + low + way, start + high).trace(start, way, low, high)
        return place if hit.normal is None or hit.part <= 0 else start + way * hit.part

    def seen(self, seen, eye, planes):
        """The numbers of those that may be in view: in a cluster that is seen (`seen`: of each, whether it is), and not outside one of the `planes` through the eye."""
        ahead = ((self.middle - eye) @ planes.T > -self.radius[:, None]).all(axis=1)
        return np.flatnonzero(self.there & ahead & (self.clusters & seen).any(axis=1))

    def call(self, names):
        """Those that wait for one of these names come."""
        for n, name in enumerate(self.waits):
            self.there[n] = name is None or name in names

    def pose(self, which, time, strengths):
        """Those with these numbers as they are at `time`: a gpu.Buffer's position, uv0, and light, 0 to 1 (1: twice as bright as the skin), one after the other,
        and where in it each one begins."""
        places, uvs, lights, starts, total = [], [], [], [], 0
        for n in which.tolist():
            model, at = self.models[self.model[n]], time * POSES + self.behind[n]
            now, part = int(at) % self.poses[n], at % 1
            place, normal = model.pose(self.start[n] + now)
            if self.poses[n] > 1:
                place2, normal2 = model.pose(self.start[n] + (now + 1) % self.poses[n])
                place, normal = place + (place2 - place) * part, normal + (normal2 - normal) * part
            yaw = np.radians(time * 100 if self.turning[n] else self.yaws[n])
            turn = np.array([(np.cos(yaw), np.sin(yaw), 0), (-np.sin(yaw), np.cos(yaw), 0), (0, 0, 1)])
            # Its light is that of the floor below; what looks up and to the front gets up to twice that, what looks away a little less.
            facing = normal @ (np.array([1, 0, 1]) / np.sqrt(2))
            light = (self.lights[n] * strengths[self.styles[n]][:, None]).sum(axis=0) / 255
            lights.append(np.clip(light * np.where(facing < 0, 1 + 0.3 * facing, 1 + facing)[:, None], 0, 1))
            places.append(place @ turn + self.places[n])
            uvs.append(model.uv)
            starts.append(total)
            total += len(place)
        return {"position": np.concatenate(places), "uv0": np.concatenate(uvs), "light": np.concatenate(lights)}, starts
