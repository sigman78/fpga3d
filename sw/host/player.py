"""What the player can walk on and run into in a level (sw/host/bsp.py), and how a player moves in it.

    solids = Solids(level)
    doors, player = Doors(solids), Player(solids, feet)
    player.move(1 / 60, yaw, forward=1)                # and then doors.move(1 / 60, player)

A level's rock is made of brushes: convex bodies, each the space behind all of its planes. A box that moves is a point that moves
against brushes that are larger by the box. All brushes near the player are worked out at once, in numpy: about 1,700 brushes are looked at
for each move, and some dozens of them for each of its parts.

The measures are those of the game, so that its stairs, doors and gaps are as they are meant to be.
"""

import collections

import numpy as np

from bsp import CONTENTS_LADDER, CONTENTS_LAVA, CONTENTS_PLAYERCLIP, CONTENTS_SLIME, CONTENTS_SOLID, CONTENTS_WATER, CONTENTS_WINDOW, flags

STOPS = CONTENTS_SOLID | CONTENTS_WINDOW | CONTENTS_PLAYERCLIP
WET = CONTENTS_WATER | CONTENTS_SLIME | CONTENTS_LAVA

APART = 1 / 32         # what is left between a box and what stops it, or rounding would let it in

Hit = collections.namedtuple("Hit", "part normal inside brush")
Hit.__doc__ = """How far a move got: `part` of it (1: all), then the plane with this normal stopped it (None: nothing did), of this brush.
`inside`: it began inside a brush, which does not count then."""


class Near:
    """Some of the brushes."""

    def __init__(self, solids, brushes):
        self.brushes, first, count = brushes, solids.first[brushes], solids.count[brushes]
        self.starts = np.cumsum(count) - count
        rows = np.repeat(first - self.starts, count) + np.arange(int(count.sum()))
        self.normals, self.dists, self.contents = solids.normals[rows], solids.dists[rows], solids.contents[brushes]
        self.of = np.repeat(np.arange(len(brushes)), count)

    def trace(self, start, way, low, high, stops=STOPS):
        """Move the box from `low` to `high` around `start` by `way`."""
        nothing = Hit(1.0, None, False, -1)
        if not len(self.brushes):
            return nothing
        # How far the box's nearest corner is in front of each plane at the start, and how much nearer it comes.
        there = self.normals @ start + np.where(self.normals < 0, self.normals * high, self.normals * low).sum(axis=1) - self.dists
        falls = -self.normals @ way
        with np.errstate(divide="ignore", invalid="ignore"):
            enters = np.where((falls > 0) & (there >= 0), np.maximum((there - APART) / falls, -0.5), -1.0)
            leaves = np.where((falls < 0) & (there < 0), (there + APART) / falls, 1.0)       # (both negative: when it comes out)
        enters = np.where((there >= 0) & (falls <= 0), 2.0, enters)                             # in front of it, and not coming nearer: never in
        into, out = np.maximum.reduceat(enters, self.starts), np.minimum.reduceat(leaves, self.starts)
        solid = self.contents & stops != 0
        begins_in = solid & (np.maximum.reduceat(there, self.starts) < 0)
        hit = solid & ~begins_in & (into < out) & (into < 1)
        if not hit.any():
            return nothing._replace(inside=bool(begins_in.any()))
        brush = int(np.argmin(np.where(hit, into, 9.0)))
        side = self.starts[brush] + int(np.argmax(enters[self.of == brush]))
        return Hit(max(float(into[brush]), 0.0), self.normals[side], bool(begins_in.any()), int(self.brushes[brush]))

    def touching(self, place, low, high, stops=STOPS):
        """The numbers of the brushes that the box is in."""
        if not len(self.brushes):
            return self.brushes
        there = self.normals @ place + np.where(self.normals < 0, self.normals * high, self.normals * low).sum(axis=1) - self.dists
        return self.brushes[(np.maximum.reduceat(there, self.starts) < 0) & (self.contents & stops != 0)]


