"""A level of Quake 2 drawn by the FPGA's rasteriser, through sw/host/gpu.py.

    python sw/host/walk.py PAK --link ft245                                   # walk through it, on the board
    python sw/host/walk.py PAK --link ft245 --route sw/host/routes/demo1.txt  # ride along a route, and measure speed and lag
    python sw/host/walk.py PAK --link ft245 --record my.txt                   # walk, and keep the way as a route
    python sw/host/walk.py PAK --link ft245 --bench 60                        # how long frames take, at 60 places
    python sw/host/walk.py PAK --link ft245 --compare                         # one picture, on the board and on the model
    python sw/host/walk.py PAK --model --out view.png                         # where the player starts
    python sw/host/walk.py PAK --model --at 128 -320 60 --yaw 90 --out view.png
    python sw/host/walk.py PAK --find-route new.txt                           # a program finds a way past most things; no board

PAK is the game's pak0.pak: the free demo's will do. It is not in this repository, and pictures made of it do not belong here (sw/host/bsp.py).

The picture is on the board's monitor. A window on the PC takes the keys and shows how long each part of a frame takes. A gamepad works
too, also one that is connected later, and whichever window has the focus (sw/host/pad.py).

    gamepad          keys
    left stick       W A S D         move
    right stick      arrow keys      look around
    A, B             Space, C        jump, crouch; when flying: up, down
    Y                N               fly through walls, and back
    right trigger    left Shift      faster, when flying
    X                F               the next filter (FILTERS)
    Back             P               print where the eye is, as arguments for this program
                     Esc             end

Doors open when one comes near, buttons work when they are touched, and what must be shot in the game breaks at a touch (sw/host/player.py). Lights
flicker and are switched, water moves, animated textures run (sw/host/alive.py). Monsters stand where they wait for the player, and what can be picked up lies there (sw/host/actors.py); they do nothing. Lifts
on rails stand still.

The input latency is worked out from when the keys were polled and when the scanout of the frame began (vsync), up to the middle of the screen. It is not all of the
input-to-photon latency: the keyboard's or gamepad's own time and the monitor's are missing. For those: --flash lights the board's LEDs as soon as a key or a button is seen, and a white square with the next picture. Film key, LEDs and monitor in slow motion.
"""

import argparse
import collections
import sys
import time

import numpy as np

import alive
import gpu
import gpu_pass
import raster
from actors import Actors, skin
from alive import Alive, Water
from bsp import CLEAR, LIT, PLAIN, SKY, Level, Pak, vector
from gpu import Device, Sampler, perspective
from hostlink import LED, HostLinkError, add_link_options, open_link
from mesh import polygons
from pad import Pad
from player import Doors, Player, Solids
from route import Explorer, Route, lags, percentile

W, H = 320, 240
NEAR = 4.0
GAMMA = 1.7            # the game is dark, and was made for monitors set brighter
FILTERS = {"auto": "auto", "trilinear": "linear", "bilinear": "nearest"}      # and gpu.Sampler's `mip` for each
OBLIQUE = 4            # gpu.Sampler's `anisotropy`: walls that are seen obliquely are sharper, by up to two mip levels
FAR_AWAY = 1e6         # the sky: so far that its depth is the farthest there is

# The sky's six sides: which of (across, up, away) x, y and z are, and with which sign, counted from 1 (the game's own table).
SKY_SIDES = {"rt": (3, -1, 2), "lf": (-3, 1, 2), "bk": (1, 3, 2), "ft": (-1, -3, 2), "up": (-2, -1, 3), "dn": (2, -1, -3)}


def view_matrix(eye, yaw, pitch):
    """From the level's axes (z up) to the eye's: x to the right, y up, looking along -z. `yaw`
    turns to the left from the x axis, and `pitch` looks up; in degrees."""
    a, b = np.radians(yaw), np.radians(pitch)
    forward = np.array([np.cos(b) * np.cos(a), np.cos(b) * np.sin(a), np.sin(b)])
    right = np.array([np.sin(a), -np.cos(a), 0])
    out = np.eye(4)
    out[:3, :3] = right, np.cross(right, forward), -forward
    out[:3, 3] = -out[:3, :3] @ eye
    return out


