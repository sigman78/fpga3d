"""What is done to a mesh once, when it is loaded, before it goes into gpu.py's buffers (docs/graphics-api.md).

    indices, faces = polygons([4, 4, 5])              # two quads and a pentagon, whose corners are vertices 0 to 12
    vertices, indices = weld(vertices, indices)       # equal vertices become one
    indices, faces = optimize(indices, faces)         # an order in which neighbours follow each other
    device.create_buffer(indices, faces=faces)

Indices are flat arrays of triangles, 32 bits without sign. `faces`: how many triangles in a row make each flat convex face, a fan
around its first corner; None if nothing is said about it.
"""

import numpy as np

MESHLET = 256          # vertices: what the FPGA's vertex buffer holds. The library cuts meshes to this; optimize() only has to know what to aim at


def polygons(counts, corners=None):
    """Convex polygons as triangles: `counts` corners each, one polygon after another. `corners`: the vertex of each corner; without it they are numbered from 0.
    Returns (indices, faces)."""
    counts = np.asarray(counts, int).reshape(-1)
    if len(counts) and counts.min() < 3:
        raise ValueError("a polygon has 3 corners at least")
    faces = counts - 2
    first = np.repeat(np.cumsum(counts) - counts, faces)
    within = np.arange(len(first)) - np.repeat(np.cumsum(faces) - faces, faces)
    indices = np.stack([first, first + within + 1, first + within + 2], axis=1).ravel()
    if corners is not None:
        corners = np.asarray(corners).reshape(-1)
        if len(corners) != counts.sum():
            raise ValueError("one vertex for each corner")
        indices = corners[indices]
    return indices.astype(np.uint32), faces


def weld(vertices, indices=None):
    """One vertex in the place of all that are equal in every column, to the last bit. `vertices` is a dictionary of columns, as for Device.create_buffer. The first of the equal ones
    stays, and the order does. Returns (vertices, indices); without `indices` those of all vertices in a row."""
    columns = {name: np.asarray(column) for name, column in vertices.items()}
    count = len(next(iter(columns.values())))
    if any(len(column) != count for column in columns.values()):
        raise ValueError("all columns of a vertex buffer are as long")
    # (+ 0: a zero below 0 is equal to one above.)
    rows = np.concatenate([(column.reshape(count, -1) + 0).view(np.uint8).reshape(count, -1) for column in map(np.ascontiguousarray, columns.values())], axis=1)
    _rows, first, which = np.unique(rows, axis=0, return_index=True, return_inverse=True)
    order = np.argsort(first)
    number = np.empty(len(first), np.uint32)
    number[order] = np.arange(len(first))
    new = number[which.reshape(-1)]
    return {name: column[first[order]] for name, column in columns.items()}, new if indices is None else new[np.asarray(indices).reshape(-1)]


def optimize(indices, faces=None, size=MESHLET):
    """The same triangles in another order: groups of neighbours with at most `size` vertices, each grown round from its first triangle. A mesh cut into meshlets then has fewest vertices
    on the borders between them, and those in view are few. Triangles, and faces, keep their own corners' order. Only for what may be drawn in any order: with blending the
    order shows. Returns (indices, faces). It takes some 10 to 20 ms for a thousand triangles."""
    triangles = np.asarray(indices).reshape(-1, 3)
    sizes = np.ones(len(triangles), int) if faces is None else np.asarray(faces, int)
    if sizes.sum() != len(triangles):
        raise ValueError("the faces have more or fewer triangles than there are")
    starts = np.cumsum(sizes) - sizes
    corners = [tuple(dict.fromkeys(triangles[start:start + n].ravel().tolist())) for start, n in zip(starts.tolist(), sizes.tolist())]
    faces_of = {}
    for number, those in enumerate(corners):
        for vertex in those:
            faces_of.setdefault(vertex, []).append(number)

    order, done, first = [], bytearray(len(corners)), 0
    have, near = {}, set()                                  # the group's vertices, numbered as they came; the faces that touch it
    border = []                                             # those that touched the groups before: the next one begins at one of them
    while len(order) < len(corners):
        # The next one adds the fewest vertices; of several, that whose vertices have been there longest. So the group grows evenly around its beginning.
        best, least = None, None
        for number in near:
            new = age = 0
            for vertex in corners[number]:
                if vertex in have:
                    age += have[vertex]
                else:
                    new += 1
                    age += size
            if least is None or (new, age, number) < least:
                best, least = number, (new, age, number)
        if best is None or len(have) + least[0] > size:
            border = [number for number in (*sorted(near), *border) if not done[number]]
            have, near = {}, set()
            if border:
                best = border.pop(0)
            else:
                while done[first]:
                    first += 1
                best = first
        done[best] = 1
        order.append(best)
        near.discard(best)
        for vertex in corners[best]:
            if vertex not in have:
                have[vertex] = len(have)
                near.update(number for number in faces_of[vertex] if not done[number])
    order = np.array(order, int)
    many = sizes[order]
    rows = np.repeat(starts[order] - (np.cumsum(many) - many), many) + np.arange(len(triangles))
    return triangles[rows].ravel().astype(np.uint32), None if faces is None else many
