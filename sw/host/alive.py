"""What goes on in a level of Quake 2 by itself: lights that flicker or are switched, water that moves, animated textures.

    alive = Alive(level, doors)
    alive.move(seconds, low, high)      # the player's box, for the triggers it touches
    alive.time, alive.strengths         # for walk.View

It follows the game's published source, which works these out ten times a second. The surfaces of the water are the game's OpenGL
renderer's: cut into pieces of 64 units, whose corners' texture coordinates sway.
"""

import heapq
import random

import numpy as np

from bsp import CONTENTS_LAVA, CONTENTS_SLIME, CONTENTS_WATER, flags

STEP = 0.1             # the game's own frames: ten a second

# The light styles 1 to 11, a letter for each tenth of a second, over and over: a is dark, m as the light map has it, z about twice that. (0 is steady.)
PATTERNS = {1: "mmnmmommommnonmmonqnmmo", 2: "abcdefghijklmnopqrstuvwxyzyxwvutsrqponmlkjihgfedcba", 3: "mmmmmaaaaammmmmaaaaaabcdefgabcdefg", 4: "mamamamamama",
            5: "jklmnopqrstuvwxyzyxwvutsrqponmlkj", 6: "nmonqnmomnmomomno", 7: "mmmaaaabcdefgmmmmaaaammmaamm", 8: "mmmaaammmaaammmabcdefaaaammmmabcdefmmmaaaa",
            9: "aaaaaaaazzzzzzzz", 10: "mmamammmmammamamaaamammma", 11: "abcdefghijklmnopqrrqponmlkjihgfedcba"}

# What one sees through under water, slime and lava: a colour and how much of it.
TINTS = {CONTENTS_WATER: (0.5, 0.3, 0.2, 0.4), CONTENTS_SLIME: (0.0, 0.1, 0.05, 0.6), CONTENTS_LAVA: (1.0, 0.3, 0.0, 0.6)}

# Things whose textures run through all their pictures, by their spawn flags: twice a second, or ten times.
ANIMATED = {"func_wall": (8, 16), "func_door": (16, 64), "func_explosive": (2, 4), "func_rotating": (64, 128)}


def strength(letter):
    return (ord(letter) - ord("a")) / 12


class Alive:
    """The level's clock and what it sets off. `strengths`: how bright each of the 256 light styles is now. The same `seed` gives the same
    evening: the timers have chance in them."""

    def __init__(self, level, doors=None, seed=1):
        self.level, self.doors, self.time, self.chance = level, doors, 0.0, random.Random(seed)
        self.strengths = level.styles()                                       # those from 32 on are as they are at the start
        self.off = {n for n, entity in enumerate(level.entities) if flags(entity) & 1}
        self._waiting, self._count, self._inside, self._done = [], 0, set(), set()
        self.fired = set()                                                    # the names of what has been set off so far
        self._running = {}                                                    # the timers that are on, and which of what waits is theirs
        self._ramps = []                                                      # lights that change slowly: (start, seconds, from, to, styles)
        self.named = {}
        for n, entity in enumerate(level.entities):
            self.named.setdefault(entity.get("targetname"), []).append(n)
        self.named.pop(None, None)
        self.touch = []                                                       # boxes, and the entity that is set off by them
        for n, entity in enumerate(level.entities):
            kind = entity.get("classname", "")
            if kind == "func_timer" and flags(entity) & 1:
                self._run(n, 1 + float(entity.get("pausetime", 0)) + float(entity.get("delay", 0)) + self._pause(entity), 0.0)
            elif kind == "trigger_always":
                self._later(max(float(entity.get("delay", 0)), 0.2), "fire", entity.get("target"))
            elif kind in ("trigger_once", "trigger_multiple") and entity.get("model", "").startswith("*") and "target" in entity and not flags(entity) & 4:
                box = level.models[int(entity["model"][1:])]
                self.touch.append((box["mins"], box["maxs"], n))
        for thing in level.things:
            if thing.entity["classname"] == "func_button" and "target" in thing.entity:
                self.touch.append((thing.low - 1, thing.high + 1, level.entities.index(thing.entity)))
        self._flicker()

    def move(self, seconds, low=None, high=None):
        """The next `seconds`, with a player whose box is from `low` to `high`."""
        self.time += seconds
        if low is not None:
            inside = {n for bottom, top, n in self.touch if (low < top).all() and (high > bottom).all()}
            for n in sorted(inside - self._inside - self._done):
                entity = self.level.entities[n]
                self._later(float(entity.get("delay", 0)), "fire", entity["target"])
                if entity["classname"] == "trigger_once":
                    self._done.add(n)
            self._inside = inside
        while self._waiting and self._waiting[0][0] <= self.time:
            when, count, what, which = heapq.heappop(self._waiting)
            if what == "fire":
                self._fire(which, when)
            elif self._running.get(which) == count:                           # (else it was switched off since)
                self._fire(self.level.entities[which].get("target"), when)
                self._run(which, self._pause(self.level.entities[which]), when)
        self._flicker()

    def _later(self, seconds, what, which, now=None):
        self._count += 1                                                      # (two at one moment: in the order they were set off)
        heapq.heappush(self._waiting, ((self.time if now is None else now) + seconds, self._count, what, which))

    def _run(self, timer, seconds, now):
        self._later(seconds, "timer", timer, now)
        self._running[timer] = self._count

    def _pause(self, timer):
        """How long until a func_timer goes off again."""
        wait = float(timer.get("wait", 1))
        return max(wait + self.chance.uniform(-1, 1) * min(float(timer.get("random", 0)), wait - STEP), STEP)

    def _fire(self, name, now):
        """Everything that has this name does what it does."""
        self.fired.add(name)
        for n in self.named.get(name, ()):
            entity = self.level.entities[n]
            kind = entity.get("classname", "")
            if kind.startswith("light") and int(entity.get("style", 0)) >= 32:
                self.off ^= {n}
                self.strengths[int(entity["style"])] = 0.0 if n in self.off else 1.0
            elif kind == "trigger_relay":
                self._later(float(entity.get("delay", 0)), "fire", entity.get("target"), now)
            elif kind == "func_timer":                                         # on, or off again
                if self._running.pop(n, None) is None:
                    self._run(n, float(entity.get("delay", 0)), now)
            elif kind == "target_lightramp":
                first, last = (strength(letter) for letter in entity.get("message", "am")[:2])
                styles = [int(self.level.entities[m].get("style", 0)) for m in self.named.get(entity.get("target"), ())]
                self._ramps.append((now, max(float(entity.get("speed", 1)), STEP), first, last, [style for style in styles if style >= 32]))
            elif kind == "func_door" and self.doors:
                self.doors.open(name)

    def _flicker(self):
        tick = int(self.time / STEP + 1e-6)
        for style, pattern in PATTERNS.items():
            self.strengths[style] = strength(pattern[tick % len(pattern)])
        for ramp in self._ramps:
            began, seconds, first, last, styles = ramp
            part = min(max(tick * STEP - began, 0) / seconds, 1)
            self.strengths[styles] = first + (last - first) * part
        self._ramps = [ramp for ramp in self._ramps if tick * STEP - ramp[0] < ramp[1]]