class View:
    """A level in the board's memory, and how it is drawn."""

    def __init__(self, device, level, gamma=1.0, filter="auto"):
        """`gamma`: every colour c of the picture, 0 to 1, is c ** (1 / gamma): above 1 the dark parts are
        brighter. It is done to the textures and light maps, whose products the colours are, so it costs nothing
        later; the light maps make up for the doubling (modulate2x) not being raised to that power. `filter`: one of FILTERS, and may be changed."""
        self.device, self.level, self.filter = device, level, filter

        def bright(picture, scale=1.0):
            return (picture / 255.0) ** (1 / gamma) * scale

        self.bright = bright
        used = set(level.texture[level.kind <= CLEAR].tolist())
        used |= {n for texture in used for n in level.turns.get(texture, ())}
        self.textures = {n: device.create_texture(bright(level.picture(level.texture_names[n]))) for n in sorted(used)}
        self.sky = {side: device.create_texture(bright(picture), mipmaps=False) for side, picture in (level.sky() or {}).items()}
        self.light_scale = 2 ** (1 / gamma) / 2
        self.pages = [device.create_texture(bright(page, self.light_scale), mipmaps=False, unit=1) for page in level.pages]
        self.water = Water(level)                                # its pieces' corners come after the level's own
        # Walls, and the pieces of the water behind them, as triangles; the hint says which of them are one flat face.
        self.corners = np.concatenate([level.counts, self.water.counts])
        indices, faces = polygons(self.corners)
        self.indices = device.create_buffer(indices, faces=faces)
        self.first_index = 3 * (np.cumsum(faces) - faces)
        self.vertices = device.create_buffer({"position": np.concatenate([level.points, self.water.points]),
                                              "uv0": np.concatenate([level.tex_coords, self.water.coordinates(0)]),
                                              "uv1": np.concatenate([level.light_coords, np.zeros((len(self.water.points), 2))])})
        # What the light maps in the memory were made with, for each of level.changing; and where a face is among those (-1: its light is steady).
        self.time, self.strengths, self.frames = 0.0, level.styles(), alive.texture_frames(level, 0, np.zeros((len(level.things), 3)))
        self.shown = self.strengths[level.light_styles]
        self.changes = np.full(len(level.counts), -1)
        self.changes[level.changing] = np.arange(len(level.changing))
        self.turns = np.zeros(len(level.texture_names), int)     # for each texture, its place in this list of the pictures it goes through
        self.turn_of = [np.array([-1])] + [np.array(turn) for turn in level.turns.values()]
        self.turns[list(level.turns)] = 1 + np.arange(len(level.turns))
        # (The game's light maps: 128 is a wall as its texture is.)
        wall = {"texture_combine": "modulate2x"}
        self.solid = device.create_pipeline(**wall, depth_compare="less")
        self.glass = device.create_pipeline(**wall, depth_compare="less", depth_write=False, blend="alpha")
        self.behind = device.create_pipeline(topology="triangle_strip", depth_compare="lequal")       # where nothing is: at the farthest depth
        self.sky_box = self._sky_box()
        # What stands in the level. Its models' triangles go round clockwise, and what looks away is not sent.
        self.actors = Actors(level, Solids(level))
        self.skins = [device.create_texture(bright(skin(level.pak, path))) for path in self.actors.skins]
        self.model = device.create_pipeline(attributes=(("color", "light"),), cull="back", front_face="cw", color_combine="modulate2x", depth_compare="less")
        self.triangles = device.create_buffer(self.actors.triangles.ravel().astype(np.uint32))
        self.flash = device.create_pipeline(topology="triangle_strip")
        self.tinted = device.create_pipeline(topology="triangle_strip", blend="alpha")
        self.everywhere = device.create_buffer({"position": np.array([(-1, -1, 0), (1, -1, 0), (-1, 1, 0), (1, 1, 0)], float)})
        self.square = device.create_buffer({"position": np.array([(-0.3, -0.3, 0), (0.3, -0.3, 0), (-0.3, 0.3, 0), (0.3, 0.3, 0)])})
        self.projection = perspective(90, W / H, NEAR)
        self.clusters = [-1]
        self.offsets = np.zeros((len(level.things) + 1, 3))      # where each of the level's things is now, from where it was at the start; the last: the level itself
        self.gone = np.zeros(len(level.things) + 1, bool)

    def follow(self, solids, alive_=None):
        """Draw the level's things where they are now; and its lights, water and textures as they are now."""
        self.offsets[:-1], self.gone[:-1] = solids.offsets, solids.gone
        if alive_:
            self.time, self.strengths = alive_.time, alive_.strengths
            self.actors.call(alive_.fired)
        self.frames = alive.texture_frames(self.level, self.time, self.offsets[:-1])

    def _relight(self, faces):
        """Bring the light maps of these faces up to date: those of them whose lights have changed since they were last seen."""
        level = self.level
        which = self.changes[faces]
        which = which[which >= 0]
        wanted = self.strengths[level.light_styles[which]]
        late = (np.abs(wanted - self.shown[which]) > 1e-6).any(axis=1)
        if not late.any():
            return
        which = which[late]
        self.shown[which] = wanted[late]
        pages, x, y, colors = level.light_of(which, self.strengths)
        colors = self.bright(colors, self.light_scale)
        for page in np.unique(pages).tolist():
            here = pages == page
            self.pages[page].write_texels(x[here], y[here], colors[here])

    def _sky_box(self):
        """The sky's six sides around 0, a strip of two triangles each, in the order of SKY_SIDES."""
        corners = np.array([(-1, -1, 1), (-1, 1, 1), (1, -1, 1), (1, 1, 1)], float)       # across, up, away
        places = [np.stack([np.sign(axis) * corners[:, abs(axis) - 1] for axis in axes], axis=1) * FAR_AWAY for axes in SKY_SIDES.values()]
        at = np.stack([(corners[:, 0] + 1) / 2, (1 - corners[:, 1]) / 2], axis=1)
        return self.device.create_buffer({"position": np.concatenate(places), "uv0": np.tile(at, (len(places), 1))})

    def faces(self, eye):
        """The faces to draw: those that may be seen from here and are turned to the eye, as Level sorted them."""
        level = self.level
        clusters = level.eye_clusters(eye)
        if clusters[0] >= 0:                         # inside a wall: what was seen before it (from nowhere, all of the level would be)
            self.clusters = clusters
        faces = level.visible(*self.clusters)
        moved = self.moved
        if not moved.any():
            return faces[level.normals[faces] @ eye > level.dists[faces]]
        of = level.thing_of[faces]
        faces, of = faces[~self.gone[of]], of[~self.gone[of]]
        normals = level.normals[faces]
        return faces[(normals * (eye - self.offsets[of])).sum(axis=1) > level.dists[faces]]

    @property
    def moved(self):
        return self.offsets.any(axis=1) | self.gone

    def draw(self, eye, yaw, pitch=0.0, flash=False):
        """Draw the level as seen from `eye`; `flash`: with a white square over it. Returns the Stats, and the seconds that it took to choose the faces and make the draw calls."""
        started = time.perf_counter()
        level = self.level
        eye = np.asarray(eye, float)
        faces = self.faces(eye)
        self._relight(faces)
        if level.warps[faces].any():
            self.vertices.write({"uv0": self.water.coordinates(self.time)}, first=len(level.points))
        frame = self.device.begin_pass(clear_color=(0, 0, 0), clear_depth=1.0)
        view = view_matrix(eye, yaw, pitch)
        frame.set_uniforms(transform=self.projection @ view)
        kinds = level.kind[faces]

        frame.set_pipeline(self.solid)
        frame.set_vertex_buffer(self.vertices)
        frame.set_index_buffer(self.indices)
        opaque, clear = faces[kinds <= PLAIN], faces[kinds == CLEAR]
        moved = self.moved
        if moved.any():
            away_from_home = moved[level.thing_of[opaque]]
            self._draw(frame, opaque[~away_from_home])
            opaque = opaque[away_from_home]
            for n in np.unique(level.thing_of[opaque]).tolist():
                frame.set_uniforms(transform=self._at(view, n))
                self._draw(frame, opaque[level.thing_of[opaque] == n])
        else:
            self._draw(frame, opaque)
        self._draw_actors(frame, eye, view)
        # Only where the faces that show the sky are: behind everything else it would be drawn for nothing, and it was, over all of the picture.
        where = self._sky_seen(faces[kinds == SKY], self.projection @ view) if self.sky and (kinds == SKY).any() else None
        if where:
            self._draw_sky(frame, view, where)
        if len(clear):
            things = level.thing_of[clear]
            order = np.argsort(-((level.middles[clear] + self.offsets[things] - eye) ** 2).sum(axis=1), kind="stable")
            clear, things = clear[order], np.where(moved[things], things, -1)[order]
            frame.set_pipeline(self.glass)
            frame.set_vertex_buffer(self.vertices)
            frame.set_index_buffer(self.indices)
            for part in np.split(np.arange(len(clear)), np.flatnonzero(np.diff(things)) + 1):          # in this order, whatever they belong to
                frame.set_uniforms(transform=self._at(view, things[part[0]]))
                self._draw(frame, clear[part], faded=True)
        tint = alive.tint(level, eye)
        if tint:
            frame.set_pipeline(self.tinted)
            frame.set_vertex_buffer(self.everywhere)
            frame.set_texture(0, None)
            frame.set_texture(1, None)
            frame.set_uniforms(transform=np.eye(4), color=tint)
            frame.draw(0, 4)
        if flash:
            frame.set_pipeline(self.flash)
            frame.set_vertex_buffer(self.square)
            frame.set_texture(0, None)
            frame.set_texture(1, None)
            frame.set_uniforms(transform=np.eye(4), color=(1, 1, 1, 1))
            frame.draw(0, 4)
        made = time.perf_counter() - started
        return frame.end(), made

    def _draw_actors(self, frame, eye, view):
        """What stands in the level, from near to far, behind its walls: of what they hide, only the depth is tested."""
        actors, level = self.actors, self.level
        clusters = level.eye_clusters(eye)
        seen = np.any([level.clusters_seen(cluster) for cluster in clusters], axis=0)
        # The four sides of what is in view, and the eye's own plane: as planes through the eye, looking in.
        across, up = 1 / self.projection[0, 0], 1 / self.projection[1, 1]
        planes = np.array([(1, 0, -across), (-1, 0, -across), (0, 1, -up), (0, -1, -up), (0, 0, -1)]) @ view[:3, :3]
        which = actors.seen(seen, eye, planes / np.linalg.norm(planes, axis=1, keepdims=True))
        if not len(which):
            return
        which = which[np.argsort(((actors.middle[which] - eye) ** 2).sum(axis=1), kind="stable")]
        data, starts = actors.pose(which, self.time, self.strengths)
        data["light"] = self.bright(255 * data["light"], self.light_scale)
        frame.set_pipeline(self.model)
        frame.set_vertex_buffer(self.device.create_buffer(data))
        frame.set_index_buffer(self.triangles)
        frame.set_texture(1, None)
        frame.set_uniforms(transform=self.projection @ view, color=(1, 1, 1, 1))
        for n, start in zip(which.tolist(), starts):
            model = actors.model[n]
            frame.set_texture(0, self.skins[actors.skin[n]], Sampler(mip=FILTERS[self.filter]))
            frame.draw_indexed(3 * int(actors.first[model]), 3 * int(actors.sizes[model]), base_vertex=start)

    def _at(self, view, thing):
        """The transform for what belongs to this thing."""
        move = np.eye(4)
        move[:3, 3] = self.offsets[thing]
        return self.projection @ view @ move

    def _draw(self, frame, faces, faded=False):
        """Draw these faces in this order: a draw call for each run of them with the same textures."""
        if not len(faces):
            return
        level, sampler = self.level, Sampler(mip=FILTERS[self.filter], anisotropy=OBLIQUE)
        surfaces = level.surfaces[faces]
        textures = level.texture[faces]
        for turn in np.unique(self.turns[textures]).tolist():
            if turn:                                                # animated: the picture that is shown now
                here, pictures = self.turns[textures] == turn, self.turn_of[turn]
                textures[here] = pictures[self.frames[level.thing_of[faces[here]]] % len(pictures)]
        like = np.stack([textures, level.page[faces], np.rint(100 * level.alpha[faces]).astype(int)])
        firsts = np.append(0, np.flatnonzero((like[:, 1:] != like[:, :-1]).any(axis=0)) + 1).tolist()
        for first, last in zip(firsts, firsts[1:] + [len(faces)]):
            texture, page, alpha = like[:, first].tolist()
            frame.set_texture(0, self.textures[texture], sampler)
            frame.set_texture(1, self.pages[page] if page >= 0 else None)
            if faded:
                frame.set_uniforms(color=(1, 1, 1, alpha / 100))
            pieces = self.water.pieces[faces[first:last]]
            if pieces.any():
                which = len(level.counts) + gpu_pass.ranges(self.water.first[faces[first:last]], pieces)[0]
                groups = np.repeat(surfaces[first:last], pieces)
            else:
                which, groups = faces[first:last], surfaces[first:last]
            frame.multi_draw_indexed(self.first_index[which], 3 * (self.corners[which] - 2), groups=groups)

    def _sky_seen(self, faces, transform):
        """The rectangle of the picture, x, y, width and height, that these faces of the sky are in; None if none is in view."""
        level = self.level
        counts = level.counts[faces]
        rows = np.repeat(level.starts[faces] - (np.cumsum(counts) - counts), counts) + np.arange(int(counts.sum()))
        corners = level.points[rows] @ transform[:, :3].T + transform[:, 3]
        corners, seen = gpu_pass.in_view(corners, np.arange(len(corners)), counts, np.array([[0, 0, 1, 1], [1, 0, 0, 1], [-1, 0, 0, 1], [0, 1, 0, 1], [0, -1, 0, 1]], float))[:2]
        corners = corners[seen]
        if not len(corners):
            return None
        width, height = self.device.width, self.device.height
        x, y = (corners[:, 0] / corners[:, 3] + 1) * width / 2, (1 - corners[:, 1] / corners[:, 3]) * height / 2
        # (A pixel more on each side: the FPGA's corners are on a grid of sixteenths.)
        left, top = max(int(x.min()) - 1, 0), max(int(y.min()) - 1, 0)
        return left, top, min(int(x.max()) + 2, width) - left, min(int(y.max()) + 2, height) - top

    def _draw_sky(self, frame, view, where=None):
        """The sky is always as far away: it only turns. `where`: the only part of the picture that it is drawn in."""
        turned = np.eye(4)
        turned[:3, :3] = view[:3, :3]
        frame.set_pipeline(self.behind)
        frame.set_vertex_buffer(self.sky_box)
        frame.set_uniforms(transform=self.projection @ turned)
        frame.set_texture(1, None)
        if where:
            frame.set_scissor(*where)
        for n, side in enumerate(SKY_SIDES):
            frame.set_texture(0, self.sky[side], Sampler(mip="none", wrap_u="clamp", wrap_v="clamp"))
            frame.draw(4 * n, 4)
        frame.set_scissor()


