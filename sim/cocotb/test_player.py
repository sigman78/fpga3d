"""player.py and route.py: what a box runs into, how a player walks, doors, routes, and lag, in levels made here from boxes."""

import random
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "sw" / "host"))

import bsp  # noqa: E402
import route  # noqa: E402
from player import APART, STOPS, Doors, Player, Solids  # noqa: E402

BRUSH, SIDE = [("first", int), ("count", int), ("contents", int)], [("normal", float, 3), ("dist", float)]
TICK = 1 / 60


def box(low, high, contents=bsp.CONTENTS_SOLID, cut=None):
    """A brush: its planes; `cut`: one more, (normal, dist)."""
    planes = [(np.eye(3)[axis] * sign, (high if sign > 0 else -np.array(low))[axis]) for axis in range(3) for sign in (1, -1)]
    if cut:
        planes.append((np.array(cut[0]) / np.linalg.norm(cut[0]), cut[1] / np.linalg.norm(cut[0])))
    return planes, contents


class Boxes:
    """What player.py needs of a Level: `fixed` brushes, and things, each (entity, low, high) with one brush. Triggers have boxes too."""

    def __init__(self, fixed, things=(), triggers=()):
        brushes = list(fixed) + [box(low, high) for _entity, low, high in things]
        sides = [side for planes, _contents in brushes for side in planes]
        counts = [len(planes) for planes, _contents in brushes]
        self.brushes = np.array([(sum(counts[:n]), counts[n], brushes[n][1]) for n in range(len(brushes))], BRUSH)
        self.side_planes = np.array([(tuple(normal), dist) for normal, dist in sides], SIDE)
        self.fixed = len(fixed)
        self.things = [bsp.Thing(n + 1, entity, None, np.array(low, float), np.array(high, float), None, bsp.travel(entity, np.array(low, float), np.array(high, float)))
                       for n, (entity, low, high) in enumerate(things)]
        self.models = [None] * (len(things) + 1) + [{"mins": np.array(low, float), "maxs": np.array(high, float)} for _entity, low, high in triggers]
        self.entities = [{**entity, "model": f"*{len(things) + 1 + n}"} for n, (entity, _low, _high) in enumerate(triggers)]

    def brushes_of(self, number):
        return np.arange(self.fixed) if number == 0 else np.array([self.fixed + number - 1])


FLOOR = box((-1000, -1000, -50), (1000, 1000, 0))
ON_FLOOR = 24 + APART


def player_at(level, x, y, z=ON_FLOOR):
    solids = Solids(level)
    return solids, Player(solids, (x, y, z))


def walk(player, seconds, yaw=0, doors=None, **keys):
    out = []
    for _ in range(round(seconds / TICK)):
        player.move(TICK, yaw, **keys)
        if doors:
            doors.move(TICK, player)
        out.append(player.place)
    return np.array(out)


# ---- a box that moves ------------------------------------------------------------------
def test_a_trace_against_many_small_steps():
    """Random boxes, some with a corner cut off, and random moves: the place where it stops is free, and a little further is not."""
    rnd = random.Random(3)
    cases = [0, 0]
    for _ in range(300):
        brushes = []
        for _ in range(4):
            low = np.array([rnd.uniform(-100, 60) for _ in range(3)])
            high = low + [rnd.uniform(5, 60) for _ in range(3)]
            normal = np.array([rnd.uniform(-1, 1) for _ in range(3)])
            brushes.append(box(low, high, cut=(normal, normal @ (low + high) / 2 + 3) if rnd.random() < 0.5 else None))
        solids = Solids(Boxes(brushes))
        near = solids.near(np.full(3, -400.0), np.full(3, 400.0))
        start, way = (np.array([rnd.uniform(-reach, reach) for _ in range(3)]) for reach in (120, 200))
        inside = lambda place, grow: len(near.touching(place, Player.LOW - grow, Player.TALL + grow)) > 0  # noqa: E731
        if inside(start, 0.1):
            continue
        hit = near.trace(start, way, Player.LOW, Player.TALL)
        assert not any(inside(start + way * part, 0) for part in np.linspace(0, hit.part, 60))
        cases[hit.normal is not None] += 1
        if hit.normal is None:
            assert hit.part == 1
        else:
            assert hit.normal @ way < 0 and np.isclose(np.linalg.norm(hit.normal), 1)
            assert inside(start + way * hit.part, 1.1 * APART)
    assert min(cases) > 40


