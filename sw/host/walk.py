"""A level of Quake 2 drawn by the FPGA's rasteriser, through sw/host/gl.py.

    python sw/host/walk.py PAK --link ft245                                   # fly through it, on the board
    python sw/host/walk.py PAK --link ft245 --bench 60                        # how long frames take, at 60 places
    python sw/host/walk.py PAK --link ft245 --compare                         # one picture, on the board and on the model
    python sw/host/walk.py PAK --model --out view.png                         # where the player starts
    python sw/host/walk.py PAK --model --at 128 -320 60 --yaw 90 --out view.png

PAK is the game's pak0.pak: the free demo's will do. It is not in this repository, and pictures made of it do not belong here (sw/host/bsp.py).

The picture is on the board's monitor. A window on the PC takes the keys and the mouse and shows how long each part of a frame takes. W A S D
move, the mouse or the arrow keys turn, Space and C go up and down, Shift is faster; F goes to the next filter (gl.FILTERS), P prints where the eye
is, as arguments for this program; Esc ends.

There are no walls to run into yet, the lights are steady, water stands still, and there are no monsters.
"""

import argparse
import collections
import sys
import time

import numpy as np

import gl as opengl
import raster
from bsp import CLEAR, LIT, PLAIN, SKY, Level, Pak, vector
from gl import FILTERS, GL
from hostlink import FRAMES, HostLinkError, add_link_options, open_link

W, H = 320, 240
NEAR = 4.0
GAMMA = 1.7            # the game is dark, and was made for monitors set brighter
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

    def __init__(self, gl, level, gamma=1.0):
        """`gamma`: every colour c of the picture, 0 to 1, is c ** (1 / gamma): above 1 the dark parts are
        brighter. It is done to the textures and light maps, whose products the colours are, so it costs nothing
        later; the light maps make up for the doubling (tex_env) not being raised to that power."""
        self.gl, self.level = gl, level
        gl.filter = "auto"

        def bright(picture, scale=1.0):
            return (picture / 255.0) ** (1 / gamma) * scale

        used = set(level.texture[level.kind <= CLEAR].tolist())
        self.textures = {n: gl.tex_image_2d(bright(level.picture(level.texture_names[n]))) for n in sorted(used)}
        self.sky = {side: gl.tex_image_2d(bright(picture), mipmap=False, clamp=True) for side, picture in (level.sky() or {}).items()}
        self.pages = [gl.tex_image_2d(bright(page, 2 ** (1 / gamma) / 2), mipmap=False, second=True) for page in level.pages]
        self.projection = opengl.perspective(90, W / H, NEAR)
        self.clusters = [-1]

    def faces(self, eye):
        """The faces to draw: those that may be seen from here and are turned to the eye, as Level sorted them."""
        level = self.level
        clusters = level.eye_clusters(eye)
        if clusters[0] >= 0:                         # inside a wall: what was seen before it (from nowhere, all of the level would be)
            self.clusters = clusters
        faces = level.visible(*self.clusters)
        return faces[level.normals[faces] @ eye > level.dists[faces]]

    def draw(self, eye, yaw, pitch=0.0):
        """Draw the level as seen from `eye`. Returns the Stats, and the seconds that it took to choose the faces and make the draw calls."""
        started = time.perf_counter()
        gl, level = self.gl, self.level
        eye = np.asarray(eye, float)
        gl.load_matrix("projection", self.projection)
        gl.load_matrix("modelview", view_matrix(eye, yaw, pitch))
        gl.clear()                                   # (sent at once: the FPGA does it while the PC works out the frame)
        if hasattr(gl.link, "flush"):
            gl.link.flush()
        faces = self.faces(eye)
        kinds = level.kind[faces]

        gl.enable("depth_test")
        gl.disable("blend")
        gl.color(1, 1, 1)
        gl.depth_mask(True)
        gl.depth_func("less")
        gl.tex_env("modulate2x")                     # (the game's light maps: 128 is a wall as its texture is)
        self._draw(faces[kinds <= PLAIN])
        if self.sky and (kinds == SKY).any():
            gl.depth_func("lequal")                  # where nothing is: at the farthest depth
            self._draw_sky(eye)
        clear = faces[kinds == CLEAR]
        if len(clear):
            away = ((level.middles[clear] - eye) ** 2).sum(axis=1)
            gl.enable("blend")
            gl.blend_func("src_alpha", "one_minus_src_alpha")
            gl.depth_mask(False)
            gl.depth_func("less")
            self._draw(clear[np.argsort(-away, kind="stable")])
        made = time.perf_counter() - started
        return gl.flush(), made

    def _draw(self, faces):
        """Draw these faces in this order: a draw call for each run of them with the same textures."""
        if not len(faces):
            return
        gl, level = self.gl, self.level
        counts = level.counts[faces]
        begins = np.cumsum(counts) - counts
        rows = np.repeat(level.starts[faces] - begins, counts) + np.arange(int(counts.sum()))
        points, tex_coords, light_coords = level.points[rows], level.tex_coords[rows], level.light_coords[rows]
        like = np.stack([level.texture[faces], level.page[faces], np.rint(100 * level.alpha[faces]).astype(int)])
        firsts = np.append(0, np.flatnonzero((like[:, 1:] != like[:, :-1]).any(axis=0)) + 1).tolist()
        for first, last in zip(firsts, firsts[1:] + [len(faces)]):
            face = faces[first]
            begin, end = int(begins[first]), int(begins[last - 1] + counts[last - 1])
            page = int(level.page[face])
            gl.bind_texture(0, self.textures[int(level.texture[face])])
            gl.bind_texture(1, self.pages[page] if page >= 0 else None)
            if level.kind[face] == CLEAR:
                gl.color(1, 1, 1, float(level.alpha[face]))
            gl.multi_draw_arrays(counts[first:last], points[begin:end], tex_coords[begin:end], light_coords[begin:end] if page >= 0 else None,
                                 surfaces=level.surfaces[faces[first:last]])

    def _draw_sky(self, eye):
        self.gl.bind_texture(1, None)
        for side, axes in SKY_SIDES.items():
            corners = np.array([(-1, -1, 1), (-1, 1, 1), (1, 1, 1), (1, -1, 1)], float)       # across, up, away
            points = np.stack([np.sign(axis) * corners[:, abs(axis) - 1] for axis in axes], axis=1) * FAR_AWAY + eye
            self.gl.bind_texture(0, self.sky[side])
            self.gl.multi_draw_arrays([4], points, np.stack([(corners[:, 0] + 1) / 2, (1 - corners[:, 1]) / 2], axis=1))