Timing = collections.namedtuple("Timing", "choose prepare send draw wait total fpga pixels fetched triangles kbytes lit")
Timing.__doc__ = """How long a frame took, in ms: to choose the faces, to transform and clip, to send, then until the FPGA had drawn it, as far as the PC waited for that, then until the
next could begin; and all of it. `fpga`: how long the rasteriser was busy. And how much it was. `lit`: when the middle of the screen has the picture (time.perf_counter)."""

PAGES = 3                    # pictures in the memory, in turn: see gpu.Device.present


class Frame:
    """A frame that was drawn and shown. What the FPGA counted is there when it has drawn it, which may be only during the next one (gpu.Device.present)."""

    def __init__(self, started, choose, stats, done):
        self.started, self.choose, self.stats, self.done = started, choose, stats, done

    @property
    def known(self):
        return self.done.counters is not None

    @property
    def timing(self):
        done, counted, stats = self.done, self.done.counters, self.stats
        waited = done.drawn if done.waited else done.sent
        ms = [1000 * part for part in (self.choose, stats.prepare, done.sent - done.held - self.started - self.choose - stats.prepare, waited - done.sent,
                                       done.ended - waited + done.held, done.ended - self.started)]
        return Timing(*ms, 1000 * counted["clocks"] / raster.CLOCK_HZ, counted["pixels"], counted["fetched"], stats.triangles, 2 * stats.words / 1000, done.refresh + gpu.MIDDLE_MS / 1000)


