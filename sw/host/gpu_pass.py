"""The work of a pass (gpu.Pass.end): from draw calls to the words that the
FPGA draws from. What the FPGA leaves to the PC is done here (GEO-19 to GEO-21 of
docs/gpu-spec.md): putting primitives together, the vertex stage, clipping, the division by w, culling, depth
bias, choosing the filter. numpy does it for all the polygons of a pass at once, however many draw calls they are.

A polygon is some rows of an array with these columns, one row for each corner:
x y z w (in clip space), u v of texture 0, u v of texture 1, red green blue alpha."""

import collections

import numpy as np

import raster

X, UV0, UV1, COLOR, COLUMNS = 0, 4, 6, 8, 12


# ---- matrices ----------------------------------------------------------------------
def perspective(fov_x, aspect, near):
    """A projection matrix as gluPerspective makes it (x, y and z from -w to w are in view), but from the angle across, and with
    the far plane at infinity. `aspect` is width by height."""
    f = 1 / np.tan(np.radians(fov_x) / 2)
    return np.array([[f, 0, 0, 0], [0, f * aspect, 0, 0], [0, 0, -1, -2 * near], [0, 0, -1, 0]], float)


# ---- from draw calls to polygons ---------------------------------------------------
def ranges(firsts, counts):
    """first, first + 1, ... for each pair, one after the other; and each one's place in its own run."""
    begins = np.cumsum(counts) - counts
    within = np.arange(int(counts.sum())) - np.repeat(begins, counts)
    return np.repeat(firsts, counts) + within, within


def without_restarts(indices, restart, firsts, counts):
    """Runs of an index buffer cut where the index `restart` is, which belongs to none. Returns the firsts and counts of what is left, and which run each was."""
    places, _within = ranges(firsts, counts)
    run = np.repeat(np.arange(len(firsts)), counts)
    stop = indices[places] == restart
    begins = np.append(0, np.flatnonzero(stop | (np.diff(run, append=-1) != 0)) + 1)
    sizes = np.diff(begins)
    begins = begins[:-1]
    return places[begins], sizes - stop[begins + sizes - 1], run[begins]


def assemble(topology, firsts, counts):
    """Which vertices make which primitives. `firsts` and `counts`: runs of vertices (or of places in an index buffer), a draw each.
    Returns the places, primitive after primitive; how many each primitive has; and which run it is from. The first corner of a primitive stays the
    first: flat shading takes its colour. (Every second triangle of a strip has its other two swapped, so that all turn the same way.)"""
    runs = np.arange(len(firsts))
    if topology == "convex_polygons":
        whole = counts >= 3
        return ranges(firsts[whole], counts[whole])[0], counts[whole], runs[whole]
    if topology in ("triangle_list", "quad_list", "line_list", "point_list"):
        size = {"triangle_list": 3, "quad_list": 4, "line_list": 2, "point_list": 1}[topology]
        many = counts // size
        return ranges(firsts, many * size)[0], np.full(int(many.sum()), size), np.repeat(runs, many)
    many = np.maximum(counts - (1 if topology == "line_strip" else 2), 0)
    at, within = ranges(firsts, many)
    if topology == "line_strip":
        corners = [at, at + 1]
    elif topology == "triangle_strip":
        corners = [at, at + 1 + (within & 1), at + 2 - (within & 1)]
    else:                                                                            # triangle_fan
        corners = [at - within, at + 1, at + 2]
    return np.stack(corners, axis=1).ravel(), np.full(len(at), len(corners)), np.repeat(runs, many)


