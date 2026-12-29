"""Ways through a level: recorded, played again, or found by a program that walks there itself; and what a ride along one says about speed and lag.

    route = Route.load("sw/host/routes/demo1.txt")
    eye, yaw, pitch = route.at(12.5)                   # after 12.5 seconds

A route is where the eye was and where it looked, 30 times a second. So it stays the same when the player's movements are changed.
"""

import heapq

import numpy as np

from player import Doors, Player, Solids

RATE = 30                                              # of what is kept: a frame between two of them is worked out


class Route:
    def __init__(self, times, eyes, angles):
        """`angles`: yaw and pitch in degrees; a yaw may go on past 360, and does not jump."""
        self.times, self.eyes, self.angles = np.asarray(times, float), np.asarray(eyes, float), np.asarray(angles, float).copy()
        self.angles[:, 0] = np.unwrap(self.angles[:, 0], period=360)

    @property
    def seconds(self):
        return float(self.times[-1])

    def at(self, seconds):
        eye = np.array([np.interp(seconds, self.times, self.eyes[:, n]) for n in range(3)])
        yaw, pitch = (float(np.interp(seconds, self.times, self.angles[:, n])) for n in range(2))
        return eye, yaw % 360, pitch

    def save(self, path, title):
        when = np.arange(0, self.seconds + 0.5 / RATE, 1 / RATE)
        with open(path, "w") as file:
            file.write(f"# {title}\n# {RATE} lines a second: x y z of the eye, yaw, pitch\n")
            for eye, yaw, pitch in map(self.at, when):
                file.write(" ".join(f"{part:.1f}" for part in (*eye, yaw, pitch)) + "\n")

    @classmethod
    def load(cls, path):
        table = np.loadtxt(path, ndmin=2)
        if len(table) < 2 or table.shape[1] != 5:
            raise ValueError(f"{path} is not a route")
        return cls(np.arange(len(table)) / RATE, table[:, :3], table[:, 3:])


# ---- speed and lag -------------------------------------------------------------------
def lags(looked, lit):
    """The input latency (from a key press to its frame on the screen), for keys pressed at any time. `looked`: when each frame looked at the keys; `lit`: when its picture came on the
    screen. A key pressed between two looks is seen by the second. Returns the lags and how often each is, as np.percentile's `weights`-like arrays."""
    looked, lit = np.asarray(looked), np.asarray(lit)
    gaps = np.diff(looked)
    parts = (np.arange(8) + 0.5) / 8
    return (lit[1:, None] - looked[1:, None] + gaps[:, None] * parts).ravel(), np.repeat(gaps / 8, 8)


def percentile(values, weights, percent):
    order = np.argsort(values)
    total = np.cumsum(np.asarray(weights)[order])
    return float(np.asarray(values)[order][np.searchsorted(total, percent / 100 * total[-1])])


# ---- a program that walks --------------------------------------------------------------
GRID = 32
AHEAD = 90.0                                           # it walks towards the point so far ahead on its way