def timed_frame(view, eye, yaw, pitch, flash=False):
    """Draw a frame, show it, and return it, a Frame, when the next one can begin."""
    started = time.perf_counter()
    stats, choose = view.draw(eye, yaw, pitch, flash)
    return Frame(started, choose, stats, view.device.present(began=started))


class Flyer:
    """Where the eye is and looks, and how keys and gamepad move it."""

    SPEED, TURN = 320.0, 120.0          # units (the game's players run 300) and degrees a second
    STICK = 220.0, 140.0                # degrees a second, to the side and up, with the gamepad's stick all the way out

    def __init__(self, eye, yaw, pitch=0.0):
        self.eye, self.yaw, self.pitch = np.array(eye, float), float(yaw), float(pitch)

    def turn(self, left, up):
        self.yaw = (self.yaw + left) % 360
        self.pitch = min(max(self.pitch + up, -89.0), 89.0)

    def move(self, seconds, forward=0, right=0, up=0, fast=False):
        """Each from -1 to 1: forward is where the eye looks, right is level, and up is straight up."""
        turned = view_matrix(np.zeros(3), self.yaw, self.pitch)[:3, :3]
        way = -forward * turned[2] + right * turned[0] + (0, 0, up)
        length = np.linalg.norm(way)
        if length:
            self.eye += way / max(length, 1) * self.SPEED * (3 if fast else 1) * seconds