def test_a_trace_that_begins_inside_or_beside():
    near = Solids(Boxes([box((0, 0, 0), (100, 100, 100))])).near(np.full(3, -500.0), np.full(3, 500.0))
    nothing = np.zeros(3)
    assert near.trace(np.array([50.0, 50, 50]), np.array([200.0, 0, 0]), nothing, nothing) == (1, None, True, -1)
    # Along a wall, nearer than what is left between: free; into it: stopped at once.
    beside = np.array([-0.01, 50, 50])
    assert near.trace(beside, np.array([0, 20.0, 0]), nothing, nothing).part == 1
    assert near.trace(beside, np.array([-20.0, 0, 0]), nothing, nothing).part == 1
    assert near.trace(beside, np.array([5.0, 5, 0]), nothing, nothing).part == 0


def test_who_touches_a_floor_does_not_fall_through():
    solids = Solids(Boxes([FLOOR]))
    player = Player(solids, (0, 0, 24))
    walk(player, 0.5, forward=1)
    assert player.ground and abs(player.place[2] - 24) < 0.1


def test_only_what_is_asked_for_stops():
    water = Solids(Boxes([box((0, -50, -50), (10, 50, 50), bsp.CONTENTS_WATER)])).near(np.full(3, -500.0), np.full(3, 500.0))
    way = np.array([100.0, 0, 0])
    assert water.trace(-way / 2, way, np.zeros(3), np.zeros(3)).normal is None
    assert water.trace(-way / 2, way, np.zeros(3), np.zeros(3), bsp.CONTENTS_WATER).normal is not None


# ---- walking ---------------------------------------------------------------------------
def test_walking_on_a_floor():
    _solids, player = player_at(Boxes([FLOOR]), 0, 0)
    places = walk(player, 1, yaw=90, forward=1)
    assert np.isclose(np.linalg.norm(player.speed), 300, atol=1) and abs(places[-1][0]) < 1e-6 and 250 < places[-1][1] < 300
    assert np.ptp(places[:, 2]) < 0.1 and player.ground
    walk(player, 0.6)
    assert not player.speed.any()                                       # and it stops
    walk(player, 1, yaw=90, forward=1, right=1)
    assert np.isclose(np.linalg.norm(player.speed), 300, atol=1) and np.isclose(player.speed[0], player.speed[1], atol=1)


@pytest.mark.parametrize("rate", [30, 60, 144])
def test_a_jump_is_as_high_at_every_frame_rate(rate):
    _solids, player = player_at(Boxes([FLOOR]), 0, 0)
    heights = []
    for _ in range(rate):                                               # (held down: it jumps once)
        player.move(1 / rate, 0, jump=True)
        heights.append(player.place[2] - ON_FLOOR)
    assert 41 < max(heights) < 47 and heights[-1] < 0.1                 # 270 ** 2 / 1600 is 45.6
    player.move(1 / rate, 0)
    player.move(1 / rate, 0, jump=True)
    assert player.speed[2] > 200


def test_walls_corners_and_slopes():
    wall = box((100, -500, 0), (120, 500, 100))
    solids, player = player_at(Boxes([FLOOR, wall, box((-500, 200, 0), (500, 220, 100))]), 0, 0)
    walk(player, 1, yaw=0, forward=1)
    assert np.isclose(player.place[0], 84, atol=0.1) and np.linalg.norm(player.speed) < 1
    places = walk(player, 0.5, yaw=45, forward=1)                       # along it, at the part of the speed that goes that way
    assert (places[:, 0] < 84).all() and 60 < places[-1][1] < 150
    places = walk(player, 2, yaw=30, forward=1)                         # into the corner: it stands still there
    assert np.allclose(places[-1][:2], (84, 184), atol=0.2) and np.ptp(places[-30:], axis=0).max() < 0.1
    # A slope of 30 degrees is walked up and down without leaving the ground, one of 60 not.
    for degrees, climbs in ((30, True), (60, False)):
        a = np.radians(degrees)
        ramp = box((100, -500, 0), (400, 500, 600), cut=((-np.sin(a), 0, np.cos(a)), -100 * np.sin(a)))
        _solids, player = player_at(Boxes([FLOOR, ramp]), 0, 0)
        walk(player, 1.2, forward=1)
        assert (player.place[2] > 80) == climbs
        if climbs:
            for _ in range(30):
                player.move(TICK, 180, forward=1)
                assert player.ground


