"""From triangles to batches: Raster.send_batch and the words of a vertex (sw/host/raster.py), on the reference model."""

import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "sw" / "host"), str(ROOT / "sim" / "models")]

import raster  # noqa: E402
import raster_model  # noqa: E402
from corridor import ModelLink  # noqa: E402

W, H = 64, 48


def new_raster():
    link = ModelLink()
    r = raster.Raster(link, 0, W, H, "indexed")
    r.depth(False)
    textures = raster.Textures(r, W * H)
    rnd = np.random.default_rng(9)
    r.texture(textures.add(rnd.integers(0, 65536, (16, 16)).tolist()))
    r.texture2(textures.add(rnd.integers(0, 65536, (8, 8)).tolist()))
    return link, r


def picture(link):
    return np.array(link.mem_read(0, W * H))


def corners(count, seed=1, ws=None):
    """What vertex_table takes, but for the starts."""
    rnd = np.random.default_rng(seed)
    return [rnd.uniform((-5, -5, 0), (W + 5, H + 5, 65535), (count, 3)), rnd.uniform(4, 900, count) if ws is None else ws(rnd, count),
            rnd.uniform(-200, 200, (count, 2)), rnd.uniform(-90, 90, (count, 2)), rnd.uniform(0, 255, (count, 4))]


# ---- 1/w ---------------------------------------------------------------------------------
def test_one_over_w_is_that_of_the_vertex():
    """To 20 bits, whatever is in the batch beside it; and the largest is as large as it can be without being beyond what the FPGA moves."""
    rnd = np.random.default_rng(1)
    ws = np.append(2.0 ** rnd.uniform(-3, 7, 3000), [1, 0.5, 2, 1 + 2 ** -22, 1 - 2 ** -22])
    words = raster.one_over_w(ws, np.array([0]))
    assert 1 << 30 <= words.max() < 1 << 31
    scale = words * ws
    assert scale.max() / scale.min() - 1 < 1.01 * 2 ** -19
    assert all(word % (1 << max(int(word).bit_length() - raster.W_BITS, 0)) == 0 for word in words.tolist())
    for batch in np.array_split(rnd.permutation(len(ws)), 300):
        ratio = raster.one_over_w(ws[batch], np.array([0])) / words[batch]
        assert (ratio == ratio[0]).all() and np.log2(ratio[0]) % 1 == 0
    starts = np.array([0, 10, 11, 700])
    assert (raster.one_over_w(ws, starts) == np.concatenate([raster.one_over_w(part, np.array([0])) for part in np.split(ws, starts[1:])])).all()


def test_the_fpgas_q_does_not_depend_on_the_batch():
    """Primitive assembly moves the three as far as they go: the same Q comes out beside a vertex up to 1,000 times nearer, and one farther away."""
    rnd = np.random.default_rng(2)
    for _ in range(300):
        three = 2.0 ** rnd.uniform(0, 3, 3)
        three[0] = rnd.choice([three[0], 1, 2, 4 * (1 + 2.0 ** -22)])
        three *= rnd.choice([1, 100])
        alone = raster_model.scaled_q(raster.one_over_w(three, np.array([0])).tolist())
        for other in (three.min() / rnd.uniform(1, 200), three.max() * 1000):
            beside = raster.one_over_w(np.append(three, other), np.array([0]))[:3]
            assert raster_model.scaled_q(beside.tolist()) == alone


def test_vertex_words_are_the_librarys():
    counts = np.array([3, 5, 4])
    starts = np.cumsum(counts) - counts
    points, ws, uvs, uvs2, colours = corners(12, 2)
    table, near = raster.vertex_table(points, ws, uvs, uvs2, colours, starts), raster.one_over_w(ws, starts)
    for row in range(12):
        vert = raster.make_vertex([round(points[row, 0] * 16), round(points[row, 1] * 16), round(points[row, 2])], np.rint(colours[row]).astype(int).tolist(),
                                  [round(part * 256) / 256 for part in uvs[row]], int(near[row]), [round(part * 256) / 256 for part in uvs2[row]])
        assert table[row].tolist() == raster.vertex_words(vert), row


@pytest.mark.parametrize("change", [{"ws": 0}, {"uvs": 2049}, {"points": 3000}])
def test_what_does_not_fit_a_vertex_is_refused(change):
    given = {"points": np.full((3, 3), 5.0), "ws": np.full(3, 5.0), "uvs": np.zeros((3, 2)), "uvs2": np.zeros((3, 2)), "colors": np.zeros((3, 4))}
    for name, value in change.items():
        given[name] = given[name] * 0 + value
    with pytest.raises(ValueError):
        raster.vertex_table(**given, starts=np.array([0]))