class Solids:
    """All brushes of a level: of what stands still, and of the things that can move or go away."""

    def __init__(self, level):
        self.level = level
        self.first, self.count, self.contents = (level.brushes[name].astype(int) for name in ("first", "count", "contents"))
        self.normals, self.dists = level.side_planes["normal"].astype(float), level.side_planes["dist"].astype(float)
        self.there = np.zeros(len(self.first), bool)
        self.there[level.brushes_of(0)] = True
        self.owner = np.full(len(self.first), -1)
        self.offsets, self.gone = np.zeros((len(level.things), 3)), np.zeros(len(level.things), bool)
        for n, thing in enumerate(level.things):
            brushes = level.brushes_of(thing.number)
            self.owner[brushes], self.there[brushes] = n, True
            self._shift(n, np.array([float(part) for part in thing.entity.get("origin", "0 0 0").split()]))
        # Every brush's box: the game's compiler gives each a plane on all six sides (or it has no end there).
        self.low, self.high = np.full((len(self.first), 3), -np.inf), np.full((len(self.first), 3), np.inf)
        of = np.repeat(np.arange(len(self.first)), self.count)
        self.rows = np.repeat(self.first - (np.cumsum(self.count) - self.count), self.count) + np.arange(len(of))
        for axis in range(3):
            for bounds, sign in ((self.high, 1), (self.low, -1)):
                flat = self.normals[self.rows, axis] * sign > 0.9999
                bounds[of[flat], axis] = sign * self.dists[self.rows[flat]]

    def _sides(self, n):
        brushes = np.flatnonzero(self.owner == n)
        return brushes, np.concatenate([np.arange(self.first[brush], self.first[brush] + self.count[brush]) for brush in brushes] or [np.empty(0, int)])

    def _shift(self, n, way):
        rows = self._sides(n)[1]
        self.dists[rows] += self.normals[rows] @ way

    def place(self, n, offset):
        """Put a thing `offset` away from where it is at the start."""
        way = np.asarray(offset, float) - self.offsets[n]
        self._shift(n, way)
        brushes = self._sides(n)[0]
        self.low[brushes] += way
        self.high[brushes] += way
        self.offsets[n] = offset

    def remove(self, n):
        self.gone[n] = True
        self.there[self.owner == n] = False

    def near(self, low, high):
        """The brushes that have something in this box."""
        return Near(self, np.flatnonzero(self.there & (self.low < high).all(axis=1) & (self.high > low).all(axis=1)))