Timing = collections.namedtuple("Timing", "choose prepare send draw wait total fpga pixels fetched triangles kbytes")
Timing.__doc__ = """How long a frame took, in ms: to choose the faces, to transform and clip, to send, then until the FPGA had drawn it, then until the
next could begin; and all of it. `fpga`: how long the rasteriser was busy. And how much it was."""

REFRESH_MS = 1000 / 59.52


class Pages:
    """Three pictures in the board's memory, drawn in turn.

    A frame that is done within one refresh of the screen waits until it is on it, and then the next one begins: the least lag. One that takes longer does not
    wait, or it would be seen for two or three whole refreshes; that is what the third picture is for."""

    COUNT = 3

    def __init__(self, view):
        self.view, self.gl, self.page = view, view.gl, 0
        self.before = -1           # FRAMES when the last picture was shown

    def frame(self, eye, yaw, pitch):
        """Draw a frame, show it, and return when the next one can begin."""
        gl, link, r = self.gl, self.gl.link, self.gl.raster
        started = time.perf_counter()
        self.page = (self.page + 1) % self.COUNT
        gl.draw_buffer(self.page * W * H)
        r.clear_stats()
        stats, choose = self.view.draw(eye, yaw, pitch)
        gl.gfx.show()
        link.flush()
        sent = time.perf_counter()
        # The answer to a read comes when everything before it is done.
        names = list(raster.COUNTERS)
        frame, *counted = link.read_many([FRAMES] + [raster.RAST_COUNTERS + 4 * n for n in range(len(names))])
        counted = dict(zip(names, counted))
        drawn = time.perf_counter()
        # At each start of a refresh the picture shown last gets on the screen. The next page to draw into is the one from before the last two: it is off the
        # screen once there has been a refresh since the last but one was shown.
        until = frame if 1000 * (drawn - started) < REFRESH_MS else self.before
        now = frame
        while now <= until:
            now = link.read(FRAMES)
        self.before = frame
        ended = time.perf_counter()
        ms = [1000 * part for part in (choose, stats.prepare, sent - started - choose - stats.prepare, drawn - sent, ended - drawn, ended - started)]
        return Timing(*ms, 1000 * counted["clocks"] / raster.CLOCK_HZ, counted["pixels"], counted["fetched"], stats.triangles, 2 * stats.words / 1000)


