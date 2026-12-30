"""The FPGA's vertex buffer, by hand: for tests of the hardware. The library (sw/host/raster.py) loads whole batches and draws them, Raster.send_batch and
Raster.draw_batch. A test wants more: vertices that stay from one draw to the next, at the indices it says, some of them written again, and indices that go on at 0 after 255;
and one triangle at a time, by its three vertices (BufferRaster.triangle)."""

import collections
import math
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "sw" / "host"))

from raster import (INDEX_RESTART, M16, MAX_COORD, MAX_UV, MAX_UV_PERSP, MODE_MIP, MODE_PERSP, MODE_PERSP_COLOR, MODE_SHADE, MODE_TEXTURE,  # noqa: E402
                    MODE_TWO_TEXTURES, MODE_VERTEX_ALPHA, PRIM_CULL, PRIM_CULL_CCW, PRIMS, RAST_COLOR, RAST_INDEX, RAST_PRIM, RAST_VTX_ADDR, RAST_VTX_DATA,
                    SUB, VTX_COUNT, Raster, check_colours, one_over_w)
from exact_setup import Triangle  # noqa: E402

Vertex = collections.namedtuple("Vertex", "x y z colour u v w u2 v2", defaults=(None, None))
Vertex.__doc__ = """A vertex as the FPGA's vertex buffer holds it: x and y in sub-pixels,
depth; (red, green, blue), (red, green, blue, alpha) or None; u and v as whole numbers of 1/65536 of a
texel, or None; w, the 32 bits of its 1/w, or None; u2 and v2, for a second texture, as u and v, or None."""


def make_vertex(point, colour=None, uv=None, w=None, uv2=None):
    """A Vertex from a `point` (x, y, z) in sub-pixels, with its attributes:
    `colour`, (red, green, blue) or (red, green, blue, alpha), 0..255 each;
    `uv`, (u, v) in texels; `w`, its distance (without `uv` it is for
    the colour in perspective: only then is it given); `uv2`, with `uv`: (u, v)
    in the second texture."""
    x, y, z = point
    if not (abs(x) <= MAX_COORD and abs(y) <= MAX_COORD and 0 <= z <= 65535):
        raise ValueError(f"vertex {point} is out of range")
    if colour is not None:
        check_colours([colour])
    for pair in (uv, uv2):
        if pair is not None and max(abs(part) for part in pair) > (MAX_UV if w is None else MAX_UV_PERSP):
            raise ValueError(f"texture coordinates {pair} are out of range")
    if w is not None and not w > 0:
        raise ValueError("a distance is not above 0")
    u, v = (math.floor(part * 65536 + 0.5) for part in uv) if uv is not None else (None, None)
    u2, v2 = (math.floor(part * 65536 + 0.5) for part in uv2) if uv is not None and uv2 is not None else (None, None)
    near = int(one_over_w(np.array([float(w)]))[0]) if w is not None and (uv is not None or colour is not None) else None
    return Vertex(x, y, z, tuple(colour) if colour is not None else None, u, v, near, u2, v2)


def vertex_words(vert):
    """The words of a Vertex, as they are written to RAST_VTX_DATA in the mode
    that has what it has."""
    words = [vert.x & M16, vert.y & M16, vert.z]
    if vert.colour is not None:
        red, green, blue, alpha = (*(round(part) for part in vert.colour), 0)[:4]
        words += [red << 8 | green, alpha << 8 | blue]
    for value in (vert.u, vert.v, vert.w, vert.u2, vert.v2):
        if value is not None:
            words += [value & M16, (value >> 16) & M16]
    return words


def has_alpha(colours):
    """Whether these vertex colours have an alpha."""
    return colours is not None and len(colours) > 0 and all(colour is not None and len(colour) == 4 for colour in colours)


def around_zero(uvs, wrap):
    """A triangle's texture coordinates, all three moved by whole textures so that the middle of
    their range is within half a texture of 0. `wrap`: the texture's (width, height), None for one that is
    clamped: that coordinate stays where it is."""
    columns = []
    for values, period in zip(zip(*uvs), wrap):
        shift = period * math.floor((min(values) + max(values)) / 2 / period + 0.5) if period else 0
        columns.append([value - shift for value in values])
    return list(zip(*columns))