class Player:
    """A player's feet, 24 below `place`, and the speed. `eye` is where the eye is."""

    SPEED, JUMP, GRAVITY, STEP, CLIMB = 300.0, 270.0, 800.0, 18.0, 200.0
    LOW = np.array([-16.0, -16, -24])
    TALL, SMALL = np.array([16.0, 16, 32]), np.array([16.0, 16, 4])                             # the box's top corner, standing and crouched
    LONGEST = 0.02                                                                              # seconds that are worked out at once

    def __init__(self, solids, place):
        self.solids, self.place, self.speed = solids, np.array(place, float), np.zeros(3)
        self.ground = False
        self.crouched, self.wet, self.on_ladder = False, 0, False
        self.view, self.lag = 22.0, 0.0                                                         # the eye's height, and how far it is behind on a stair
        self._jumped = False

    @property
    def high(self):
        return self.SMALL if self.crouched else self.TALL

    @property
    def eye(self):
        return self.place + (0, 0, self.view + self.lag)

    def move(self, seconds, yaw, forward=0.0, right=0.0, jump=False, crouch=False, pitch=0.0):
        """`forward` and `right` from -1 to 1, along `yaw`; in water and on ladders, `pitch` counts too."""
        while seconds > 1e-9:
            part = min(seconds, self.LONGEST)
            self._move(part, yaw, pitch, forward, right, jump, crouch)
            seconds -= part

    def _move(self, seconds, yaw, pitch, forward, right, jump, crouch):
        reach = 40 + np.abs(self.speed) * seconds
        near = self.solids.near(self.place + self.LOW - reach, self.place + self.TALL + reach)
        self._crouch(near, crouch)
        self._look_around(near, yaw)
        a, b = np.radians(yaw), np.radians(pitch)
        ahead, aside = np.array([np.cos(a), np.sin(a), 0]), np.array([np.sin(a), -np.cos(a), 0])
        swims = self.wet >= 2
        if swims:
            ahead = ahead * np.cos(b) + (0, 0, np.sin(b))
        wish = ahead * forward + aside * right
        if swims:
            wish = wish + (0, 0, int(jump) - int(crouch))
            if not wish.any():
                wish = np.array([0, 0, -0.2])                                                   # sinks slowly
        length = np.linalg.norm(wish)
        wish, fast = wish / max(length, 1e-9), min(length, 1.0) * self.SPEED * (0.5 if swims else 1 / 3 if self.crouched and self.ground else 1)

        # Rubbing slows down, on the ground and in water; then the keys speed up towards where they point.
        now = np.linalg.norm(self.speed)
        if (self.ground or swims or self.on_ladder) and now:
            self.speed *= max(now - (max(now, 100.0) * 6 if self.ground or self.on_ladder else now * self.wet) * seconds, 0) / now
        missing = fast - self.speed @ wish
        if missing > 0:
            self.speed += min((10 if self.ground or swims or self.on_ladder else 1) * seconds * fast, missing) * wish

        if jump and not self._jumped and self.ground and not swims:
            self.speed[2], self.ground = max(self.speed[2] + self.JUMP, self.JUMP), False
        self._jumped = jump
        if self.on_ladder:
            climb = forward if pitch > -15 else -abs(forward)                                   # looking down: down, whichever way
            up = self.CLIMB * (1 if jump else climb or -int(crouch))
            self.speed[2], self.ground = up, self.ground and up <= 0
        elif self.ground:
            self.speed[2] = min(self.speed[2], 0)
        if not (self.ground or swims or self.on_ladder):
            self.speed[2] -= self.GRAVITY * seconds

        before = self.place[2]
        was_on_ground = self.ground
        self._walk(near, seconds)
        self._look_around(near, yaw)
        # The eye follows a stair in a tenth of a second.
        if was_on_ground and self.ground and abs(self.place[2] - before) > 2:
            self.lag = float(np.clip(self.lag - (self.place[2] - before), -2 * self.STEP, 2 * self.STEP))
        self.lag -= np.sign(self.lag) * min(abs(self.lag), 180 * seconds)
        goal = -2.0 if self.crouched else 22.0
        self.view += float(np.clip(goal - self.view, -200 * seconds, 200 * seconds))

    def _crouch(self, near, wanted):
        if wanted:
            self.crouched = True
        elif self.crouched and not len(near.touching(self.place, self.LOW, self.TALL)):
            self.crouched = False

    def _look_around(self, near, yaw):
        """What is below, how deep in water, and whether there is a ladder ahead."""
        below = near.trace(self.place, np.array([0, 0, -0.25]), self.LOW, self.high)
        self.ground = below.normal is not None and below.normal[2] >= 0.7 and self.speed[2] <= 180
        self.wet = 0
        for height in (self.LOW[2] + 1, (self.LOW[2] + self.view) / 2, self.view):
            if not len(near.touching(self.place + (0, 0, height), np.zeros(3), np.zeros(3), WET)):
                break
            self.wet += 1
        a = np.radians(yaw)
        self.on_ladder = near.trace(self.place, np.array([np.cos(a), np.sin(a), 0]), self.LOW, self.high, CONTENTS_LADDER).normal is not None

    def _slide(self, near, place, speed, seconds):
        """Move, and along what is in the way. Returns the place and the speed at the end."""
        first, walls = speed.copy(), []
        for _ in range(4):
            if not speed.any():
                break
            hit = near.trace(place, speed * seconds, self.LOW, self.high)
            place = place + speed * seconds * hit.part
            if hit.normal is None:
                break
            seconds *= 1 - hit.part
            walls.append(hit.normal)
            for wall in walls:
                slid = speed - wall * (speed @ wall) * 1.001
                if all(slid @ other >= -1e-3 * max(np.linalg.norm(slid), 1) for other in walls):
                    break
            else:
                if len(walls) != 2:
                    return place, np.zeros(3)                                                   # in a corner
                along = np.cross(*walls)
                along /= max(np.linalg.norm(along), 1e-9)
                slid = along * (along @ speed)
            speed = slid
            if speed @ first <= 0:                                                              # never back, or it would tremble in corners
                return place, np.zeros(3)
        return place, speed

    def _walk(self, near, seconds):
        """Slide; and once more from a step higher, and take what gets farther."""
        start, speed = self.place, self.speed
        flat, after = self._slide(near, start, speed, seconds)
        self.place, self.speed = flat, after
        if not (self.ground or self.wet >= 2) or not speed[:2].any():
            return
        up = near.trace(start, np.array([0, 0, self.STEP]), self.LOW, self.high).part * self.STEP
        raised, after_up = self._slide(near, start + (0, 0, up), speed, seconds)
        down = near.trace(raised, np.array([0, 0, -up - (self.STEP if self.ground else 0)]), self.LOW, self.high)
        # (Down by more than up: a stair that leads down is walked, not fallen.)
        if down.normal is None or down.normal[2] < 0.7:
            return
        raised = raised + (0, 0, (-up - (self.STEP if self.ground else 0)) * down.part)
        far = lambda place: ((place - start)[:2] ** 2).sum()  # noqa: E731
        if far(raised) > far(flat) + 1e-6 or (self.ground and raised[2] < flat[2] and far(raised) >= far(flat) - 1e-6):
            self.place, self.speed = raised, np.array([*after_up[:2], 0.0])