def pack(at, counts, runs, most=raster.VTX_COUNT):
    """Polygons one after the other cut into batches: as many in a row as have `most` different vertices together. `at`: the vertex of each corner, `counts`: how many
    corners each polygon has, `runs`: which polygons begin something that shares no batch, and no vertex, with what is before it. Returns
    (vertices, vertex_starts, polygon_starts, numbers): the batches' vertices, in the order in which they are first used, where each batch begins in them and in
    the polygons, and for each corner the number of its vertex in its batch."""
    if not len(counts):
        nothing = np.zeros(0, int)
        return nothing, nothing, nothing, nothing
    ends = np.append(0, np.cumsum(counts))
    here = np.arange(len(at))
    place = np.empty(int(at.max()) + 1, int)                  # of a vertex: the corner that has it first
    place[at[::-1]] = here[::-1]                              # (of several values for one place the last is kept)
    first = place[at]
    new = first == here
    many = np.append(0, np.cumsum(new))                       # how many different ones there are before each corner
    begins = [runs]
    for run in np.flatnonzero(np.diff(many[ends[np.append(runs, len(counts))]]) > most).tolist():
        polygon, last = int(runs[run]), int(runs[run + 1]) if run + 1 < len(runs) else len(counts)
        while True:
            # The part looked at grows until it has too many vertices, or the run ends.
            begin, size = ends[polygon], 4 * most
            while True:
                end = min(begin + size, ends[last])
                part = at[begin:end]
                place[part[::-1]] = here[begin:end][::-1]
                first[begin:end] = place[part]
                new[begin:end] = first[begin:end] == here[begin:end]
                over = np.searchsorted(np.cumsum(new[begin:end]), most, side="right")
                if over < end - begin or end == ends[last]:
                    break
                size *= 2
            if over == end - begin:
                break
            following = int(np.searchsorted(ends, begin + over, side="right")) - 1
            if following == polygon:
                raise ValueError(f"a polygon has more than {most} vertices")
            polygon = following
            begins.append([polygon])
    polygon_starts = np.sort(np.concatenate(begins)) if len(begins) > 1 else runs
    before = np.cumsum(new) - new
    vertex_starts = before[ends[polygon_starts]]
    corners = np.diff(ends[np.append(polygon_starts, len(counts))])
    return at[new], vertex_starts, polygon_starts, before[first] - np.repeat(vertex_starts, corners)


Shape = collections.namedtuple("Shape", "vertices sheets at counts sheet_of run_of place sheet_runs")
Shape.__doc__ = """What some ranges of a mesh are made of. `vertices`: the meshlets' vertices, one meshlet after the other; `sheets`: how many each meshlet has. Of the polygons:
`at`, the row in `vertices` of each corner; `counts`; `sheet_of` and `run_of`, their meshlet and range; `place`: for a triangle of a strip a number, one more than that of the triangle before
it, and even if it is the strip's first, third ..., whose corners are in the strip's order; else -1. `sheet_runs`: each meshlet's range."""


