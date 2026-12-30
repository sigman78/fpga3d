"""Scenes to measure the graphics unit and the library with, so that no choice rests on one program (docs/draw-calls.md). Each stands for a kind of load:

    terrain    a large mesh in one draw, near and far at once, with a texture that repeats beyond the range of a vertex's u and v
    shuffled   the same mesh with its triangles in random order: the worst case for a vertex buffer
    optimized  the shuffled one after mesh.optimize, as a program would load it
    knot       a smooth closed mesh of 6,000 vertices, colours and no texture; half of it faces away
    strips     the same mesh as triangle strips
    boxes      400 small objects with sharp edges: a draw call, a transform and one of four textures for each

    python sw/host/workloads.py knot --step 3 --out knot.png          one picture, on the reference model

A program makes one with WORKLOADS[name](device) and draws it with .draw(step), step 0 to STEPS - 1: each is another view. `make replay` measures them.
"""

import argparse
import sys
from pathlib import Path

import numpy as np

import raster
from gpu import Device, Sampler, perspective
from mesh import optimize

W, H, STEPS, NEAR = 320, 240, 8, 0.5
SUN = np.array([0.5, 0.8, 0.33])
SKY = (0.45, 0.6, 0.8)


def look(eye, at):
    """The view from `eye` towards `at`; y is up."""
    eye, back = np.asarray(eye, float), np.asarray(eye, float) - at
    back = back / np.linalg.norm(back)
    right = np.cross((0, 1, 0), back)
    right /= np.linalg.norm(right)
    out = np.eye(4)
    out[:3, :3] = right, np.cross(back, right), back
    out[:3, 3] = -out[:3, :3] @ eye
    return out


def grid(rows, columns, closed=False):
    """The triangles of a grid of `rows` x `columns` vertices, numbered row by row, counter-clockwise if rows go down and columns to the right. `closed`: the last row and
    column are joined to the first."""
    down, right = np.meshgrid(np.arange(rows - (not closed)), np.arange(columns - (not closed)), indexing="ij")
    at = lambda r, c: ((r % rows) * columns + c % columns).ravel()  # noqa: E731
    a, b, c, d = at(down, right), at(down + 1, right), at(down, right + 1), at(down + 1, right + 1)
    return np.stack([a, b, c, c, b, d], axis=1).ravel().astype(np.uint32)


def lit(normals, color=(1.0, 1.0, 1.0)):
    normals = normals / np.linalg.norm(normals, axis=1, keepdims=True)
    return np.clip(0.3 + 0.7 * normals @ (SUN / np.linalg.norm(SUN)), 0.15, 1)[:, None] * np.asarray(color)