def test_round_a_blunt_corner_and_down_a_steep_slope():
    """Two walls at 135 degrees: along the one, and then along the other without stopping."""
    turn = box((100, 0, 0), (400, 600, 100), cut=((-1, -1, 0), -300))                             # its slanted face goes on where the first one's ends
    _solids, player = player_at(Boxes([FLOOR, box((-500, 100, 0), (200, 120, 100)), turn]), 0, 83)
    walk(player, 0.3, yaw=0, forward=1)
    near = _solids.near(np.full(3, -999.0), np.full(3, 999.0))
    _place, speed = player._slide(near, player.place, np.array([300.0, 100, 0]), 0.6)
    assert speed[0] > 80 and abs(speed[0] + speed[1]) < 2
    ramp = box((-500, -500, 0), (500, 500, 900), cut=((-np.sin(1.05), 0, np.cos(1.05)), 0))       # 60 degrees: nobody stands there
    _solids, player = player_at(Boxes([FLOOR, ramp]), 100, 0, 260)
    heights = walk(player, 0.6)[:, 2]
    assert not player.ground and heights[-1] < heights[0] - 60


def test_never_back():
    """Whatever is in the way, it does not turn anybody round."""
    rnd = random.Random(8)
    turned = 0
    for _ in range(150):
        brushes = []
        for _ in range(6):
            low = np.array([rnd.uniform(-90, 60) for _ in range(3)])
            brushes.append(box(low, low + 60, cut=([rnd.uniform(-1, 1) for _ in range(3)], rnd.uniform(-30, 30))))
        solids, player = player_at(Boxes(brushes), 0, 0, 0)
        near = solids.near(np.full(3, -400.0), np.full(3, 400.0))
        if len(near.touching(player.place, player.LOW, player.TALL)):
            continue
        first = np.array([rnd.uniform(-300, 300) for _ in range(3)])
        _place, speed = player._slide(near, player.place, first, 0.3)
        assert speed @ first >= 0
        turned += bool(speed.any() and not np.allclose(speed, first))
    assert turned > 10


def test_stairs():
    """Steps of 16 are walked up and down, with the eye rising smoothly; one of 19 stops."""
    stairs = [box((100 + 32 * n, -500, 0), (900, 500, 16 * (n + 1))) for n in range(8)]
    _solids, player = player_at(Boxes([FLOOR, *stairs]), 0, 0)
    eyes = []
    for _ in range(100):
        player.move(TICK, 0, forward=1)
        eyes.append(player.eye[2])
    assert np.isclose(player.place[2], 128 + ON_FLOOR, atol=0.1) and np.isclose(np.linalg.norm(player.speed), 300, atol=5)
    assert 0 < np.diff(eyes).max() < 9 and np.diff(eyes).min() > -0.1
    for _ in range(100):
        player.move(TICK, 180, forward=1)
        assert player.ground
    assert np.isclose(player.place[2], ON_FLOOR, atol=0.1)
    _solids, player = player_at(Boxes([FLOOR, box((100, -500, 0), (900, 500, 19))]), 0, 0)
    walk(player, 1, forward=1)
    assert np.isclose(player.place[0], 84, atol=0.1)
    walk(player, 0.6, forward=1, jump=True)
    assert np.isclose(player.place[2], 19 + ON_FLOOR, atol=0.1)


def test_crouching():
    solids, player = player_at(Boxes([FLOOR, box((100, -500, 40), (300, 500, 100))]), 0, 0)
    walk(player, 1, forward=1)
    assert np.isclose(player.place[0], 84, atol=0.1)
    walk(player, 1.5, forward=1, crouch=True)
    assert 110 < player.place[0] < 280 and np.isclose(player.eye[2], player.place[2] - 2)
    walk(player, 0.2)
    assert player.crouched                                              # no room to stand up
    walk(player, 3, forward=1)
    assert not player.crouched and np.isclose(player.eye[2], player.place[2] + 22)


def test_water_and_a_ladder():
    pool = box((-400, -400, 0), (400, 400, 300), bsp.CONTENTS_WATER)
    _solids, player = player_at(Boxes([FLOOR, pool]), 0, 0, 100)
    walk(player, 1)
    assert 40 < player.place[2] < 100 and player.wet == 3               # sinks, slowly
    walk(player, 1, forward=1, pitch=60)
    assert player.speed[2] > 100 and player.place[2] > 100
    ladder = box((100, -50, 0), (104, 50, 400), STOPS & ~bsp.CONTENTS_WINDOW | bsp.CONTENTS_LADDER)
    _solids, player = player_at(Boxes([FLOOR, ladder]), 60, 0)
    walk(player, 1, forward=1)
    assert player.on_ladder and player.place[2] > 150
    height = player.place[2]
    walk(player, 0.5)
    assert abs(player.place[2] - height) < 5
    walk(player, 0.5, forward=1, pitch=-60)
    assert player.place[2] < height - 50
    height = player.place[2]
    walk(player, 0.5, forward=0.2)                                        # a stick that is hardly moved climbs slowly
    assert 10 < player.place[2] - height < 30
    height = player.place[2]
    walk(player, 0.2, crouch=True)
    assert player.place[2] < height - 30