class Flyer:
    """Where the eye is and looks, and how the keys move it."""

    SPEED, TURN = 320.0, 120.0          # units (the game's players run 300) and degrees a second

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


def fly(view, flyer):
    """The window and its loop, until Esc."""
    import pygame

    pygame.init()
    window = pygame.display.set_mode((560, 300))
    pygame.display.set_caption("walk: click here for keys and mouse")
    font = pygame.font.SysFont("monospace", 16)
    pygame.event.set_grab(True)
    pygame.mouse.set_visible(False)
    pygame.mouse.get_rel()
    pages, recent, then = Pages(view), collections.deque(maxlen=60), time.perf_counter()
    try:
        while True:
            for event in pygame.event.get():
                if event.type == pygame.QUIT or event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE:
                    return
                if event.type == pygame.KEYDOWN and event.key == pygame.K_f:
                    view.gl.filter = FILTERS[(FILTERS.index(view.gl.filter) + 1) % len(FILTERS)]
                    recent.clear()
                if event.type == pygame.KEYDOWN and event.key == pygame.K_p:
                    print("--at " + " ".join(f"{part:.0f}" for part in flyer.eye) + f" --yaw {flyer.yaw:.0f} --pitch {flyer.pitch:.0f}", flush=True)
            now = time.perf_counter()
            seconds, then = min(now - then, 0.1), now
            keys, (across, down) = pygame.key.get_pressed(), pygame.mouse.get_rel()
            held = lambda plus, minus: int(keys[plus]) - int(keys[minus])  # noqa: E731
            turn = flyer.TURN * seconds
            flyer.turn(-0.15 * across + turn * held(pygame.K_LEFT, pygame.K_RIGHT), -0.15 * down + turn * held(pygame.K_UP, pygame.K_DOWN))
            flyer.move(seconds, held(pygame.K_w, pygame.K_s), held(pygame.K_d, pygame.K_a), held(pygame.K_SPACE, pygame.K_c), keys[pygame.K_LSHIFT])
            recent.append(pages.frame(flyer.eye, flyer.yaw, flyer.pitch))
            if len(recent) % 10 == 0:
                window.fill((16, 16, 24))
                for n, line in enumerate(report(recent, view.gl.filter)):
                    window.blit(font.render(line, True, (220, 220, 220)), (12, 10 + 22 * n))
                pygame.display.flip()
    finally:
        pygame.quit()


def report(timings, name):
    """Lines of text about these frames: the middle one of each number, and the largest."""
    table = np.array(timings)
    middle, most = np.median(table, axis=0), table.max(axis=0)
    texts = {"choose": "PC: choose faces", "prepare": "PC: transform, clip", "send": "PC: send", "draw": "wait for drawing", "wait": "wait for the screen",
             "total": "whole frame", "fpga": "FPGA busy"}
    lines = [f"{1000 / middle[Timing._fields.index('total')]:.0f} frames a second, filter {name}", f"{'ms':22}{'middle':>8}{'most':>8}"]
    lines += [f"{text:22}{middle[Timing._fields.index(field)]:8.1f}{most[Timing._fields.index(field)]:8.1f}" for field, text in texts.items()]
    lines += [f"{field:22}{middle[Timing._fields.index(field)]:8.0f}{most[Timing._fields.index(field)]:8.0f}" for field in ("triangles", "kbytes", "pixels")]
    return lines


def places(level, count):
    """The same places every time: where the level has things, looking somewhere."""
    rnd = np.random.default_rng(9)
    things = [vector(entity["origin"]) + (0, 0, 22) for entity in level.entities
              if "origin" in entity and entity["classname"].startswith(("monster_", "item_", "weapon_", "ammo_", "info_player", "path_corner"))]
    return [(things[rnd.integers(len(things))], float(rnd.integers(0, 360))) for _ in range(count)]