def pattern(size, seed, tint):
    """A texture of noise and lines, `size` texels wide and high, which repeats without a seam."""
    rng = np.random.default_rng(seed)
    noise = sum(np.kron(rng.random((n, n)), np.ones((size // n, size // n))) / k for k, n in enumerate((8, 32, size), 1)) / (1 + 1 / 2 + 1 / 3)
    noise[::size // 4] *= 0.6
    noise[:, ::size // 4] *= 0.6
    return np.clip((0.4 + 0.7 * noise)[:, :, None] * tint, 0, 1)


class Workload:
    """`triangles`: how many there are, before anything is culled."""

    def __init__(self, device):
        self.device, self.projection = device, perspective(75, device.width / device.height, NEAR)

    def draw(self, step):
        """Draw view number `step`. Returns the pass's Stats."""
        frame = self.device.begin_pass(clear_color=SKY, clear_depth=1.0)
        self.fill(frame, step)
        return frame.end()


class Terrain(Workload):
    SIDE, WIDE, REPEATS = 96, 192.0, 32                       # cells a side, units a side, how often the texture fits

    def __init__(self, device, shuffled=False, optimized=False):
        super().__init__(device)
        n = self.SIDE + 1
        z, x = np.meshgrid(np.linspace(-0.5, 0.5, n) * self.WIDE, np.linspace(-0.5, 0.5, n) * self.WIDE, indexing="ij")
        y = self.height(x, z)
        slope = np.stack([self.height(x - 0.1, z) - self.height(x + 0.1, z), np.full_like(x, 0.2), self.height(x, z - 0.1) - self.height(x, z + 0.1)], axis=2)
        part = np.linspace(0, self.REPEATS, n)
        self.vertices = device.create_buffer({"position": np.stack([x, y, z], axis=2).reshape(-1, 3), "color": lit(slope.reshape(-1, 3)),
                                              "uv0": np.stack([np.tile(part, n), np.repeat(part, n)], axis=1)})
        triangles = grid(n, n).reshape(-1, 3)
        if shuffled:
            triangles = np.random.default_rng(5).permutation(triangles)
        if optimized:
            triangles = optimize(triangles)[0].reshape(-1, 3)
        self.triangles, self.indices = len(triangles), device.create_buffer(triangles.ravel())
        self.ground = device.create_texture(pattern(128, 1, (0.7, 0.9, 0.5)))
        self.pipeline = device.create_pipeline(cull="back", depth_compare="less")

    @staticmethod
    def height(x, z):
        return 5 * np.sin(x / 17) * np.cos(z / 13) + 2 * np.sin(x / 5 + 1) * np.sin(z / 6) + 0.5 * np.sin(x / 2) * np.cos(z / 2.3)

    def fill(self, frame, step):
        turn = 2 * np.pi * step / STEPS
        x, z = 45 * np.cos(turn), 45 * np.sin(turn)
        eye = np.array([x, self.height(x, z) + 6, z])
        ahead = np.array([-np.sin(turn), -0.2, np.cos(turn)])
        frame.set_pipeline(self.pipeline)
        frame.set_texture(0, self.ground, Sampler())
        frame.set_vertex_buffer(self.vertices)
        frame.set_index_buffer(self.indices)
        frame.set_uniforms(transform=self.projection @ look(eye, eye + ahead))
        frame.draw_indexed(0, self.indices.count)


class Shuffled(Terrain):
    def __init__(self, device):
        super().__init__(device, shuffled=True)


class Optimized(Terrain):
    def __init__(self, device):
        super().__init__(device, shuffled=True, optimized=True)


class Knot(Workload):
    ALONG, AROUND = 300, 20

    def __init__(self, device, strips=False):
        super().__init__(device)
        along, around = np.meshgrid(np.arange(self.ALONG) * 2 * np.pi / self.ALONG, np.arange(self.AROUND) * 2 * np.pi / self.AROUND, indexing="ij")
        middle = lambda t: np.stack([(2 + np.cos(3 * t)) * np.cos(2 * t), (2 + np.cos(3 * t)) * np.sin(2 * t), np.sin(3 * t)], axis=-1)  # noqa: E731
        ahead = middle(along + 1e-4) - middle(along - 1e-4)
        side = np.cross(ahead, middle(along) + (0, 0, 9))
        side /= np.linalg.norm(side, axis=2, keepdims=True)
        up = np.cross(side, ahead)
        up /= np.linalg.norm(up, axis=2, keepdims=True)
        out = np.cos(around)[..., None] * side + np.sin(around)[..., None] * up
        hue = np.stack([0.6 + 0.4 * np.cos(along + shift) for shift in (0, 2.1, 4.2)], axis=2).reshape(-1, 3)
        self.vertices = device.create_buffer({"position": (middle(along) + 0.45 * out).reshape(-1, 3), "color": lit(out.reshape(-1, 3)) * hue})
        indices = grid(self.ALONG, self.AROUND, closed=True)
        self.triangles = len(indices) // 3
        if strips:
            row, column = np.meshgrid(np.arange(self.ALONG), np.arange(self.AROUND + 1) % self.AROUND, indexing="ij")
            pairs = np.stack([row * self.AROUND + column, (row + 1) % self.ALONG * self.AROUND + column], axis=2).reshape(self.ALONG, -1)
            indices = np.hstack([pairs, np.full((self.ALONG, 1), 0xFFFFFFFF)]).ravel().astype(np.uint32)
        self.indices = device.create_buffer(indices)
        self.pipeline = device.create_pipeline(topology="triangle_strip" if strips else "triangle_list", cull="back", depth_compare="less")

    def fill(self, frame, step):
        turn = 2 * np.pi * step / STEPS
        eye = np.array([np.sin(turn), 0.4 * np.sin(2 * turn), np.cos(turn)]) * 5.5
        frame.set_pipeline(self.pipeline)
        frame.set_texture(0, None)
        frame.set_vertex_buffer(self.vertices)
        frame.set_index_buffer(self.indices)
        frame.set_uniforms(transform=self.projection @ look(eye, (0, 0, 0)))
        frame.draw_indexed(0, self.indices.count)


class Strips(Knot):
    def __init__(self, device):
        super().__init__(device, strips=True)


class Boxes(Workload):
    COUNT = 400

    def __init__(self, device):
        super().__init__(device)
        places, normals = [], []
        for axis in range(3):
            for sign in (1, -1):
                normal, one = np.zeros(3), np.zeros(3)
                normal[axis], one[(axis + 1) % 3] = sign, 1
                other = np.cross(normal, one)
                places += [normal + s * one + t * other for s, t in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
                normals += [normal] * 4
        self.vertices = device.create_buffer({"position": np.array(places) / 2, "color": lit(np.array(normals)), "uv0": np.tile([(0, 1), (1, 1), (1, 0), (0, 0)], (6, 1))})
        self.indices = device.create_buffer((4 * np.arange(6)[:, None] + (0, 1, 2, 0, 2, 3)).ravel().astype(np.uint16))
        self.triangles = 12 * self.COUNT
        self.textures = [device.create_texture(pattern(64, 10 + n, tint)) for n, tint in enumerate(((1, 0.6, 0.4), (0.5, 0.8, 1), (0.9, 0.9, 0.5), (0.8, 0.8, 0.8)))]
        rng = np.random.default_rng(7)
        self.places, self.axes, self.sizes = rng.uniform(-14, 14, (self.COUNT, 3)), rng.normal(size=(self.COUNT, 3)), rng.uniform(0.6, 1.8, self.COUNT)
        self.axes /= np.linalg.norm(self.axes, axis=1, keepdims=True)
        self.pipeline = device.create_pipeline(cull="back", depth_compare="less")

    def fill(self, frame, step):
        turn = 2 * np.pi * step / STEPS
        view = self.projection @ look((24 * np.sin(turn), 6, 24 * np.cos(turn)), (0, 0, 0))
        frame.set_pipeline(self.pipeline)
        frame.set_vertex_buffer(self.vertices)
        frame.set_index_buffer(self.indices)
        for n in np.argsort(np.arange(self.COUNT) % len(self.textures), kind="stable").tolist():
            x, y, z = self.axes[n]
            cross = np.array([(0, -z, y), (z, 0, -x), (-y, x, 0)])
            model = np.eye(4)
            model[:3, :3] = self.sizes[n] * (np.eye(3) + np.sin(turn + n) * cross + (1 - np.cos(turn + n)) * cross @ cross)      # turned about its axis
            model[:3, 3] = self.places[n]
            frame.set_texture(0, self.textures[n % len(self.textures)], Sampler())
            frame.set_uniforms(transform=view @ model)
            frame.draw_indexed(0, self.indices.count)


WORKLOADS = {"terrain": Terrain, "shuffled": Shuffled, "optimized": Optimized, "knot": Knot, "strips": Strips, "boxes": Boxes}


def main():
    parser = argparse.ArgumentParser(description="One picture of a workload, drawn on the reference model.")
    parser.add_argument("name", choices=list(WORKLOADS))
    parser.add_argument("--step", type=int, default=0, help=f"which view, 0 to {STEPS - 1}")
    parser.add_argument("--out", metavar="FILE", help="save the picture")
    args = parser.parse_args()
    from corridor import ModelLink
    link = ModelLink()
    workload = WORKLOADS[args.name](Device(link, W, H, fmt="indexed"))
    stats = workload.draw(args.step)
    print(f"{args.name}, view {args.step}: {workload.triangles} triangles, {stats.triangles} drawn from {stats.vertices} vertices, {2 * stats.words / 1000:.0f} kB; {stats.clipped} clipped, {stats.culled} culled")
    if args.out:
        from PIL import Image
        words = np.array(link.mem_read(0, W * H)).reshape(H, W)
        Image.fromarray(np.stack([(words >> 11) * 255 // 31, (words >> 5 & 63) * 255 // 63, (words & 31) * 255 // 31], axis=2).astype(np.uint8)).save(args.out)


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "sim" / "models"))
    main()
