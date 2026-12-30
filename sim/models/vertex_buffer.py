"""The FPGA's vertex buffer, by hand: for tests of the hardware. The library (sw/host/raster.py) loads whole batches and draws them, Raster.send_batch and
Raster.draw_batch. A test wants more: vertices that stay from one draw to the next, at the indices it says, some of them written again, and indices that go on at 0 after 255."""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "sw" / "host"))

from raster import (INDEX_RESTART, M16, MODE_MIP, MODE_PERSP, MODE_PERSP_COLOR, MODE_SHADE, MODE_TEXTURE, MODE_TWO_TEXTURES,  # noqa: E402
                    MODE_VERTEX_ALPHA, PRIM_CULL, PRIM_CULL_CCW, PRIMS, Q_NEAR, RAST_COLOR, RAST_INDEX, RAST_PRIM, SUB, VTX_COUNT, Raster, check_colours,
                    has_alpha, make_vertex)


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
        self._near_plane = 1.0
        super().__init__(*args, **more)

    def _load_vertices(self, first, verts):
        super()._load_vertices(first, verts)
        self._loaded.update(((first + i) % VTX_COUNT, vert) for i, vert in enumerate(verts))

    def alloc_vertices(self, count):
        """The first of `count` indices in a row that triangle() will not
        take for its own vertices (it takes three for each triangle, round
        and round all 256), for load_vertices()."""
        if not 0 < count <= VTX_COUNT:
            raise ValueError(f"1 to {VTX_COUNT} vertices")
        first = self._next
        self._next = (self._next + count) % VTX_COUNT
        return first

    def near_plane(self, distance):
        """The distance from the eye that no vertex given to load_vertices()
        is nearer than (1 at first): a vertex there is stored with
        1/w = 2**31, one twice as far with half that. Vertices up to some
        thousand times as far keep enough of 1/w (4,096 times: 19 bits).
        Vertices loaded before are not changed: set it before the first."""
        if distance <= 0:
            raise ValueError("the near plane's distance is above 0")
        self._near_plane = float(distance)

    def load_vertices(self, first, points, colors=None, uvs=None, ws=None, uvs2=None):
        """Write vertices into the FPGA's vertex buffer, at indices `first`,
        `first` + 1 and so on (after 255 comes 0). `points` are (x, y, z)
        as for triangle(); `colors`, `uvs` and `ws`, if given, have one
        entry for each: (red, green, blue), 0..255, or for all of them
        (red, green, blue, alpha), see blend(); the texture
        coordinates, (u, v) in texels; the distance from the eye, not nearer
        than near_plane() says. A vertex stays as it is until it is written
        again, and draw_indexed() draws triangles of them. `uvs2`, with
        `uvs`: the texture coordinates in the second texture (see texture2()),
        for a design that has two textures a pixel.

        With `ws` (perspective), u and v are within 2,048 texels of 0: they
        are not moved by whole textures here, as triangle() does it, since
        a vertex has the same texture coordinates in all its triangles."""
        points = list(points)
        if any(given is not None and len(given) != len(points) for given in (colors, uvs, ws, uvs2)):
            raise ValueError("one entry for each vertex")
        if uvs is None:
            uvs2 = None
            if colors is None or not self._persp_color:
                ws = None
        if colors is not None:
            check_colours(colors)
        verts = []
        for i, (x, y, z) in enumerate(points):
            near = None
            if ws is not None:
                if ws[i] < self._near_plane:
                    raise ValueError(f"a vertex at distance {ws[i]} is nearer than the near plane, {self._near_plane}")
                near = round(Q_NEAR * self._near_plane / ws[i])
            verts.append(make_vertex((round(x * SUB), round(y * SUB), round(z)),
                                       [round(part) for part in colors[i]] if colors is not None else None,
                                       [round(part * 256) / 256 for part in uvs[i]] if uvs is not None else None, near,
                                       [round(part * 256) / 256 for part in uvs2[i]] if uvs2 is not None else None))
        self._load_vertices(first, verts)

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