class Visit:
    """Somebody in the level: walking, or flying through its walls; and its doors, which open for both."""

    def __init__(self, view, eye, yaw, pitch=0.0, flying=False):
        self.view, self.flyer, self.flying = view, Flyer(eye, yaw, pitch), flying
        self.solids = Solids(view.level)
        self.doors, self.player = Doors(self.solids), Player(self.solids, self.flyer.eye - (0, 0, 22))
        self.alive = Alive(view.level, self.doors)

    @property
    def eye(self):
        return self.flyer.eye if self.flying else self.player.eye

    def change(self):
        """From walking to flying, or back."""
        if self.flying:
            self.player = Player(self.solids, self.flyer.eye - (0, 0, 22))
        else:
            self.flyer.eye = self.player.eye.copy()
        self.flying = not self.flying

    def move(self, seconds, forward=0, right=0, up=0, fast=False):
        flyer = self.flyer
        if self.flying:
            flyer.move(seconds, forward, right, up, fast)
            self.doors.move(seconds, place=flyer.eye - (0, 0, 22))
        else:
            self.player.move(seconds, flyer.yaw, forward, right, up > 0, up < 0, flyer.pitch)
            self.doors.move(seconds, self.player)
        feet = self.eye - (0, 0, 22)
        self.alive.move(seconds, feet + Player.LOW, feet + Player.TALL)
        self.view.follow(self.solids, self.alive)


