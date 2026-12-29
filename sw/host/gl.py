"""A small part of OpenGL 1.1 on the FPGA's rasteriser: what a game of the
late nineties draws its levels with.

    gl = GL(link, page)
    wall = gl.tex_image_2d(picture)                     # an array of height x width x 3
    gl.load_matrix("projection", perspective(90, 4 / 3, 4))
    gl.load_matrix("modelview", view)
    gl.clear()
    gl.bind_texture(0, wall)
    gl.multi_draw_arrays(counts, vertices, tex_coords)  # convex polygons
    gl.flush()

The names and what they mean are OpenGL's, so that a program written for it can
be put on top later; they are written as Python names are. What a game does
with it and this has not raises Missing: that is how to find out what is.

What the FPGA leaves to the PC is done here (GEO-19 to GEO-21 of docs/gpu-spec.md): the
transform, clipping to the view, the division by w, and moving texture
coordinates near 0. numpy does it for all the polygons of a frame at once, however many
textures they have: a draw call only notes what is to be drawn and
in which state, and flush() works it all out and sends it. Until then the
arrays given must stay as they are.

Differences from OpenGL:
  - Only convex polygons, as arrays (glMultiDrawArrays with GL_POLYGON).
  - A texture unit is named by its number, and a texture by what tex_image_2d returned.
  - Textures of other sizes than the FPGA has (powers of two up to 256) are
    resized. Coordinates go from 0 to 1, so the program does not notice.
"""

import collections
import time

import numpy as np

import raster
from gfx import Gfx, rgb


class Missing(NotImplementedError):
    """Something of OpenGL that this, or the FPGA, does not have."""


# glBlendFunc's (source, destination) and the FPGA's blend mode for it.
BLEND_FUNCS = {("src_alpha", "one_minus_src_alpha"): "over", ("src_alpha", "one"): "add",
               ("zero", "src_color"): "multiply", ("dst_color", "zero"): "multiply",
               ("one", "one_minus_src_alpha"): "premultiplied"}

# The state that a draw call is made in. (Not the matrices: those are kept beside it.)
State = collections.namedtuple("State", "texture0 texture1 combine blend blend_mode depth_test depth_mask depth_func color")

TextureImage = collections.namedtuple("TextureImage", "texture trilinear clamp")
TextureImage.__doc__ = "What tex_image_2d returns: the raster.Texture, and its glTexParameter values."

FILTERS = ("auto", "trilinear", "bilinear")

Stats = collections.namedtuple("Stats", "calls polygons drawn clipped triangles vertices words prepare send")
Stats.__doc__ = """What a flush() did. `calls` and `polygons`: given to it.
`drawn`: the polygons of them that were in view, and `clipped`: those of the drawn that
reached beyond it. `triangles` and `vertices`: sent. `words`: 16-bit words of
vertices and indices sent. `prepare` and `send`: seconds."""


# ---- matrices ----------------------------------------------------------------------
def perspective(fov_x, aspect, near):
    """A projection matrix as gluPerspective makes it, but from the angle across, and with
    the far plane at infinity. `aspect` is width by height."""
    f = 1 / np.tan(np.radians(fov_x) / 2)
    return np.array([[f, 0, 0, 0], [0, f * aspect, 0, 0], [0, 0, -1, -2 * near], [0, 0, -1, 0]], float)


# ---- textures ----------------------------------------------------------------------
_orders = {}


def _order(width, height):
    """For each place in the memory, which texel of the picture (counted row
    after row) is there: raster.place_in, for all of them at once."""
    if (width, height) not in _orders:
        v, u = np.mgrid[:height, :width]
        turns = min(width, height).bit_length() - 1
        low = (1 << turns) - 1
        place = ((u | v) >> turns) << (2 * turns)
        for bit in range(turns):
            place |= ((u & low) >> bit & 1) << (2 * bit) | ((v & low) >> bit & 1) << (2 * bit + 1)
        order = np.empty(width * height, int)
        order[place.ravel()] = np.arange(width * height)
        _orders[width, height] = order
    return _orders[width, height]


def pack565(picture):
    """An array of colours, 0 to 1 in its last dimension, as RGB565 words."""
    r, g, b = (np.rint(picture[..., part] * most).astype(np.int64) for part, most in ((0, 31), (1, 63), (2, 31)))
    return r << 11 | g << 5 | b