# ---- batches -------------------------------------------------------------------------------
KINDS = [dict(zip(("shade", "texture", "two", "alpha"), on)) for on in ((0, 0, 0, 0), (1, 0, 0, 0), (0, 1, 0, 0), (1, 1, 0, 1), (0, 1, 1, 0), (1, 1, 1, 1))]


@pytest.mark.parametrize("kind", KINDS)
def test_a_batch_is_what_the_slower_calls_draw(kind):
    """With distances that are powers of two, for which both ways send the same 1/w."""
    points, ws, uvs, uvs2, colours = corners(40, 3, lambda rnd, n: 2.0 ** rnd.integers(1, 9, n))
    colours = np.rint(colours)
    rnd = np.random.default_rng(4)
    pictures = []
    three = [rnd.integers(0, 40, n) for n in (18, 7, 9)]
    for batch in (True, False):
        link, r = new_raster()
        if kind["alpha"]:
            r.blend(True, mode="over")
            r.color_combine("modulate", False, True)
        for topology, indices in zip(("list", "strip", "fan"), three):
            if batch:
                assert r.send_batch(raster.vertex_table(points, ws, uvs, uvs2, colours, np.array([0])), indices, topology, **kind, color=0x5A7F) == len(raster.primitives(indices, topology))
            else:
                r.near_plane(1)
                r.load_vertices(0, points.tolist(), colours[:, :4 if kind["alpha"] else 3].tolist() if kind["shade"] else None, uvs.tolist() if kind["texture"] else None,
                                ws.tolist(), uvs2.tolist() if kind["two"] else None)
                r.draw_indexed(indices.tolist(), topology, color=0x5A7F)
        pictures.append(picture(link))
    assert (pictures[0] == pictures[1]).all() and np.count_nonzero(pictures[0]) > W * H / 3


def test_shared_vertices_and_vertices_of_ones_own():
    """The same picture from vertices that triangles share, however the buffer has been turned, and from three for each triangle in a batch of its own."""
    given = corners(200, 5)
    indices = np.random.default_rng(6).integers(0, 200, 120)
    pictures = []
    for turned in (0, 100, 255, None):
        link, r = new_raster()
        if turned is None:
            for three in indices.reshape(-1, 3):
                r.send_batch(raster.vertex_table(*[column[three] for column in given], np.array([0])), [0, 1, 2], shade=True, texture=True)
        else:
            if turned:
                r.send_batch(np.zeros((turned, 15), np.uint16), [0, 0, 0])
            r.send_batch(raster.vertex_table(*given, np.array([0])), indices, shade=True, texture=True)
        pictures.append(picture(link))
    assert all((one == pictures[0]).all() for one in pictures) and len(np.unique(pictures[0])) > 100


def test_restart():
    """Strips and fans one after the other in one batch, and what a list takes."""
    table = raster.vertex_table(*corners(30, 7), np.array([0]))
    runs = [[0, 1, 2, 3], [9, 8, 7], [20, 21, 3, 5, 6, 7]]
    for topology in ("strip", "fan"):
        pictures = []
        for how in ("restart", "apart", "list"):
            link, r = new_raster()
            if how == "restart":
                assert r.send_batch(table, [index | (raster.INDEX_RESTART if at == 0 else 0) for run in runs for at, index in enumerate(run)], topology, shade=True) == 7
            for run in runs if how != "restart" else ():
                if how == "apart":
                    r.send_batch(table, run, topology, shade=True)
                else:
                    r.send_batch(table, [index for _at, three in raster.primitives(run, topology) for index in three], shade=True)
            pictures.append(picture(link))
        assert (pictures[0] == pictures[1]).all() and (pictures[0] == pictures[2]).all() and pictures[0].any()


def test_what_a_batch_refuses():
    _link, r = new_raster()
    table = np.zeros((257, 15), np.uint16)
    assert r.send_batch(table[:3], []) == 0
    for rows, indices in ((table, [0, 1, 2]), (table[:3], [0, 1, 3])):
        with pytest.raises(ValueError):
            r.send_batch(rows, indices)
    r.load_vertices(0, [(0, 0, 0), (9, 0, 0), (0, 9, 0)])
    r.send_batch(table[:3], [0, 1, 2])
    with pytest.raises(ValueError):                                        # what was there before may be gone
        r.draw_indexed([0, 1, 2])