def texture_frames(level, time, offsets):
    """Which picture of its animated textures each of the level's things shows now, and last the level itself. `offsets`: how far each has moved:
    a button that is pressed shows its second two pictures, else its first two."""
    slow, fast = int(2 * time), int(10 * time)
    out = np.zeros(len(level.things) + 1, int)
    out[-1] = slow
    for n, thing in enumerate(level.things):
        kind, how = thing.entity["classname"], flags(thing.entity)
        if kind == "func_button":
            pressed = thing.travel.any() and abs(offsets[n] - thing.travel).max() < 0.1
            out[n] = 2 * pressed + slow % 2
        elif kind in ANIMATED:
            out[n] = slow if how & ANIMATED[kind][0] else fast if how & ANIMATED[kind][1] else 0
    return out


def cut(corners, size=64.0, least=8.0):
    """A convex polygon (rows whose first three numbers are x, y and z) in pieces of at most about `size` units, along planes that all polygons
    share, so that neighbours are cut at the same places; no strip narrower than `least` is cut off."""
    todo, out = [corners], []
    while todo:
        piece = todo.pop()
        low, high = piece[:, :3].min(axis=0), piece[:, :3].max(axis=0)
        at = size * np.floor((low + high) / 2 / size + 0.5)
        axes = np.flatnonzero((high - at >= least) & (at - low >= least))
        if not len(axes):
            out.append(piece)
            continue
        side = piece[:, axes[0]] - at[axes[0]]
        parts = [], []
        for n in range(len(piece)):
            here, there = side[n], side[(n + 1) % len(piece)]
            for part, sign in zip(parts, (1, -1)):
                if here * sign >= 0:
                    part.append(piece[n])
                if here * there < 0:
                    part.append(piece[n] + (piece[(n + 1) % len(piece)] - piece[n]) * (here / (here - there)))
        todo += [np.array(part) for part in parts]
    return out


class Water:
    """The surfaces that sway, in pieces. `points`, and `texels` as they are at rest: one row for each corner of each piece. `first` and
    `pieces`: for each face of the level, which pieces are its (none: it does not sway); `starts` and `counts`: each piece's corners."""

    def __init__(self, level):
        sides = np.array([level.texture_size(name) for name in level.texture_names], float)
        self.first, self.pieces = np.zeros(len(level.counts), int), np.zeros(len(level.counts), int)
        out, self.sides = [], np.empty((0, 2))
        for face in np.flatnonzero(level.warps).tolist():
            rows = slice(level.starts[face], level.starts[face] + level.counts[face])
            size = sides[level.texture[face]]
            pieces = cut(np.concatenate([level.points[rows], level.tex_coords[rows] * size, np.tile(size, (level.counts[face], 1))], axis=1))
            self.first[face], self.pieces[face] = len(out), len(pieces)
            out += pieces
        self.counts = np.array([len(piece) for piece in out], int)
        self.starts = np.cumsum(self.counts) - self.counts
        rows = np.concatenate(out) if out else np.empty((0, 7))
        self.points, self.texels, self.sides = rows[:, :3], rows[:, 3:5], rows[:, 5:7]

    def coordinates(self, time):
        """The texture coordinates at this time: each sways by up to 8 texels, by where the other one is."""
        return (self.texels + 8 * np.sin(self.texels[:, ::-1] / 8 + time)) / self.sides


def tint(level, eye):
    """The colour that all is seen through with the eye there: red, green, blue and how much; None in air."""
    contents = int(level.leaves["contents"][level.leaf(np.asarray(eye, float))])
    return next((color for what, color in TINTS.items() if contents & what), None)