class Doors:
    """What opens. A door opens when the player is near it or, if it has a name, when something that has it as its target is touched: a button, or a
    trigger. It stays open for a time. Glass and boxes that must be shot in the game break when they are touched, since there is nothing to shoot with."""

    REACH = np.array([60.0, 60, 8])

    def __init__(self, solids):
        self.solids, level = solids, solids.level
        self.things = level.things
        self.length = np.array([np.linalg.norm(thing.travel) for thing in self.things])
        self.speed = np.array([float(thing.entity.get("speed", 40 if thing.entity["classname"] == "func_button" else 100)) for thing in self.things])
        self.wait = np.array([float(thing.entity.get("wait", 3)) for thing in self.things])
        self.wait[self.wait < 0] = np.inf
        self.at, self.until, self.time = np.zeros(len(self.things)), np.full(len(self.things), -1.0), 0.0       # how far open; when it closes
        # What the player touches: a box, and what then opens.
        self.touch = []
        doors = [n for n, thing in enumerate(self.things) if thing.entity["classname"] == "func_door"]
        for n, thing in enumerate(self.things):
            name, target = thing.entity["classname"], thing.entity.get("target")
            if name == "func_door" and "targetname" not in thing.entity:
                team = [m for m in doors if m == n or thing.entity.get("team") is not None and self.things[m].entity.get("team") == thing.entity["team"]]
                self.touch.append((thing.low - self.REACH, thing.high + self.REACH, team))
            elif name == "func_button":
                self.touch.append((thing.low - 1, thing.high + 1, [n] + self.named(target)))
            elif name == "func_explosive":
                self.touch.append((thing.low - 1, thing.high + 1, [n]))
        for entity in level.entities:
            if entity.get("classname", "").startswith("trigger_") and entity.get("model", "").startswith("*") and self.named(entity.get("target")) and not flags(entity) & 4:
                box = level.models[int(entity["model"][1:])]
                self.touch.append((box["mins"], box["maxs"], self.named(entity["target"])))

    def named(self, name):
        return [n for n, thing in enumerate(self.things) if name is not None and thing.entity["classname"] == "func_door" and thing.entity.get("targetname") == name]

    def open(self, name):
        """Open the doors that have this name."""
        for n in self.named(name):
            self.until[n] = self.time + self.wait[n]

    def move(self, seconds, player=None, place=None):
        """The next `seconds`, with the player where it is now; or only somebody at `place`, whom nothing pushes."""
        self.time += seconds
        place = player.place if player else np.asarray(place, float)
        low, high = place + Player.LOW, place + (player.high if player else Player.TALL)
        for bottom, top, opens in self.touch:
            if (low < top).all() and (high > bottom).all():
                for n in opens:
                    if self.things[n].entity["classname"] == "func_explosive":
                        self.solids.remove(n)
                    self.until[n] = self.time + self.wait[n]
        goal = np.where(self.until >= self.time, self.length, 0)
        for n in np.flatnonzero(goal != self.at):
            was, self.at[n] = self.at[n], self.at[n] + np.clip(goal[n] - self.at[n], -self.speed[n] * seconds, self.speed[n] * seconds)
            self._place(n)
            if player and self._in_the_way(n, player):
                pushed, way = player.place, self.things[n].travel / self.length[n] * (self.at[n] - was)
                player.place = pushed + way
                if len(self.solids.near(player.place + player.LOW, player.place + player.high).touching(player.place, player.LOW, player.high)):
                    player.place, self.at[n] = pushed, was                                      # no room: the door waits
                    self._place(n)

    def _in_the_way(self, n, player):
        near = self.solids.near(player.place + player.LOW, player.place + player.high)
        return (self.solids.owner[near.touching(player.place, player.LOW, player.high)] == n).any()

    def _place(self, n):
        self.solids.place(n, self.things[n].travel / self.length[n] * self.at[n])
