"""The workloads (sw/host/workloads.py): their meshes are what they say, and what sim/replay/capture.py keeps of a frame draws that frame."""

import struct
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "sw" / "host"), str(ROOT / "sim" / "models"), str(ROOT / "sim" / "replay")]

import capture  # noqa: E402
import raster_model  # noqa: E402
import workloads  # noqa: E402
from corridor import ModelLink  # noqa: E402
from gpu import Device  # noqa: E402

W, H = 64, 48


def volume(places, triangles):
    """What a closed mesh holds; above 0 if its triangles are counter-clockwise seen from outside."""
    a, b, c = (places[triangles[:, n]] for n in range(3))
    return (a * np.cross(b, c)).sum() / 6


def edges_meet(triangles):
    """Whether each edge is that of two triangles, once in each direction."""
    edges = np.concatenate([triangles[:, [n, (n + 1) % 3]] for n in range(3)])
    there, back = (np.unique(one, axis=0) for one in (edges, edges[:, ::-1]))
    return len(there) == len(edges) and (there == back).all()


def quiet(name):
    return workloads.WORKLOADS[name](Device(capture.Nowhere(), workloads.W, workloads.H, fmt="indexed"))


def test_grids():
    flat = workloads.grid(3, 4).reshape(-1, 3)
    assert len(flat) == 12 and len(np.unique(flat)) == 12 and flat[:2].tolist() == [[0, 4, 1], [1, 4, 5]]
    closed = workloads.grid(5, 7, closed=True).reshape(-1, 3)
    assert len(closed) == 70 and len(np.unique(closed)) == 35 and edges_meet(closed)
    assert not edges_meet(flat)


def test_meshes_are_closed_and_look_outwards():
    knot, boxes, terrain = quiet("knot"), quiet("boxes"), quiet("terrain")
    triangles = knot.indices.indices.reshape(-1, 3)
    assert edges_meet(triangles) and volume(knot.vertices.fields["position"], triangles) > 0
    # A box's corners are there three times, for its three sides.
    places = boxes.vertices.fields["position"]
    _corners, which = np.unique(places, axis=0, return_inverse=True)
    triangles = boxes.indices.indices.reshape(-1, 3)
    assert edges_meet(which.ravel()[triangles]) and volume(places, triangles) == pytest.approx(1)
    a, b, c = (terrain.vertices.fields["position"][terrain.indices.indices.reshape(-1, 3)[:, n]] for n in range(3))
    assert (np.cross(b - a, c - a)[:, 1] > 0).all()                        # upwards
    assert np.ptp(terrain.vertices.fields["uv0"], axis=0).tolist() == [32, 32]     # times 128 texels: beyond the 2,048 either way that a vertex can say


@pytest.mark.parametrize("name", workloads.WORKLOADS)
def test_every_view_shows_something(name):
    workload = quiet(name)
    for step in range(workloads.STEPS):
        stats = workload.draw(step)
        assert stats.polygons == workload.triangles and stats.triangles > 1000, step


@pytest.mark.parametrize("one, other", [("terrain", "shuffled"), ("terrain", "optimized"), ("knot", "strips")])
def test_one_mesh_given_in_two_ways_is_one_picture(one, other):
    """But for how its texture's coordinates are rounded: they are moved by whole textures, for each meshlet."""
    pictures = []
    for name in (one, other):
        link = ModelLink()
        workloads.WORKLOADS[name](Device(link, W, H, fmt="indexed")).draw(2)
        words = np.array(link.mem_read(0, W * H))
        pictures.append(np.stack([words >> 11, words >> 5 & 63, words & 31]))
    apart = np.abs(pictures[0] - pictures[1]).max(axis=0)
    assert len(np.unique(pictures[0])) > 30 and apart.max() <= 3 and (apart > 0).mean() < (0.01 if one == "knot" else 0.25)


def test_a_captured_frame_can_be_drawn_by_itself(tmp_path):
    """The second and the last frame of the knot, which has no texture, each on a model that has seen nothing before."""
    sent = capture.capture("knot", tmp_path / "knot.bin")
    data, frames = (tmp_path / "knot.bin").read_bytes(), []
    while data:
        size = 6 * struct.unpack_from("<I", data)[0]
        frames.append(np.frombuffer(data[4:4 + size], [("addr", "u1"), ("block", "u1"), ("value", "<u4")]))
        data = data[4 + size:]
    assert len(frames) == len(sent) == workloads.STEPS
    link = ModelLink()
    whole = workloads.Knot(Device(link, capture.W, capture.H, capture.PAGES, fmt="indexed"))
    for n in (1, workloads.STEPS - 1):
        memory = {}
        model = raster_model.RasterModel(memory)
        for addr, _block, value in frames[n].tolist():
            model.write(addr, value)
        whole.draw(n)                                          # (no page is ever shown, so all frames go to the first)
        assert len(memory) > 5000 and all(link.mem[at] == word for at, word in memory.items())
        triangles, vertices, batches = sent[n]
        assert 5000 < triangles and triangles / 2 < vertices < 0.75 * triangles and vertices <= 256 * batches