def image_words(picture, levels=True):
    """What raster.texture_words does, for an array of height x width x 3 with
    colours from 0 to 1: a few hundred times as fast. The mip levels are worked out
    from the picture's own colours, before they are cut to 16 bits."""
    out = []
    while True:
        height, width = picture.shape[:2]
        out.append(pack565(picture).ravel()[_order(width, height)])
        if not levels or (width, height) == (1, 1):
            return np.concatenate(out)
        if height > 1:
            picture = (picture[::2] + picture[1::2]) / 2
        if width > 1:
            picture = (picture[:, ::2] + picture[:, 1::2]) / 2


def size_for(side):
    """The power of two that a texture of `side` texels is resized to: the
    nearest one by ratio, 256 at most."""
    return min(256, 1 << max(0, round(float(np.log2(side)))))


# ---- clipping ----------------------------------------------------------------------
def clip(corners, counts, planes):
    """Convex polygons without what is beyond any of the planes. `corners`
    has a row for each corner, one polygon after another, the first four of
    its columns the place (x, y, z, w), and `counts` says how many each polygon has. A plane is
    four numbers: inside is where their products with x, y, z, w add up to 0 or
    more. Returns the same two for what is left, and which polygon each was.

    Each plane is done for all polygons at once: a corner stays if it is
    inside, and behind it comes a new one if the next one is on the other side."""
    which = np.arange(len(counts))
    for plane in planes:
        if not len(counts):
            break
        starts = np.cumsum(counts) - counts
        inside = corners[:, :4] @ plane
        keep = inside >= 0
        if keep.all():
            continue
        after = np.arange(1, len(corners) + 1)
        after[starts + counts - 1] = starts                       # the one after a polygon's last is its first
        cut = keep != keep[after]
        # The new corner is always worked out from the inside one to the outside one,
        # so that two polygons with a common edge get the same.
        here = np.flatnonzero(cut)
        there = after[here]
        a, b = np.where(keep[here], here, there), np.where(keep[here], there, here)
        t = (inside[a] / (inside[a] - inside[b]))[:, None]
        new = corners[a] + t * (corners[b] - corners[a])
        gives = keep.astype(int) + cut
        at = np.cumsum(gives) - gives                             # where what each corner gives begins
        out = np.empty((int(gives.sum()), corners.shape[1]))
        out[at[keep]] = corners[keep]
        out[at[here] + keep[here]] = new
        counts = np.add.reduceat(gives, starts)
        left = counts >= 3
        if not left.all():
            out = out[np.repeat(left, counts)]
            counts, which = counts[left], which[left]
        corners = out
    return corners, counts, which


# ---- which filter ------------------------------------------------------------------
def lod_range(points, w, texels, counts):
    """The lowest and the highest LOD on each polygon: log2 of how many texels a step of one pixel crosses, at its corners, where the
    extremes are nearly. `points` are the corners on the screen, `texels` their texture coordinates.

    u/w, v/w and 1/w change evenly over the screen, so each polygon has one gradient of them; a sum around its edges gives it."""
    starts = np.cumsum(counts) - counts
    after = np.arange(1, len(w) + 1)
    after[starts + counts - 1] = starts
    x, y = points[:, 0], points[:, 1]
    area = np.add.reduceat(x * y[after] - x[after] * y, starts) / 2
    area = np.where(np.abs(area) < 1e-6, np.inf, area)[:, None]      # (nothing to see: any LOD will do)
    values = np.stack([texels[:, 0] / w, texels[:, 1] / w, 1 / w], axis=1)
    middles = (values + values[after]) / 2
    most = np.zeros(len(w))
    for step in (y[after] - y, x - x[after]):                        # to the right; down
        gradient = np.repeat(np.add.reduceat(middles * step[:, None], starts) / area, counts, axis=0)
        most = np.maximum(most, np.hypot(gradient[:, 0] - texels[:, 0] * gradient[:, 2], gradient[:, 1] - texels[:, 1] * gradient[:, 2]) * w)
    lod = np.log2(np.maximum(most, 1e-9))
    return np.minimum.reduceat(lod, starts), np.maximum.reduceat(lod, starts)


LOD_MARGIN = 0.15      # the FPGA works the LOD out at a triangle's middle, and with a few bits


def level_changes(low, high):
    """Whether a surface with these LODs is drawn from more than one mip level when each pixel takes the
    nearest: where one gives way to the next there is a line to be seen, and trilinear filtering is there to hide that."""
    return np.floor(np.maximum(low - LOD_MARGIN, 0) + 0.5) != np.floor(np.maximum(high + LOD_MARGIN, 0) + 0.5)


