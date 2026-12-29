"""The work of a pass (gpu.Pass.end): from draw calls to the words that the
FPGA draws from. What the FPGA leaves to the PC is done here (GEO-19 to GEO-21 of
docs/gpu-spec.md): putting primitives together, the vertex stage, clipping, the division by w, culling, depth
bias, choosing the filter. numpy does it for all the polygons of a pass at once, however many draw calls they are.

A polygon is some rows of an array with these columns, one row for each corner:
x y z w (in clip space), u v of texture 0, u v of texture 1, red green blue alpha."""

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


def in_view(corners, counts, number_of, planes):
    """The polygons without what is out of view, which numbers of `number_of` they have, and how many had to be cut. Most are wholly in
    view or wholly beyond one side of it, and only the others go to clip()."""
    starts = np.cumsum(counts) - counts
    outside = ((corners[:, :4] @ planes.T < 0) << np.arange(len(planes))).sum(axis=1)
    seen = np.bitwise_and.reduceat(outside, starts) == 0
    cut = seen & (np.bitwise_or.reduceat(outside, starts) != 0)
    whole = seen & ~cut
    inside, inside_counts = corners[np.repeat(whole, counts)], counts[whole]
    if not cut.any():
        return inside, inside_counts, number_of[whole], 0
    pieces, piece_counts, which = clip(corners[np.repeat(cut, counts)], counts[cut], planes)
    # Back into the order they were given in.
    number = np.concatenate([np.flatnonzero(whole), np.flatnonzero(cut)[which]])
    order = np.argsort(number, kind="stable")
    both = np.concatenate([inside_counts, piece_counts])
    begins = np.cumsum(both) - both
    counts = both[order]
    rows = np.repeat(begins[order] - (np.cumsum(counts) - counts), counts) + np.arange(int(counts.sum()))
    return np.concatenate([inside, pieces])[rows], counts, number_of[number[order]], len(which)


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