def test_never_inside_anything():
    """Somebody who runs and jumps about at random among boxes and slopes."""
    rnd = random.Random(9)
    brushes = [FLOOR, box((-300, -300, 0), (-280, 300, 400)), box((280, -300, 0), (300, 300, 400)), box((-300, -300, 0), (300, -280, 400)), box((-300, 280, 0), (300, 300, 400))]
    for _ in range(25):
        x, y = rnd.uniform(-260, 220), rnd.uniform(-260, 220)
        if not (-60 < x < 40 and -60 < y < 40):
            size = [rnd.uniform(10, 80) for _ in range(3)]
            low = np.array([x, y, rnd.choice([0, 0, 50])])
            brushes.append(box(low, low + size, cut=((rnd.uniform(-1, 1), rnd.uniform(-1, 1), 1), float(low @ (0, 0, 1)) + rnd.uniform(-100, 200)) if rnd.random() < 0.4 else None))
    level = Boxes(brushes)
    solids, player = player_at(level, 0, 0)
    near = solids.near(np.full(3, -2000.0), np.full(3, 2000.0))
    seen = set()
    for _ in range(150):
        yaw, jump, crouch = rnd.uniform(0, 360), rnd.random() < 0.5, rnd.random() < 0.2
        for _ in range(15):
            player.move(TICK, yaw, forward=1, right=rnd.choice([-1, 0, 1]), jump=jump, crouch=crouch)
            assert not len(near.touching(player.place, player.LOW, player.high))
            assert np.abs(player.place[:2]).max() < 265 and player.place[2] > 23.9
        seen.add(tuple((player.place[:2] // 60).tolist()))
    assert len(seen) > 20


# ---- doors -----------------------------------------------------------------------------
def test_a_door_opens_and_closes():
    level = Boxes([FLOOR], [({"classname": "func_door", "angle": "-1", "speed": "200"}, (100, -50, 0), (110, 50, 100))])
    solids, player = player_at(level, -50, 0)
    doors = Doors(solids)
    walk(player, 0.2, doors=doors)
    assert doors.at[0] == 0
    places = walk(player, 1.5, forward=1, doors=doors)
    assert places[-1][0] > 200                                          # through it
    assert np.allclose(solids.offsets[0], (0, 0, 92)) and doors.at[0] == 92      # its height but for the lip
    walk(player, 5, doors=doors)
    assert doors.at[0] == 0 and not solids.offsets.any()
    assert np.allclose(solids.dists, Solids(level).dists) and np.allclose(solids.low, Solids(level).low)


def test_a_door_is_in_the_way_where_it_is():
    solids = Solids(Boxes([FLOOR], [({"classname": "func_door", "angle": "0", "lip": "-300"}, (100, -50, 0), (110, 50, 100))]))
    solids.place(0, (310, 0, 0))
    for x, there in ((105, False), (415, True)):
        place = np.array([x, 0, 50.0])
        assert (1 in solids.near(place - 1, place + 1).brushes) == there


def test_a_team_a_button_and_a_trigger():
    door = {"classname": "func_door", "angle": "90"}
    things = [({**door, "team": "a"}, (100, 0, 0), (110, 50, 100)), ({**door, "team": "a", "angle": "270"}, (100, -500, 0), (110, -450, 100)),
              ({**door, "targetname": "x"}, (300, 0, 0), (310, 50, 100)), ({"classname": "func_button", "angle": "0", "target": "x", "wait": "-1"}, (200, -300, 0), (208, -280, 60)),
              ({**door, "targetname": "y"}, (500, 0, 0), (510, 50, 100))]
    solids = Solids(Boxes([FLOOR], things, [({"classname": "trigger_multiple", "target": "y"}, (-500, -500, 0), (-400, -400, 100))]))
    doors = Doors(solids)
    for place, opens in (((0, 0), []), ((60, 20), [0, 1]), ((300, 20), []), ((190, -290), [2, 3]), ((-450, -450), [4])):
        doors.move(0.1, place=(*place, 24))
        assert np.flatnonzero(doors.until >= doors.time).tolist() == opens
        if 1 in opens:
            assert solids.offsets[1][1] < 0 < solids.offsets[0][1]
        doors.time += 10                                                # (all closed again, and the button does not come back)
        doors.until[3] = -1


def test_what_must_be_shot_breaks():
    solids, player = player_at(Boxes([FLOOR], [({"classname": "func_explosive"}, (100, -50, 0), (110, 50, 100))]), 0, 0)
    walk(player, 1.5, forward=1, doors=Doors(solids))
    assert solids.gone[0] and player.place[0] > 200


@pytest.mark.parametrize("ceiling", [False, True])
def test_a_door_pushes_or_waits(ceiling):
    """One that comes up under the player lifts them; if there is no room above, it stays where it is."""
    lift = ({"classname": "func_door", "angle": "-1", "lip": "0", "wait": "1"}, (-50, -50, -90), (50, 50, 0.0))
    fixed = [box((-1000, -1000, -150), (1000, 1000, -90)), box((60, -1000, -90), (1000, 1000, 0))] + ([box((-60, -60, 100), (60, 60, 120))] if ceiling else [])
    solids, player = player_at(Boxes(fixed, [lift]), 0, 0)
    doors = Doors(solids)
    walk(player, 0.9, doors=doors)
    near = solids.near(player.place - 200, player.place + 200)
    assert not len(near.touching(player.place, player.LOW, player.high))
    assert 40 < player.place[2] - ON_FLOOR < 45 if ceiling else player.place[2] - ON_FLOOR > 60
    assert abs(player.place[2] - ON_FLOOR - doors.at[0]) < 1.5


# ---- routes ----------------------------------------------------------------------------
def test_a_route_is_kept(tmp_path):
    times = np.arange(0, 3, 0.017)
    way = route.Route(times, np.stack([100 * times, 0 * times, 50 + times], axis=1), np.stack([(350 + 20 * times) % 360, -times], axis=1))
    way.save(tmp_path / "way.txt", "a test")
    again = route.Route.load(tmp_path / "way.txt")
    assert abs(again.seconds - way.seconds) <= 1 / route.RATE
    for when in (0, 0.49, 0.51, 1.234, 2.9):
        eye, yaw, pitch = again.at(when)
        assert np.allclose(eye, (100 * when, 0, 50 + when), atol=0.1) and np.isclose((yaw - 350 - 20 * when + 180) % 360, 180, atol=0.1) and np.isclose(pitch, -when, atol=0.06)
    (tmp_path / "bad.txt").write_text("1 2 3\n4 5 6\n")
    with pytest.raises(ValueError):
        route.Route.load(tmp_path / "bad.txt")


def test_lags():
    """Keys pressed at random times, followed one by one."""
    rnd = np.random.default_rng(2)
    looked = np.cumsum(rnd.uniform(10, 40, 200))
    lit = looked + rnd.uniform(20, 30, 200)
    pressed = rnd.uniform(looked[0], looked[-1], 200000)
    one_by_one = lit[np.searchsorted(looked, pressed)] - pressed
    late, often = route.lags(looked, lit)
    assert np.isclose(often.sum(), looked[-1] - looked[0])
    for percent in (5, 50, 95, 99):
        assert np.isclose(route.percentile(late, often, percent), np.percentile(one_by_one, percent), atol=0.7)


def test_the_explorer_walks_where_a_player_can():
    """Two rooms with a door between them; a step that one can jump down but not climb; a thing up there, one below, and one that nobody gets to."""
    walls = [box((-300, -200, 0), (-280, 200, 200)), box((500, -200, 0), (520, 200, 200)), box((-300, -220, 0), (520, -200, 200)), box((-300, 200, 0), (520, 220, 200)),
             box((100, -200, 0), (110, -40, 200)), box((100, 40, 0), (110, 200, 200)), box((-300, -200, 0), (-150, 200, 60))]
    level = Boxes([FLOOR, *walls], [({"classname": "func_door", "angle": "-1"}, (100, -40, 0), (110, 40, 120))])
    explorer = route.Explorer(level)
    things = [np.array(place, float) for place in ((400, 100, 24), (-220, 100, 84), (-110, -100, 24), (800, 0, 24))]
    points, passed = explorer.tour((-220, -100, 84), things)
    assert sorted(passed) == [0, 1, 2] and passed[0] == 1               # the one above first: there is no way back up
    way, part = explorer.walk(points, 0.0)
    assert part > 0.98
    for number in passed:
        assert np.linalg.norm(way.eyes - (0, 0, 22) - things[number], axis=1).min() < 70
    solids = Solids(Boxes([FLOOR, *walls]))
    near = solids.near(np.full(3, -999.0), np.full(3, 999.0))
    assert not any(len(near.touching(eye, np.full(3, -10.0), np.full(3, 8.0))) for eye in way.eyes)
    # What cannot be reached is not in the way.
    found, start = explorer.explore((0, 0, 24))
    assert all(place[2] < 50 for place, _nexts in found.values()) and len(found) > 100
    assert explorer.way(found, start, {(99, 99, 99)}) is None