# ---- the context -------------------------------------------------------------------
class GL:
    def __init__(self, link, base=0, width=320, height=240, textures=None, fmt=None):
        """Draws into the surface at memory word address `base`; its textures go to the
        memory from `textures` on (without it: behind two surfaces).

        `filter`, one of FILTERS, may be changed at any time: what a texture with mip levels is drawn with. "trilinear" is what the
        texture asked for; "auto" is that only where it shows (level_changes): a pixel without it takes a clock less."""
        self.filter = "trilinear"
        self.link, self.width, self.height = link, width, height
        self.gfx = Gfx(link, base, width, height)
        self.raster = raster.Raster(link, base, width, height, fmt)
        self.textures = raster.Textures(self.raster, 2 * width * height if textures is None else textures)
        self.matrices = {"projection": np.eye(4), "modelview": np.eye(4)}
        self.state = State(None, None, "modulate", False, "over", False, True, "less", (1.0, 1.0, 1.0, 1.0))
        self.calls = []
        self.raster.filter(True)
        self.raster.dither(True)
        self.raster.perspective_color(True)
        # A little more than the view, so that what is cut off ends outside the picture.
        across, up = 1 + 8 / width, 1 + 8 / height
        self.planes = np.array([[0, 0, 1, 1], [1, 0, 0, across], [-1, 0, 0, across], [0, 1, 0, up], [0, -1, 0, up], [0, 0, -1, 1]], float)

    # -- state
    def _set(self, **what):
        self.state = self.state._replace(**what)

    def enable(self, what, on=True):
        """glEnable: "blend" or "depth_test". Texturing is on while a texture is bound."""
        if what not in ("blend", "depth_test"):
            raise Missing(f"enable({what!r})")
        self._set(**{what: bool(on)})

    def disable(self, what):
        self.enable(what, False)

    def blend_func(self, source, destination):
        if (source, destination) not in BLEND_FUNCS:
            raise Missing(f"blend_func({source!r}, {destination!r}): BLD-11 of docs/gpu-spec.md")
        self._set(blend_mode=BLEND_FUNCS[source, destination])

    def depth_func(self, func):
        self._set(depth_func=func)

    def depth_mask(self, on):
        self._set(depth_mask=bool(on))

    def color(self, red, green, blue, alpha=1.0):
        """The colour, 0 to 1, of what is drawn without an array of colours."""
        self._set(color=(red, green, blue, alpha))

    def bind_texture(self, unit, image):
        """glActiveTexture and glBindTexture: the TextureImage for unit 0 or
        1; None: that unit is off."""
        self._set(**{f"texture{unit}": image})

    def tex_env(self, combine):
        """How unit 1's texture is put on unit 0's: "modulate", or
        "modulate2x" (GL_COMBINE with an RGB scale of 2), or another of raster.TEXTURE_COMBINES."""
        if combine not in raster.TEXTURE_COMBINES:
            raise Missing(f"tex_env({combine!r})")
        self._set(combine=combine)

    def load_matrix(self, which, matrix):
        self.matrices = {**self.matrices, which: np.array(matrix, float)}

    # -- textures
    def tex_image_2d(self, picture, mipmap=True, clamp=False, second=False):
        """A texture from an array of height x width x 3: bytes, or
        fractions from 0 to 1. `mipmap`: with mip levels, and trilinear filtering
        (GL_LINEAR_MIPMAP_LINEAR; but see `filter`). `second`: it is for unit 1."""
        picture = np.asarray(picture)
        picture = picture / 255.0 if picture.dtype == np.uint8 else picture.astype(float)
        if picture.ndim != 3 or picture.shape[2] != 3:
            raise Missing("a texture with alpha: the library has it (raster.Textures.add), this has not yet")
        height, width = picture.shape[:2]
        size = size_for(width), size_for(height)
        if size != (width, height):
            from PIL import Image
            image = Image.fromarray(np.rint(picture * 255).astype(np.uint8)).resize(size, Image.LANCZOS)
            picture = np.asarray(image) / 255.0
        texture = self.textures.room(size, mipmap, second=second)
        self.link.mem_write(texture.base, image_words(picture, mipmap).tolist())
        self.raster.textures_changed()
        return TextureImage(texture, mipmap, clamp)

    # -- drawing
    def clear(self, color=(0.0, 0.0, 0.0), depth=True):
        """glClear, at once: before the frame's first draw call. None for the colour: only the depth."""
        if self.calls:
            raise Missing("clear() between draw calls: flush() first")
        if color is not None:
            self.gfx.clear(rgb(*(round(255 * part) for part in color)))
        if depth:
            self.raster.clear_depth()

    def draw_buffer(self, base):
        """glDrawBuffer: draw into the surface at this address from now on."""
        if self.calls:
            raise Missing("draw_buffer() between draw calls: flush() first")
        self.gfx.target(base)
        self.raster.target(base)

    def multi_draw_arrays(self, counts, vertices, tex_coords0=None, tex_coords1=None, colors=None, surfaces=None):
        """Convex polygons: `counts` says how many corners each has, and the
        other arrays have a row for each corner: (x, y, z), (s, t) in unit 0 and in unit 1, and
        (red, green, blue, alpha) from 0 to 1.

        `surfaces`, which OpenGL does not have: a number for each polygon, the same for those that are parts of one flat surface with one texture. They
        then get the same filter ("auto"), so that no seam shows between them. Without it every polygon is a surface."""
        if len(counts):
            self.calls.append((self.state, self.matrices, counts, vertices, tex_coords0, tex_coords1, colors, surfaces))

    def flush(self):
        """Work out and send everything drawn since the last time. Returns the Stats."""
        calls, self.calls = self.calls, []
        started = time.perf_counter()
        if not calls:
            return Stats(0, 0, 0, 0, 0, 0, 0, 0.0, 0.0)
        rows = [len(call[3]) for call in calls]
        counts = np.concatenate([call[2] for call in calls]).astype(int)
        call_of = np.repeat(np.arange(len(calls)), [len(call[2]) for call in calls])     # each polygon's draw call

        # A row for each corner: x y z w, s t of both units, red green blue alpha.
        corners = np.zeros((sum(rows), 12))
        self._transform(calls, rows, corners)
        at = 0
        for (state, _matrices, _counts, _vertices, first, second, colors, _surfaces), n in zip(calls, rows):
            if first is not None:
                corners[at:at + n, 4:6] = first
            if second is not None:
                corners[at:at + n, 6:8] = second
            if colors is not None:
                corners[at:at + n, 8:12] = colors
            at += n

        # Numbers for the surfaces: those of the calls' own, and new ones for the others.
        surface_of, fresh = [], -1
        for call in calls:
            n = len(call[2])
            surface_of.append(np.arange(fresh, fresh - n, -1) if call[7] is None else np.asarray(call[7]))
            fresh -= n
        corners, counts, given, clipped = self._in_view(corners, counts, np.arange(len(counts)))
        call_of, surface_of = call_of[given], np.concatenate(surface_of)[given]
        polygons = sum(len(call[2]) for call in calls)
        if not len(counts):
            return Stats(len(calls), polygons, 0, 0, 0, 0, 0, time.perf_counter() - started, 0.0)
        starts = np.cumsum(counts) - counts
        w = corners[:, 3]
        points = np.stack([(corners[:, 0] / w + 1) * self.width / 2, (1 - corners[:, 1] / w) * self.height / 2,
                           np.clip((corners[:, 2] / w + 1) / 2, 0, 1) * 65535], axis=1)
        sizes = np.array([[side for image in (state.texture0, state.texture1)
                           for side in (raster.sides(image.texture.size) if image else (1, 1))] for state, *_ in calls], float)
        clamps = np.array([[clamped for image in (state.texture0, state.texture1)
                            for clamped in ((image.clamp,) * 2 if image else (True,) * 2)] for state, *_ in calls])
        texels = corners[:, 4:8] * np.repeat(sizes[call_of], counts, axis=0)
        # Coordinates of a repeating texture moved by whole textures, so that the polygon's middle is near 0.
        middle = (np.minimum.reduceat(texels, starts) + np.maximum.reduceat(texels, starts)) / 2
        shift = np.where(clamps[call_of], 0, sizes[call_of] * np.floor(middle / sizes[call_of] + 0.5))
        texels -= np.repeat(shift, counts, axis=0)
        table = raster.vertex_table(points, w, texels[:, :2], texels[:, 2:], corners[:, 8:12] * 255, starts)
        smooth = self._smooth(calls, call_of, surface_of, points, w, texels[:, :2], counts)
        # Within a call, those with trilinear filtering last: the filter is changed once. Only where the order does not matter.
        free = np.array([s.depth_test and s.depth_mask and s.depth_func == "less" and not s.blend for s, *_ in calls])
        key = 2 * call_of + (smooth & free[call_of])
        if (np.diff(key) < 0).any():
            order = np.argsort(key, kind="stable")
            moved = np.cumsum(counts[order]) - counts[order]
            table = table[np.repeat(starts[order] - moved, counts[order]) + np.arange(len(table))]
            counts, call_of, smooth, starts = counts[order], call_of[order], smooth[order], moved
        prepared = time.perf_counter()

        triangles = words = 0
        changes = np.flatnonzero((np.diff(call_of) != 0) | (np.diff(smooth) != 0)) + 1
        for first, last in zip([0, *changes.tolist()], [*changes.tolist(), len(counts)]):
            state, *_, colors, _surfaces = calls[call_of[first]]
            begin, end = int(starts[first]), int(starts[last - 1] + counts[last - 1])
            self._apply(state, bool(smooth[first]))
            two = state.texture0 is not None and state.texture1 is not None
            triangles += self.raster.draw_polygons(
                table[begin:end], counts[first:last], colors is not None, state.texture0 is not None, two, colors is not None,
                rgb(*(round(255 * part) for part in state.color[:3])))
            words += (end - begin) * (1 + 3 + 2 * (colors is not None) + 6 * (state.texture0 is not None) + 4 * two)
        return Stats(len(calls), polygons, len(counts), clipped, triangles, len(corners), words,
                     prepared - started, time.perf_counter() - prepared)

    def _smooth(self, calls, call_of, surface_of, points, w, texels, counts):
        """For each polygon, whether it is drawn with trilinear filtering."""
        mipped = np.array([call[0].texture0 is not None and call[0].texture0.trilinear for call in calls])[call_of]
        if self.filter != "auto":
            return mipped & (self.filter == "trilinear")
        low, high = lod_range(points, w, texels, counts)
        _numbers, which = np.unique(surface_of, return_inverse=True)
        lowest, highest = np.full(which.max() + 1, np.inf), np.full(which.max() + 1, -np.inf)
        np.minimum.at(lowest, which, low)
        np.maximum.at(highest, which, high)
        return mipped & level_changes(lowest, highest)[which]

    def _transform(self, calls, rows, corners):
        """The places in clip space, into `corners`: once for each run of calls with the same matrices."""
        first = at = 0
        while first < len(calls):
            last = first + 1
            while last < len(calls) and calls[last][1] is calls[first][1]:
                last += 1
            n = sum(rows[first:last])
            matrix = calls[first][1]["projection"] @ calls[first][1]["modelview"]
            places = np.concatenate([call[3] for call in calls[first:last]])
            corners[at:at + n, :4] = places @ matrix[:, :3].T + matrix[:, 3]
            first, at = last, at + n

    def _in_view(self, corners, counts, number_of):
        """The polygons without what is out of view, which numbers of `number_of` they have, and how many had to be cut. Most are wholly in
        view or wholly beyond one side of it, and only the others go to clip()."""
        starts = np.cumsum(counts) - counts
        outside = ((corners[:, :4] @ self.planes.T < 0) << np.arange(len(self.planes))).sum(axis=1)
        seen = np.bitwise_and.reduceat(outside, starts) == 0
        cut = seen & (np.bitwise_or.reduceat(outside, starts) != 0)
        whole = seen & ~cut
        inside, inside_counts = corners[np.repeat(whole, counts)], counts[whole]
        if not cut.any():
            return inside, inside_counts, number_of[whole], 0
        pieces, piece_counts, which = clip(corners[np.repeat(cut, counts)], counts[cut], self.planes)
        # Back into the order they were given in.
        number = np.concatenate([np.flatnonzero(whole), np.flatnonzero(cut)[which]])
        order = np.argsort(number, kind="stable")
        both = np.concatenate([inside_counts, piece_counts])
        begins = np.cumsum(both) - both
        counts = both[order]
        rows = np.repeat(begins[order] - (np.cumsum(counts) - counts), counts) + np.arange(int(counts.sum()))
        return np.concatenate([inside, pieces])[rows], counts, number_of[number[order]], len(which)

    def _apply(self, state, smooth):
        """The FPGA's registers as a draw call wants them. (The library sends only what changes.)"""
        r = self.raster
        if state.texture0 is not None:
            r.texture(state.texture0.texture, clamp=state.texture0.clamp)
            r.trilinear(smooth)
            if state.texture1 is not None:
                r.texture2(state.texture1.texture, combine=state.combine, clamp=state.texture1.clamp, trilinear=state.texture1.trilinear)
        r.depth(state.depth_test, state.depth_mask and state.depth_test, state.depth_func)
        r.blend(state.blend, alpha=round(255 * state.color[3]), mode=state.blend_mode)