def visit(view, somebody, record=None, flash=False):
    """The window and its loop, until Esc. `record`: a file for the way. `flash`: see above."""
    import pygame

    pygame.init()
    window = pygame.display.set_mode((560, 350))
    pygame.display.set_caption("walk: click here for keys")
    font = pygame.font.SysFont("monospace", 16)
    pad = Pad()
    flyer, recent, looks = somebody.flyer, collections.deque(maxlen=60), collections.deque(maxlen=60)
    began = then = time.perf_counter()
    kept, lit = [], False
    try:
        while True:
            pressed = False
            for event in pygame.event.get():
                if event.type == pygame.QUIT or event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE:
                    return
                key, button = event.key if event.type == pygame.KEYDOWN else None, pad.event(event)
                pressed |= key is not None or button is not None
                if key == pygame.K_f or button == pygame.CONTROLLER_BUTTON_X:
                    names = list(FILTERS)
                    view.filter = names[(names.index(view.filter) + 1) % len(names)]
                    recent.clear()
                    looks.clear()
                if key == pygame.K_n or button == pygame.CONTROLLER_BUTTON_Y:
                    somebody.change()
                if key == pygame.K_p or button == pygame.CONTROLLER_BUTTON_BACK:
                    print(arguments(somebody.eye, flyer.yaw, flyer.pitch), flush=True)
            if flash and pressed != lit:
                view.device.link.write(LED, 0xFF * pressed)
                view.device.link.flush()
                lit = pressed
            now = time.perf_counter()
            seconds, then = min(now - then, 0.1), now
            keys, sticks = pygame.key.get_pressed(), pad.held()
            held = lambda plus, minus: int(keys[plus]) - int(keys[minus])  # noqa: E731
            both = lambda key, stick: min(max(key + stick, -1), 1)  # noqa: E731
            flyer.turn(seconds * (flyer.TURN * held(pygame.K_LEFT, pygame.K_RIGHT) + flyer.STICK[0] * sticks.left),
                       seconds * (flyer.TURN * held(pygame.K_UP, pygame.K_DOWN) + flyer.STICK[1] * sticks.up))
            somebody.move(seconds, both(held(pygame.K_w, pygame.K_s), sticks.forward), both(held(pygame.K_d, pygame.K_a), sticks.right),
                          both(held(pygame.K_SPACE, pygame.K_c), sticks.lift), keys[pygame.K_LSHIFT] or sticks.fast)
            if record:
                kept.append((now - began, somebody.eye.copy(), (flyer.yaw, flyer.pitch)))
            looks.append(now)
            recent.append(timed_frame(view, somebody.eye, flyer.yaw, flyer.pitch, flash and pressed))
            if len(recent) % 10 == 0:
                window.fill((16, 16, 24))
                known = [frame.known for frame in recent]
                times = [look for look, there in zip(looks, known) if there]
                for n, line in enumerate([*report([frame.timing for frame in recent if frame.known], view.filter, times), f"gamepad: {pad.name or 'none'}"]):
                    window.blit(font.render(line, True, (220, 220, 220)), (12, 10 + 22 * n))
                pygame.display.flip()
    finally:
        pygame.quit()
        if flash:
            view.device.link.write(LED, 0)
        if len(kept) > 1:
            Route(*zip(*kept)).save(record, f"recorded with walk.py in {view.level.name}")
            print(f"{record}: {kept[-1][0]:.0f} seconds")


def arguments(eye, yaw, pitch):
    return "--at " + " ".join(f"{part:.0f}" for part in eye) + f" --yaw {yaw:.0f} --pitch {pitch:.0f}"


def ride(view, route):
    """Along a route once, in its own time: a frame shows where one is when it begins, however long the last one took. Prints what came of it."""
    solids = Solids(view.level)
    doors, looks, timings = Doors(solids), [], []
    life = Alive(view.level, doors)
    timed_frame(view, *route.at(0))                                   # (the first one after loading takes longer)
    began = now = time.perf_counter()
    while now - began < route.seconds:
        eye, yaw, pitch = route.at(now - began)
        seconds, feet = now - looks[-1] if looks else 0, eye - (0, 0, 22)
        doors.move(seconds, place=feet)
        life.move(seconds, feet + Player.LOW, feet + Player.TALL)
        view.follow(solids, life)
        looks.append(now)
        timings.append(timed_frame(view, eye, yaw, pitch))
        now = time.perf_counter()
    view.device.finish()
    for line in ridden(route, np.array(looks), np.array([frame.timing for frame in timings]), began, now):
        print(line)
    for line in view.device.report():
        print(line)


