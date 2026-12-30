"""sw/host/mesh.py: what is done to a mesh when it is loaded."""

import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "sw" / "host")]

import mesh  # noqa: E402
import workloads  # noqa: E402


def triangles(indices):
    return [tuple(row) for row in np.asarray(indices).reshape(-1, 3).tolist()]


def faces_of(indices, faces):
    """The triangles of each face."""
    rows, ends = triangles(indices), np.cumsum(faces).tolist()
    return [tuple(rows[end - n:end]) for end, n in zip(ends, faces.tolist())]


def loads(indices, size=mesh.MESHLET):
    """The vertices sent when a mesh is cut, in the order given, wherever the next triangle would bring in one too many."""
    have, sent = set(), 0
    for triangle in triangles(indices):
        if len(have | set(triangle)) > size:
            sent, have = sent + len(have), set()
        have |= set(triangle)
    return sent + len(have)


def test_polygons():
    indices, faces = mesh.polygons([3, 4, 5])
    assert triangles(indices) == [(0, 1, 2), (3, 4, 5), (3, 5, 6), (7, 8, 9), (7, 9, 10), (7, 10, 11)]
    assert faces.tolist() == [1, 2, 3] and indices.dtype == np.uint32
    indices, faces = mesh.polygons([4, 3], corners=[7, 8, 9, 2, 9, 8, 1])
    assert triangles(indices) == [(7, 8, 9), (7, 9, 2), (9, 8, 1)]
    indices, faces = mesh.polygons([])
    assert len(indices) == len(faces) == 0


@pytest.mark.parametrize("counts, corners", [([3, 2], None), ([4], [0, 1, 2]), ([3], [0, 1, 2, 3])])
def test_polygons_that_are_none(counts, corners):
    with pytest.raises(ValueError):
        mesh.polygons(counts, corners)


def test_weld():
    rnd = np.random.default_rng(1)
    few = {"position": rnd.normal(size=(20, 3)), "uv0": rnd.normal(size=(20, 2)).astype(np.float32), "color": rnd.integers(0, 255, (20, 4), dtype=np.uint8)}
    pick = np.append(np.arange(20), rnd.integers(0, 20, 100))
    many = {name: column[pick] for name, column in few.items()}
    vertices, indices = mesh.weld(many)
    assert all((vertices[name] == column).all() and vertices[name].dtype == column.dtype for name, column in few.items())      # the first of each, in their order
    assert (indices == pick).all()
    wanted = rnd.integers(0, 120, 60)
    vertices, indices = mesh.weld(many, wanted)
    assert all((vertices[name][indices] == many[name][wanted]).all() for name in many)


def test_weld_takes_every_column_to_the_last_bit():
    position = np.zeros((4, 3))
    position[1, 0] = np.nextafter(0, 1)
    position[2, 1] = -0.0                                              # equal to 0
    vertices, indices = mesh.weld({"position": position, "uv0": np.array([0, 0, 0, 1.0])})
    assert indices.tolist() == [0, 1, 0, 2] and len(vertices["uv0"]) == 3
    with pytest.raises(ValueError):
        mesh.weld({"position": position, "uv0": np.zeros(3)})


def random_mesh(seed, most=5):
    """Faces of a few vertices each, with no order or shape to them."""
    rnd = np.random.default_rng(seed)
    counts = rnd.integers(3, most + 1, 150)
    return mesh.polygons(counts, np.concatenate([rnd.choice(90, n, replace=False) for n in counts]))


@pytest.mark.parametrize("seed", range(4))
@pytest.mark.parametrize("size", [8, 40, 256])
def test_optimize_keeps_the_triangles_and_the_faces(seed, size):
    indices, faces = random_mesh(seed)
    new, new_faces = mesh.optimize(indices, faces, size)
    assert sorted(faces_of(new, new_faces)) == sorted(faces_of(indices, faces)) and new.dtype == np.uint32
    alone, none = mesh.optimize(indices, size=size)
    assert none is None and sorted(triangles(alone)) == sorted(triangles(indices))
    again, _faces = mesh.optimize(indices, faces, size)
    assert (again == new).all()


def test_optimize_of_little():
    assert len(mesh.optimize([])[0]) == 0
    assert mesh.optimize([4, 2, 9])[0].tolist() == [4, 2, 9]
    twice = [0, 1, 2, 0, 1, 2]
    assert mesh.optimize(twice)[0].tolist() == twice                   # the same triangle twice stays twice
    with pytest.raises(ValueError):
        mesh.optimize([0, 1, 2], faces=[2])


def test_optimize_shares_more():
    """A terrain as given, in random order, and one whose rows are too long for a meshlet: about 0.6 vertices a triangle, where 0.5 is the least there can be."""
    square = workloads.grid(65, 65)
    mixed = np.random.default_rng(5).permutation(square.reshape(-1, 3)).ravel()
    wide = workloads.grid(21, 301)
    for indices, before in ((square, 0.65), (mixed, 2.8), (wide, 1.0)):
        many = len(indices) // 3
        assert loads(indices) > before * many and loads(mesh.optimize(indices)[0]) < 0.62 * many