class Meshlets:
    """A mesh's triangles, or its flat convex faces, by ranges of its indices, each cut into meshlets: runs of polygons with at most 256 different vertices. A range is cut when it is
    first asked for, and kept. `indices` is None for vertices in a row. `faces`: for each triangle of the buffer how many triangles its face has, and which of them it is; or None."""

    def __init__(self, indices, topology, restart=None, faces=None):
        self.indices, self.topology, self.restart, self.faces = indices, topology, restart, faces
        self._forget()

    def _forget(self):
        none = np.zeros(0, int)
        self.keys, self.numbers = none, none                 # of the ranges known, sorted; and each one's number
        self.range_sheets, self.sheet_vertices, self.sheet_polygons, self.polygon_corners = (none,) * 4       # how many of one each of the other has
        self.vertices, self.at, self.place = none, none, none             # `at`: within the meshlet

    def shape(self, firsts, counts):
        """The Shape of these ranges, in this order."""
        keys = firsts << 32 | counts
        known = np.searchsorted(self.keys, keys)
        if not len(self.keys) or (self.keys[np.minimum(known, len(self.keys) - 1)] != keys).any():
            if len(self.at) > 8 * max(len(self.indices) if self.indices is not None else 0, 1 << 16):
                self._forget()                               # (a program that never asks for the same range twice)
            self._cut(np.setdiff1d(keys, self.keys))
            known = np.searchsorted(self.keys, keys)
        numbers = self.numbers[known]
        sheets, sheet_runs = self._parts(self.range_sheets, numbers)
        polygons, polygon_sheets = self._parts(self.sheet_polygons, sheets)
        corners, _which = self._parts(self.polygon_corners, polygons)
        vertices, _which = self._parts(self.sheet_vertices, sheets)
        many = self.sheet_vertices[sheets]
        counts = self.polygon_corners[polygons]
        begins = np.cumsum(many) - many
        return Shape(self.vertices[vertices], many, self.at[corners] + np.repeat(begins[polygon_sheets], counts), counts, polygon_sheets, sheet_runs[polygon_sheets], self.place[polygons],
                     sheet_runs)

    @staticmethod
    def _parts(sizes, which):
        """The numbers of the parts that these have, if each has so many and they are numbered one after the other; and for each part the place in `which` of what it belongs to."""
        starts = np.cumsum(sizes) - sizes
        return ranges(starts[which], sizes[which])[0], np.repeat(np.arange(len(which)), sizes[which])

    def _cut(self, keys):
        firsts, counts = keys >> 32, keys & 0xFFFFFFFF
        at, sizes, run_of, place = self._polygons(firsts, counts)
        vertex = at if self.indices is None else self.indices[at]
        # A vertex that two ranges have counts as two.
        corner_run = np.repeat(run_of, sizes)
        _both, one, which = np.unique(corner_run << 32 | vertex, return_index=True, return_inverse=True)
        with_some = np.flatnonzero(np.diff(run_of, prepend=-1))
        rows, vertex_starts, polygon_starts, numbers = pack(which.reshape(-1), sizes, with_some)
        self.vertices = np.concatenate([self.vertices, vertex[one[rows]]])
        self.sheet_vertices = np.concatenate([self.sheet_vertices, np.diff(np.append(vertex_starts, len(rows)))])
        self.sheet_polygons = np.concatenate([self.sheet_polygons, np.diff(np.append(polygon_starts, len(sizes)))])
        self.polygon_corners = np.concatenate([self.polygon_corners, sizes])
        self.at, self.place = np.concatenate([self.at, numbers]), np.concatenate([self.place, place])
        numbers = np.concatenate([self.numbers, len(self.range_sheets) + np.arange(len(keys))])
        self.range_sheets = np.concatenate([self.range_sheets, np.bincount(run_of[polygon_starts], minlength=len(keys))])
        keys = np.concatenate([self.keys, keys])
        order = np.argsort(keys)
        self.keys, self.numbers = keys[order], numbers[order]

    def _polygons(self, firsts, counts):
        """The places in the index buffer of the polygons of these ranges, how many corners each has, its range, and its place in its strip."""
        runs = np.arange(len(firsts))
        if self.topology == "triangle_strip":
            if self.restart is not None:                     # each strip becomes a run of its own
                firsts, counts, runs = without_restarts(self.indices, self.restart, firsts, counts)
            at, sizes, which = assemble(self.topology, firsts, counts)
            return at, sizes, runs[which], at[::3] + firsts[which]           # one more from triangle to triangle, and even for a strip's first
        at, sizes, which = assemble(self.topology, firsts, counts)
        single = np.full(len(sizes), -1)
        if self.faces is None or not len(sizes):
            return at, sizes, which, single
        # A face of which the range has all triangles is one polygon: its first triangle's corners and the last one of each other. Those that a range has in part stay triangles.
        size, within = (column[at[::3] // 3] for column in self.faces)
        low, high = firsts[which], (firsts + counts // 3 * 3)[which]
        begin = at[::3] - 3 * within
        whole = (firsts[which] % 3 == 0) & (begin >= low) & (begin + 3 * size <= high)
        follows = whole & (within > 0)
        keep = np.repeat(~follows, 3)
        keep[2::3] = True
        return at[keep], np.where(whole, size + 2, 3)[~follows], which[~follows], single[~follows]


def edges(counts):
    """The rows of the edges of polygons: a pair for each, and which polygon it is of."""
    starts = np.cumsum(counts) - counts
    here = np.arange(int(counts.sum()))
    after = here + 1
    after[starts + counts - 1] = starts
    return np.stack([here, after], axis=1).ravel(), np.repeat(np.arange(len(counts)), counts)


def lines_as_polygons(ends, sizes, width):
    """Lines, a pair of rows each, as rectangles `width` pixels wide on the screen. `sizes`: the viewport's width and height for each line.
    Returns the rows of four corners each, and which lines are left: not those wholly before the near plane."""
    a, b = ends[0::2].copy(), ends[1::2].copy()
    near_a, near_b = a[:, 2] + a[:, 3], b[:, 2] + b[:, 3]
    left = np.flatnonzero((near_a > 0) | (near_b > 0))
    a, b, near_a, near_b, sizes = a[left], b[left], near_a[left], near_b[left], sizes[left]
    with np.errstate(divide="ignore", invalid="ignore"):
        cut = a + (near_a / (near_a - near_b))[:, None] * (b - a)
    a, b = np.where((near_a <= 0)[:, None], cut, a), np.where((near_b <= 0)[:, None], cut, b)
    w = np.maximum(np.stack([a[:, 3], b[:, 3]]), 1e-9)
    along = (b[:, :2] / w[1][:, None] - a[:, :2] / w[0][:, None]) * sizes / 2
    along /= np.maximum(np.hypot(along[:, 0], along[:, 1]), 1e-9)[:, None]
    aside = np.stack([-along[:, 1], along[:, 0]], axis=1) * width / sizes          # half the width, from pixels to -1 .. 1
    out = np.repeat(np.stack([a, b], axis=1), 2, axis=1)                          # a a b b
    for corner, (end, side) in enumerate(((0, -1), (0, 1), (1, 1), (1, -1))):
        out[:, corner, :2] += side * aside * w[end][:, None]
    return out.reshape(-1, COLUMNS), left


def points_as_polygons(points, sizes, width, sprites):
    """Points as squares of `width` pixels; with `sprites` texture 0 lies over each."""
    left = np.flatnonzero(points[:, 2] + points[:, 3] > 0)
    out = np.repeat(points[left][:, None], 4, axis=1)
    for corner, (x, y) in enumerate(((-1, -1), (1, -1), (1, 1), (-1, 1))):
        out[:, corner, :2] += np.array([x, y]) * width / sizes[left] * out[:, corner, 3:4]
        if sprites:
            out[:, corner, UV0:UV0 + 2] = (x + 1) / 2, (1 - y) / 2
    return out.reshape(-1, COLUMNS), left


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


def in_view(table, at, counts, planes):
    """The polygons without what is out of view. Most are wholly in view or wholly beyond one side of it, and only the others go to clip(). They get rows of their
    own, behind those there are. Returns (table, at, counts, which, cut): which polygon each was, and whether it had to be cut; and how many had to be."""
    outside = (table[:, :4] @ planes.T < 0) @ (1 << np.arange(len(planes)))
    starts, sides = np.cumsum(counts) - counts, outside[at]
    seen = np.bitwise_and.reduceat(sides, starts) == 0
    cut = seen & (np.bitwise_or.reduceat(sides, starts) != 0)
    whole = seen & ~cut
    here = at[np.repeat(whole, counts)]
    if not cut.any():
        which = np.flatnonzero(whole)
        return table, here, counts[whole], which, np.zeros(len(which), bool), 0
    pieces, piece_counts, which = clip(table[at[np.repeat(cut, counts)]], counts[cut], planes)
    # Back into the order they were given in.
    number = np.concatenate([np.flatnonzero(whole), np.flatnonzero(cut)[which]])
    order = np.argsort(number, kind="stable")
    at, both = np.concatenate([here, len(table) + np.arange(len(pieces))]), np.concatenate([counts[whole], piece_counts])
    return np.concatenate([table, pieces]), *reordered(at, both, order), number[order], order >= len(number) - len(which), len(which)


def reordered(at, counts, order):
    """The corners of polygons, and how many each has, with the polygons in another order."""
    starts, counts = (np.cumsum(counts) - counts)[order], counts[order]
    return at[ranges(starts, counts)[0]], counts


# ---- indices -----------------------------------------------------------------------
def index_words(numbers, counts, batch_of, strips, sheet_of, place):
    """The words for the FPGA's index register, from the `numbers` of the polygons' corners in their batches, and how many each batch has. A polygon is a fan that begins with a restart. In a batch of
    `strips` it is a strip, that goes to and fro between its two sides; and a strip's triangle that follows the one before it, in one meshlet and one batch, is one index more."""
    words = numbers.copy()
    starts = np.cumsum(counts) - counts
    gives = counts
    if strips.any():
        in_strip = strips[batch_of]
        size, within = np.repeat(counts, counts), np.arange(len(numbers)) - np.repeat(starts, counts)
        turned = np.repeat(place & 1 == 1, counts) & np.repeat(place >= 0, counts)             # (a triangle to and fro is 0 1 2)
        to = np.where(turned, -within % 3, np.where(within & 1, (within + 1) // 2, (size - within // 2) % size))
        words = np.where(np.repeat(in_strip, counts), numbers[np.repeat(starts, counts) + to], numbers)
        goes_on = np.zeros(len(counts), bool)
        goes_on[1:] = in_strip[1:] & (place[1:] > 0) & (place[1:] == place[:-1] + 1) & (sheet_of[1:] == sheet_of[:-1]) & (batch_of[1:] == batch_of[:-1])
        words[starts[~goes_on]] |= raster.INDEX_RESTART
        words = words[~np.repeat(goes_on, counts) | (within == size - 1)]
        gives = np.where(goes_on, 1, counts)
    else:
        words[starts] |= raster.INDEX_RESTART
    return words, np.bincount(batch_of, gives, len(strips)).astype(int)


# ---- how things change across the screen --------------------------------------------
def nexts(counts):
    """For each corner the row of the next one of its polygon; and where each polygon starts."""
    starts = np.cumsum(counts) - counts
    after = np.arange(1, int(counts.sum()) + 1)
    after[starts + counts - 1] = starts
    return after, starts


def areas(points, after, starts):
    """Each polygon's area, below 0 if it turns counter-clockwise as seen on the screen (where y goes down)."""
    x, y = points[:, 0], points[:, 1]
    return np.add.reduceat(x * y[after] - x[after] * y, starts) / 2


def gradients(points, values, counts):
    """How each of the values, a row for each corner, changes for a step of a pixel to the right, and down. They change evenly over the
    screen, so a sum around a polygon's edges gives it."""
    after, starts = nexts(counts)
    area = areas(points, after, starts)
    area = np.where(np.abs(area) < 1e-6, np.inf, area)[:, None]      # (nothing to see: no change)
    x, y = points[:, 0], points[:, 1]
    middles = (values + values[after]) / 2
    return [np.add.reduceat(middles * step[:, None], starts) / area for step in (y[after] - y, x - x[after])]


def depth_slopes(points, counts):
    """The larger of a polygon's two changes of depth a pixel, without its sign (glPolygonOffset's m)."""
    right, down = gradients(points, points[:, 2:3], counts)
    return np.maximum(np.abs(right), np.abs(down))[:, 0]


# ---- which filter ------------------------------------------------------------------
def lod_range(points, w, texels, counts):
    """The lowest and the highest LOD on each polygon: log2 of how many texels a step of one pixel crosses, at its corners, where the
    extremes are nearly. `points` are the corners on the screen, `texels` their texture coordinates."""
    most = np.zeros(len(w))
    for gradient in gradients(points, np.stack([texels[:, 0] / w, texels[:, 1] / w, 1 / w], axis=1), counts):
        gradient = np.repeat(gradient, counts, axis=0)
        most = np.maximum(most, np.hypot(gradient[:, 0] - texels[:, 0] * gradient[:, 2], gradient[:, 1] - texels[:, 1] * gradient[:, 2]) * w)
    starts = np.cumsum(counts) - counts
    lod = np.log2(np.maximum(most, 1e-9))
    return np.minimum.reduceat(lod, starts), np.maximum.reduceat(lod, starts)


def squeezes(points, w, texels, counts):
    """How obliquely each polygon is seen, in mip levels: log2 of how many texels the FPGA's level is chosen for, over how many a pixel covers the other way,
    where it covers fewest; the mean over its corners. 0: as many both ways."""
    changes = []
    for gradient in gradients(points, np.stack([texels[:, 0] / w, texels[:, 1] / w, 1 / w], axis=1), counts):
        gradient = np.repeat(gradient, counts, axis=0)
        changes.append((gradient[:, :2] - texels * gradient[:, 2:3]) * w[:, None])
    right, down = changes
    longer = np.maximum((right ** 2).sum(axis=1), (down ** 2).sum(axis=1))
    # The pixel's shape on the texture is an ellipse: its longer and shorter half squared are the two values of a 2 x 2 matrix.
    total = (right ** 2).sum(axis=1) + (down ** 2).sum(axis=1)
    area = (right[:, 0] * down[:, 1] - right[:, 1] * down[:, 0]) ** 2
    long = (total + np.sqrt(np.maximum(total ** 2 - 4 * area, 0))) / 2
    short = area / np.maximum(long, 1e-30)
    squeeze = np.log2(np.maximum(longer, 1e-12) / np.maximum(short, 1e-12)) / 2
    return np.add.reduceat(np.clip(squeeze, 0, 8), np.cumsum(counts) - counts) / counts


SHARPER = 0.6          # of a surface's squeeze: how many levels sharper it is drawn. Compared with 36 samples a pixel in four views (docs/hist/2026-12-29-oblique-walls.md)
BIAS_STEPS = 2         # to a level. Surfaces with the same bias are drawn in one go; each change between them costs the PC 0.03 ms


LOD_MARGIN = 0.15      # the FPGA works the LOD out at a triangle's middle, and with a few bits


def level_changes(low, high):
    """Whether a surface with these LODs is drawn from more than one mip level when each pixel takes the
    nearest: where one gives way to the next there is a line to be seen, and trilinear filtering is there to hide that."""
    return np.floor(np.maximum(low - LOD_MARGIN, 0) + 0.5) != np.floor(np.maximum(high + LOD_MARGIN, 0) + 0.5)