def ridden(route, looks, table, began, ended):
    """Lines of text about a ride."""
    column = lambda name: table[:, Timing._fields.index(name)]  # noqa: E731
    lit, whole = column("lit"), np.diff(np.append(looks, ended)) * 1000
    # For how many refreshes each picture stood.
    stood = np.rint(np.diff(lit) * 1000 / gpu.REFRESH_MS).astype(int)
    seconds, (late, often) = ended - began, lags(looks, lit)
    out = [f"{len(looks)} frames in {seconds:.1f} s: {len(looks) / seconds:.1f} fps; {(stood <= 1).mean():.1%} of the frames were on time, "
           f"{(stood == 2).mean():.1%} missed one vsync, {(stood > 2).mean():.1%} missed more",
           "ms            " + "".join(f"{name:>9}" for name in ("median", "95%", "99%", "most"))]
    out += [f"{text:14}" + "".join(f"{number:9.1f}" for number in numbers) for text, numbers in (
        ("frame time", np.percentile(whole, (50, 95, 99, 100))), ("FPGA busy", np.percentile(column("fpga"), (50, 95, 99, 100))),
        ("CPU time", np.percentile(whole - column("draw") - column("wait") - column("send"), (50, 95, 99, 100))),
        ("input latency", [1000 * percentile(late, often, percent) for percent in (50, 95, 99, 100)]))]
    out.append("slowest:")
    order, chosen = np.argsort(-column("fpga")).tolist(), []
    while order and len(chosen) < 3:                                  # not three times the same place
        chosen.append(order[0])
        order = [n for n in order if abs(looks[n] - looks[chosen[-1]]) > 2]
    for n in chosen:
        out.append(f"    after {looks[n] - began:5.1f} s: FPGA {column('fpga')[n]:.1f} ms, {column('triangles')[n]:.0f} triangles, {column('pixels')[n]:.0f} pixels   "
                   + arguments(*route.at(looks[n] - began)))
    return out


def find_route(level, eye, yaw, path):
    """A way past the level's things that can be reached, walked by a program."""
    things = [vector(entity["origin"]) for entity in level.entities if "origin" in entity and entity["classname"].startswith(("monster_", "item_", "weapon_", "ammo_"))]
    explorer = Explorer(level)
    points, passed = explorer.tour(np.asarray(eye, float) - (0, 0, 22), things)
    route, part = explorer.walk(points, yaw)
    route.save(path, f"found by walk.py --find-route in {level.name}")
    print(f"{path}: {route.seconds:.0f} seconds, past {len(passed)} of {len(things)} things" + ("" if part > 0.99 else f"; got stuck after {part:.0%} of the way"))
    return 0 if part > 0.99 else 1


def report(timings, name, looks=()):
    """Lines of text about these frames: the middle one of each number, and the largest. `looks`: when each looked at the keys."""
    table = np.array(timings)
    middle, most = np.median(table, axis=0), table.max(axis=0)
    texts = {"choose": "PC: choose faces", "prepare": "PC: transform, clip", "send": "PC: send", "draw": "wait for drawing", "wait": "wait for the screen",
             "total": "whole frame", "fpga": "FPGA busy"}
    lines = [f"{1000 / middle[Timing._fields.index('total')]:.0f} frames a second, filter {name}", f"{'ms':22}{'middle':>8}{'most':>8}"]
    lines += [f"{text:22}{middle[Timing._fields.index(field)]:8.1f}{most[Timing._fields.index(field)]:8.1f}" for field, text in texts.items()]
    lines += [f"{field:22}{middle[Timing._fields.index(field)]:8.0f}{most[Timing._fields.index(field)]:8.0f}" for field in ("triangles", "kbytes", "pixels")]
    if len(looks) > 1:
        late, often = lags(looks, [timing.lit for timing in timings])
        lines.insert(-3, f"{'input latency':22}{1000 * percentile(late, often, 50):8.1f}{1000 * percentile(late, often, 100):8.1f}")
    return lines


def places(level, count):
    """The same places every time: where the level has things, looking somewhere."""
    rnd = np.random.default_rng(9)
    things = [vector(entity["origin"]) + (0, 0, 22) for entity in level.entities
              if "origin" in entity and entity["classname"].startswith(("monster_", "item_", "weapon_", "ammo_", "info_player", "path_corner"))]
    return [(things[rnd.integers(len(things))], float(rnd.integers(0, 360))) for _ in range(count)]


def bench(view, count):
    """At each place some frames, turning by a degree each; the first is not counted: a player does not jump. Lights and water go on."""
    spots, solids, life = places(view.level, count), Solids(view.level), Alive(view.level)

    def frame(eye, yaw):
        life.move(1 / 60)
        view.follow(solids, life)
        return timed_frame(view, eye, yaw, 0)

    for name in FILTERS:
        view.filter = name
        frames = [[frame(eye, yaw + turn) for turn in range(4)][1:] for eye, yaw in spots]
        view.device.finish()
        table = np.array([[each.timing for each in some] for some in frames]).reshape(-1, len(Timing._fields))
        print(f"filter {name}, {len(table)} frames: {1000 * len(table) / table[:, 5].sum():.0f} a second, "
              f"{(table[:, 5] < gpu.REFRESH_MS + 1).mean():.0%} of them within one refresh of the screen")
        print("            " + "".join(f"{field:>10}" for field in Timing._fields[:-1]))
        for text, part in (("median", 50), ("95%", 95), ("most", 100)):
            print(f"    {text:8}" + "".join(f"{number:10.1f}" for number in np.percentile(table[:, :-1], part, axis=0)))