class Explorer:
    """Finds where a player can walk to, on a grid of 32 units, and walks there with the player's own movements."""

    DROP = 200.0                                       # deeper it does not jump

    def __init__(self, level):
        """Doors are open and what breaks is broken: they will be, when it gets there."""
        self.level = level
        self.solids = Solids(level)
        for n, thing in enumerate(level.things):
            if thing.entity["classname"] in ("func_door", "func_explosive"):
                self.solids.remove(n)

    def ground(self, place, drop=DROP):
        """Where somebody lands who is let go at `place`; None: too deep, on a steep slope, or in a wall."""
        near = self.solids.near(place + Player.LOW - (0, 0, drop + 1), place + Player.TALL)
        hit = near.trace(place, np.array([0, 0, -drop]), Player.LOW, Player.TALL)
        return None if hit.inside or hit.normal is None or hit.normal[2] < 0.7 else place - (0, 0, drop * hit.part)

    def step(self, place, way):
        """From `place` by `way` over the ground, up at most a step. None if that does not go."""
        reach = np.abs(way) + (1, 1, 20)
        near = self.solids.near(place + Player.LOW - reach, place + Player.TALL + reach)
        up = np.array([0, 0, 18.0 * near.trace(place, np.array([0, 0, 18.0]), Player.LOW, Player.TALL).part])
        if near.trace(place + up, way, Player.LOW, Player.TALL).normal is not None:
            return None
        return self.ground(place + up + way)

    def explore(self, start, most=20000):
        """All that can be reached from `start`: {key: (place, [keys of where one can go from there])}, and the key of the start."""
        key = lambda place: (round(place[0] / GRID), round(place[1] / GRID), round(place[2] / 24))  # noqa: E731
        start = self.ground(np.array(start, float))
        found, todo = {key(start): (start, [])}, [key(start)]
        while todo and len(found) < most:
            place, nexts = found[here := todo.pop()]
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1)):
                goal = np.array([(round(place[0] / GRID) + dx) * GRID, (round(place[1] / GRID) + dy) * GRID, place[2]], float)
                there = self.step(place, goal - place)
                if there is None:
                    continue
                name = key(there)
                if name not in found:
                    found[name] = (there, [])
                    todo.append(name)
                if name != here:
                    nexts.append(name)
        return found, key(start)

    @staticmethod
    def way(found, start, goals):
        """The shortest way from `start` to the nearest of `goals`, as keys; None if there is none."""
        best, came, todo = {start: 0.0}, {}, [(0.0, start)]
        while todo:
            cost, here = heapq.heappop(todo)
            if here in goals:
                out = [here]
                while out[-1] != start:
                    out.append(came[out[-1]])
                return out[::-1]
            if cost > best[here]:
                continue
            for there in found[here][1]:
                # (Not close along edges: a place with few ways on costs more.)
                more = cost + float(np.linalg.norm(found[there][0] - found[here][0])) * (1 + 0.15 * (8 - min(len(found[there][1]), 8)))
                if more < best.get(there, np.inf):
                    best[there], came[there] = more, here
                    heapq.heappush(todo, (more, there))
        return None

    @staticmethod
    def reached(found, start):
        """All keys that one can get to from this one. (Not all lead back: one can jump down where one cannot climb up.)"""
        out, todo = {start}, [start]
        while todo:
            fresh = set(found[todo.pop()][1]) - out
            out |= fresh
            todo += fresh
        return out

    def tour(self, start, places):
        """A way from `start` past those of `places` that can be reached, to the nearest next, but first to those from where one can still get to most of the
        others; as points on the ground, and the places passed."""
        found, here = self.explore(start)
        spots = {}
        for number, place in enumerate(places):
            near = [(float(np.linalg.norm(point - place)), key) for key, (point, _nexts) in found.items() if abs(point[2] - place[2]) < 48]
            if near and min(near)[0] < 48:
                spots.setdefault(min(near)[1], []).append(number)
        points, passed = [found[here][0]], []
        beyond = {key: self.reached(found, key) for key in spots}
        while True:
            left = {key: len(beyond[key] & spots.keys()) for key in self.reached(found, here) & spots.keys()}
            if not left:
                break
            way = self.way(found, here, {key for key in left if left[key] == max(left.values())})
            points += [found[key][0] for key in way[1:]]
            here = way[-1]
            passed += spots.pop(here)
        return np.array(points), passed

    def walk(self, points, yaw, tick=1 / 60, turn=200.0, patience=3.0):
        """Walk along `points` as a player does with keys and mouse, doors and all. Returns the Route, and what part of the way it came."""
        solids = Solids(self.level)
        player, doors = Player(solids, points[0]), Doors(solids)
        along = np.append(0, np.cumsum(np.linalg.norm(np.diff(points[:, :2], axis=0), axis=1)))
        spot = lambda far: np.array([np.interp(far, along, points[:, n]) for n in range(3)])  # noqa: E731
        times, eyes, angles, far, stuck, pitch = [0.0], [player.eye], [(yaw, 0.0)], 0.0, 0.0, 0.0
        while far < along[-1] - 24 and stuck < patience:
            # The point of the way that is nearest, a little ahead of the last one.
            some = far + np.arange(0, 60, 4.0)
            nearest = float(some[np.argmin([((spot(one) - player.place)[:2] ** 2).sum() for one in some])])
            stuck = 0.0 if nearest > far else stuck + tick
            far = nearest
            goal = spot(min(far + (AHEAD if stuck < 0.5 else 20), along[-1])) - player.place
            wanted = np.degrees(np.arctan2(goal[1], goal[0]))
            off = (wanted - yaw + 180) % 360 - 180
            yaw += float(np.clip(6 * off * tick, -turn * tick, turn * tick))
            look = spot(min(far + 250, along[-1]))[2] - player.place[2]
            pitch += float(np.clip(np.degrees(np.arctan2(look, 250)) * 0.7 - pitch, -40 * tick, 40 * tick))
            # It walks towards the goal wherever it looks, slower in sharp turns.
            a = np.radians(off)
            player.move(tick, yaw, forward=np.cos(a), right=-np.sin(a), jump=stuck > 1, pitch=pitch)
            doors.move(tick, player)
            times.append(times[-1] + tick)
            eyes.append(player.eye)
            angles.append((yaw, pitch))
        return Route(times, eyes, angles), min((far + 24) / along[-1], 1.0)