def primitives(indices, topology):
    """The triangles that a run of `indices` makes, by its `topology`: a
    "list" (every three), a "strip" (each with the two before it) or a "fan"
    (each with the first and the one before it): for each, the place in the
    run of the index that completes it, and its three indices in the order
    the FPGA takes them in. (A strip's every second triangle has the other
    winding; the FPGA knows.)"""
    if topology == "list":
        return [(at + 2, tuple(indices[at:at + 3])) for at in range(0, len(indices) - 2, 3)]
    if topology == "strip":
        return [(at + 2, tuple(indices[at:at + 3])) for at in range(len(indices) - 2)]
    return [(at + 2, (indices[0], indices[at + 1], indices[at + 2])) for at in range(len(indices) - 2)]


class BufferRaster(Raster):
    """A Raster with calls for the vertex buffer itself. It knows what it has loaded, and draws nothing else."""

    def __init__(self, *args, **more):
        self._loaded = {}        # index -> Vertex
        super().__init__(*args, **more)

    def _load_vertices(self, first, verts):
        """Write Vertices, which all have the same attributes, from index
        `first` on."""
        if not verts:
            return
        has = verts[0]
        # (1/w without texture is there only for colour in perspective: the FPGA expects it only with that bit.)
        self._set_mode((MODE_SHADE, MODE_TEXTURE, MODE_PERSP, MODE_TWO_TEXTURES, MODE_VERTEX_ALPHA, MODE_PERSP_COLOR),
                       (has.colour is not None, has.u is not None, has.w is not None, has.u2 is not None, has_alpha([has.colour]),
                        self._persp_color and has.colour is not None and has.w is not None))
        first %= VTX_COUNT
        if self._vtx_addr != first:
            self.link.write(RAST_VTX_ADDR, first)
        self._block(RAST_VTX_DATA, [word for vert in verts for word in vertex_words(vert)])
        self._vtx_addr = (first + len(verts)) % VTX_COUNT
        self._loaded.update(((first + i) % VTX_COUNT, vert) for i, vert in enumerate(verts))

    def triangle(self, a, b, c, color=0xFFFF, colors=None, uvs=None, ws=None, uvs2=None, cull=None):
        """One triangle, as three vertices of its own. (x, y, z) each, and the rest as for
        draw_batch(), three of each; u and v are moved by whole textures, so that they are near 0. Returns whether the
        triangle has any pixels: one that has none is not sent."""
        points = [(round(x * SUB), round(y * SUB)) for x, y, _z in (a, b, c)]
        for x, y in points:
            if max(abs(x), abs(y)) > MAX_COORD:
                raise ValueError(f"vertex {x}, {y} is out of range")
        if self._tex2_size is None:
            uvs2 = None
        if uvs is not None:
            self._check_clamped(uvs)
        if uvs is not None and uvs2 is not None:
            self._check_clamped(uvs2, self._tex2_clamp)
        if ws is not None and uvs is not None:
            wrap = lambda size, clamp: [None if clamped else side for side, clamped in zip(size, clamp)]  # noqa: E731
            uvs = around_zero(uvs, wrap(self._tex_size, self._tex_clamp) if self._tex_size else (None, None))
            uvs2 = around_zero(uvs2, wrap(self._tex2_size, self._tex2_clamp)) if uvs2 is not None else None
        first = self._next
        verts = self._vertices((a, b, c), colors, uvs, ws, uvs2)
        if not Triangle(*points, height=self.height).drawn:
            return False
        self._load_vertices(first, verts)
        self._next = (first + 3) % VTX_COUNT
        self.draw_indexed([first, first + 1, first + 2], "list", cull, color)
        return True

    def alloc_vertices(self, count):
        """The first of `count` indices in a row that triangle() will not
        take for its own vertices (it takes three for each triangle, round
        and round all 256), for load_vertices()."""
        if not 0 < count <= VTX_COUNT:
            raise ValueError(f"1 to {VTX_COUNT} vertices")
        first = self._next
        self._next = (self._next + count) % VTX_COUNT
        return first

    def load_vertices(self, first, points, colors=None, uvs=None, ws=None, uvs2=None):
        """Write vertices into the FPGA's vertex buffer, at indices `first`,
        `first` + 1 and so on (after 255 comes 0). `points` are (x, y, z)
        as for triangle(); `colors`, `uvs` and `ws`, if given, have one
        entry for each: (red, green, blue), 0..255, or for all of them
        (red, green, blue, alpha), see blend(); the texture
        coordinates, (u, v) in texels; the distance from the eye. A vertex stays as it is until it is written
        again, and draw_indexed() draws triangles of them. `uvs2`, with
        `uvs`: the texture coordinates in the second texture (see texture2()),
        for a design that has two textures a pixel.

        With `ws` (perspective), u and v are within 2,048 texels of 0: they
        are not moved by whole textures here, as triangle() does it, since
        a vertex has the same texture coordinates in all its triangles."""
        self._load_vertices(first, self._vertices(list(points), colors, uvs, ws, uvs2))

    def _vertices(self, points, colors, uvs, ws, uvs2):
        """Vertices of what load_vertices() is given."""
        if any(given is not None and len(given) != len(points) for given in (colors, uvs, ws, uvs2)):
            raise ValueError("one entry for each vertex")
        if uvs is None:
            uvs2 = None
            if colors is None or not self._persp_color:
                ws = None
        if colors is not None:
            check_colours(colors)
        parts = lambda given, i, much: [round(part * much) / much for part in given[i]] if given is not None else None  # noqa: E731
        return [make_vertex((round(x * SUB), round(y * SUB), round(z)), [round(part) for part in colors[i]] if colors is not None else None,
                            parts(uvs, i, 256), ws[i] if ws is not None else None, parts(uvs2, i, 256)) for i, (x, y, z) in enumerate(points)]

    def draw_indexed(self, indices, topology="list", cull=None, color=0xFFFF):
        """Draw indexed triangles: `indices` are the indices of vertices in
        the vertex buffer, and `topology` says how they make triangles:
        "list", every three are one; "strip", each with the two before it;
        "fan", each with the first and the one before it. Returns how many.

        What is drawn goes by the attributes that the vertices were loaded
        with: colours, the texture, perspective, the second texture (if there
        is one: see texture2()), each if all of them have it, and the
        colours' alpha too. Without colours every triangle has `color`, 16 bits.

        `cull`: "cw" or "ccw", for back-face culling: triangles with that
        winding on the screen (clockwise or counter-clockwise, in the order
        of their indices) are not drawn (for a strip, the winding of its
        first triangle: every second one is turned over in a strip). For a
        closed solid whose faces are all given with the same winding, that
        is the faces on its far side."""
        indices = [index % VTX_COUNT for index in indices]
        triangles = primitives(indices, topology)
        if not triangles:
            return 0
        missing = [index for index in indices if index not in self._loaded]
        if missing:
            raise ValueError(f"vertex {missing[0]} has not been loaded")
        used = [self._loaded[index] for index in indices]
        shade = all(vert.colour is not None for vert in used)
        texture = all(vert.u is not None for vert in used)
        near = all(vert.w is not None for vert in used)
        persp_color = self._persp_color and shade and near
        persp = (texture or persp_color) and near
        two = texture and self._tex2_size is not None and all(vert.u2 is not None for vert in used)
        mip = self._mip if texture and (self._tex_levels or two and self._tex2_levels) else None
        if texture:
            self._check_clamped([(vert.u / 65536, vert.v / 65536) for vert in used])
        if two:
            self._check_clamped([(vert.u2 / 65536, vert.v2 / 65536) for vert in used], self._tex2_clamp)
        if not shade:
            self._set(RAST_COLOR, color & M16)
        self._set_mode((MODE_SHADE, MODE_TEXTURE, MODE_PERSP, MODE_MIP, MODE_TWO_TEXTURES, MODE_VERTEX_ALPHA, MODE_PERSP_COLOR),
                       (shade, texture, persp, mip is not None, two, has_alpha([vert.colour for vert in used]), persp_color))
        self._set(RAST_PRIM, PRIMS[topology] | {None: 0, "cw": PRIM_CULL, "ccw": PRIM_CULL | PRIM_CULL_CCW}[cull])
        words = [index | (INDEX_RESTART if at == 0 else 0) for at, index in enumerate(indices)]
        self._block(RAST_INDEX, words)
        self.triangles += len(triangles)
        self._drawn = self._drawn or self.morton
        if self._pause:
            self.sync()
            time.sleep(self._pause)
        return len(triangles)