def main():
    from corridor import ModelLink, save

    parser = argparse.ArgumentParser(description="A level of Quake 2, drawn by the FPGA's rasteriser.")
    add_link_options(parser)
    parser.add_argument("pak", help="the game's pak0.pak")
    parser.add_argument("--map", default="demo1", help="which level (default demo1)")
    parser.add_argument("--at", type=float, nargs=3, metavar=("X", "Y", "Z"), help="where the eye is (default: where the player starts)")
    parser.add_argument("--yaw", type=float, help="the direction, in degrees to the left from the x axis")
    parser.add_argument("--pitch", type=float, default=0.0, help="degrees up")
    parser.add_argument("--time", type=float, default=0.0, metavar="SECONDS", help="one picture: how long the level has been going on (lights, water)")
    parser.add_argument("--gamma", type=float, default=GAMMA, help=f"brighter dark parts (default {GAMMA}; 1: as the level's files have it)")
    parser.add_argument("--filter", choices=list(FILTERS), default="auto", help="auto (default): trilinear only where a line would show without")
    parser.add_argument("--model", action="store_true", help="one picture, on the reference model: no board")
    parser.add_argument("--compare", action="store_true", help="one picture, on the board and on the model, and compare them")
    parser.add_argument("--fly", action="store_true", help="begin flying, not walking")
    parser.add_argument("--flash", action="store_true", help="LEDs and a white square when a key or a button is pressed, to film the lag")
    parser.add_argument("--route", metavar="FILE", help="on the board: ride along this route once, and say how fast it was")
    parser.add_argument("--record", metavar="FILE", help="keep the way that is walked, as a route")
    parser.add_argument("--find-route", metavar="FILE", help="let a program find a way through the level, and keep it as a route")
    parser.add_argument("--bench", type=int, metavar="N", help="on the board: how long frames take at N places, with each filter")
    parser.add_argument("--out", metavar="FILE", help="with --model or --compare: save the picture")
    args = parser.parse_args()

    pak = Pak(args.pak)
    if f"maps/{args.map}.bsp" not in pak:
        parser.error("levels there: " + " ".join(name[5:-4] for name in pak.names(r"maps/.*\.bsp")))
    level = Level(pak, args.map)
    eye, yaw = level.start()
    eye, yaw = args.at or eye, yaw if args.yaw is None else args.yaw

    if args.find_route:
        return find_route(level, eye, yaw, args.find_route)
    route = Route.load(args.route) if args.route else None

    def ready(link, pages=1):
        started = time.perf_counter()
        view = View(Device(link, W, H, pages), level, args.gamma, args.filter)
        print(f"{args.map}: {len(level.counts)} faces ({(level.kind == LIT).sum()} with a light map), {len(view.textures)} textures, "
              f"{len(view.pages)} pages of light maps; {view.device.textures.next / 1e6:.2f} million words, made ready in {time.perf_counter() - started:.1f} s")
        return view

    def one_picture(link):
        view = ready(link)
        solids = Solids(level)
        life = Alive(level, Doors(solids))
        for _ in range(round(args.time * 60)):
            life.move(1 / 60, np.asarray(eye) - (0, 0, 22) + Player.LOW, np.asarray(eye) - (0, 0, 22) + Player.TALL)
        view.follow(solids, life)
        view.device.raster.clear_stats()
        stats, made = view.draw(eye, yaw, args.pitch)
        done = view.device.raster.stats()
        print(f"seen: {stats.polygons} polygons in {stats.calls} draw calls; in view {stats.drawn}, {stats.clipped} of them cut; {stats.triangles} triangles")
        print(f"drawn: {done['pixels']} pixels, {done['written']} written, {done['fetched']} blocks fetched; {2 * stats.words / 1000:.1f} kB of vertices and indices")
        print(f"PC: {1000 * made:.1f} ms to choose, {1000 * stats.prepare:.1f} ms to transform and clip")
        for line in view.device.report():
            print(line)
        view.device.gfx.sync()
        return list(link.mem_read(0, W * H))

    if args.model:
        words = one_picture(ModelLink())
    else:
        with open_link(args) as link:
            wrong = raster.wrong_version(raster.capabilities(link))
            if wrong:
                sys.exit(f"{wrong} (make prog), or add --model")
            if not raster.has_two_textures(link):
                sys.exit("the design on the board has no second texture: load a newer one (make prog), or add --model")
            if args.compare:
                words = one_picture(link)
                link.fb_show(0)
            else:
                view = ready(link, PAGES)
                if args.bench:
                    bench(view, args.bench)
                elif route:
                    ride(view, route)
                else:
                    visit(view, Visit(view, eye, yaw, args.pitch, args.fly), args.record, args.flash)
                return 0
        wrong = sum(a != b for a, b in zip(words, one_picture(ModelLink())))
        print(f"{wrong} of {len(words)} pixels differ from the model's" if wrong else "the same as the model's, every pixel")
        if wrong:
            return 1
    if args.out:
        save(words, args.out)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except HostLinkError as error:
        sys.exit(f"walk.py: {error}")