def bench(view, count):
    """At each place some frames, turning by a degree each; the first is not counted: a player does not jump."""
    pages = Pages(view)
    spots = places(view.level, count)
    for name in FILTERS:
        view.gl.filter = name
        table = np.array([[pages.frame(eye, yaw + turn, 0) for turn in range(4)][1:] for eye, yaw in spots]).reshape(-1, len(Timing._fields))
        print(f"filter {name}, {len(table)} frames: {1000 * len(table) / table[:, 5].sum():.0f} a second, "
              f"{(table[:, 5] < REFRESH_MS + 1).mean():.0%} of them within one refresh of the screen")
        print("            " + "".join(f"{field:>10}" for field in Timing._fields))
        for text, part in (("median", 50), ("95%", 95), ("most", 100)):
            print(f"    {text:8}" + "".join(f"{number:10.1f}" for number in np.percentile(table, part, axis=0)))


def main():
    from corridor import ModelLink, save

    parser = argparse.ArgumentParser(description="A level of Quake 2, drawn by the FPGA's rasteriser.")
    add_link_options(parser)
    parser.add_argument("pak", help="the game's pak0.pak")
    parser.add_argument("--map", default="demo1", help="which level (default demo1)")
    parser.add_argument("--at", type=float, nargs=3, metavar=("X", "Y", "Z"), help="where the eye is (default: where the player starts)")
    parser.add_argument("--yaw", type=float, help="the direction, in degrees to the left from the x axis")
    parser.add_argument("--pitch", type=float, default=0.0, help="degrees up")
    parser.add_argument("--gamma", type=float, default=GAMMA, help=f"brighter dark parts (default {GAMMA}; 1: as the level's files have it)")
    parser.add_argument("--filter", choices=FILTERS, default="auto", help="auto (default): trilinear only where a line would show without")
    parser.add_argument("--model", action="store_true", help="one picture, on the reference model: no board")
    parser.add_argument("--compare", action="store_true", help="one picture, on the board and on the model, and compare them")
    parser.add_argument("--bench", type=int, metavar="N", help="on the board: how long frames take at N places, with each filter")
    parser.add_argument("--out", metavar="FILE", help="with --model or --compare: save the picture")
    args = parser.parse_args()

    pak = Pak(args.pak)
    if f"maps/{args.map}.bsp" not in pak:
        parser.error("levels there: " + " ".join(name[5:-4] for name in pak.names(r"maps/.*\.bsp")))
    level = Level(pak, args.map)
    eye, yaw = level.start()
    eye, yaw = args.at or eye, yaw if args.yaw is None else args.yaw

    def ready(link, fmt):
        started = time.perf_counter()
        view = View(GL(link, 0, W, H, textures=Pages.COUNT * W * H, fmt=fmt), level, args.gamma)
        view.gl.filter = args.filter
        print(f"{args.map}: {len(level.counts)} faces ({(level.kind == LIT).sum()} with a light map), {len(view.textures)} textures, "
              f"{len(view.pages)} pages of light maps; {view.gl.textures.next / 1e6:.2f} million words, made ready in {time.perf_counter() - started:.1f} s")
        return view

    def one_picture(link, fmt="indexed"):
        view = ready(link, fmt)
        view.gl.raster.clear_stats()
        stats, made = view.draw(eye, yaw, args.pitch)
        done = view.gl.raster.stats()
        print(f"seen: {stats.polygons} polygons in {stats.calls} draw calls; in view {stats.drawn}, {stats.clipped} of them cut; {stats.triangles} triangles")
        print(f"drawn: {done['pixels']} pixels, {done['written']} written, {done['fetched']} blocks fetched; {2 * stats.words / 1000:.1f} kB of vertices and indices")
        print(f"PC: {1000 * made:.1f} ms to choose, {1000 * stats.prepare:.1f} ms to transform and clip")
        view.gl.gfx.sync()
        return list(link.mem_read(0, W * H))

    if args.model:
        words = one_picture(ModelLink())
    else:
        with open_link(args) as link:
            fmt = raster.format_of(link)
            if fmt != "indexed" or not raster.has_two_textures(link):
                sys.exit("the design on the board has no indexed triangles or no second texture: load a newer one (make prog), or add --model")
            if args.compare:
                words = one_picture(link, fmt)
                link.fb_show(0)
            else:
                view = ready(link, fmt)
                if args.bench:
                    bench(view, args.bench)
                else:
                    fly(view, Flyer(eye, yaw, args.pitch))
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
