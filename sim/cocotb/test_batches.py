"""From triangles to batches: meshlets, packing and strips (sw/host/gpu_pass.py), Raster.send_batch and the words of a vertex (sw/host/raster.py), and draw calls by index
(sw/host/gpu.py), on the reference model."""

import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "sw" / "host"), str(ROOT / "sim" / "models")]

import gpu  # noqa: E402
import gpu_pass  # noqa: E402
import mesh  # noqa: E402
import raster  # noqa: E402
import raster_model  # noqa: E402
import workloads  # noqa: E402
from corridor import ModelLink  # noqa: E402
from vertex_buffer import BufferRaster, primitives  # noqa: E402

W, H = 64, 48


def new_raster():
    link = ModelLink()
    r = BufferRaster(link, 0, W, H, "indexed")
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
                assert r.send_batch(raster.vertex_table(points, ws, uvs, uvs2, colours, np.array([0])), indices, topology, **kind, color=0x5A7F) == len(primitives(indices, topology))
            else:
                r.near_plane(1)
                r.load_vertices(0, points.tolist(), colours[:, :4 if kind["alpha"] else 3].tolist() if kind["shade"] else None, uvs.tolist() if kind["texture"] else None,
                                ws.tolist(), uvs2.tolist() if kind["two"] else None)
                r.draw_indexed(indices.tolist(), topology, color=0x5A7F)
        pictures.append(picture(link))
    assert (pictures[0] == pictures[1]).all() and np.count_nonzero(pictures[0]) > W * H / 3


@pytest.mark.parametrize("cull", [None, "cw", "ccw"])
@pytest.mark.parametrize("persp", [True, False])
@pytest.mark.parametrize("kind", KINDS)
def test_lists_of_vertices_as_a_batch(kind, persp, cull):
    """draw_batch, which takes lists, against vertices loaded and drawn by hand: with and without perspective, and culled by the FPGA."""
    points, ws, uvs, uvs2, colours = corners(30, 13, lambda rnd, n: 2.0 ** rnd.integers(1, 6, n))
    more = {"uvs": uvs.tolist()} if kind["texture"] else {}
    more |= {"uvs2": uvs2.tolist()} if kind["two"] else {}
    more |= {"colors": np.rint(colours[:, :4 if kind["alpha"] else 3]).astype(int).tolist()} if kind["shade"] else {}
    more |= {"ws": ws.tolist()} if persp else {}
    pictures, culled = [], []
    for by_hand in (True, False):
        link, r = new_raster()
        r.perspective_color(True)                                          # which is for triangles in perspective only
        r.blend(True)                                                      # so that an alpha shows
        link.mem_write(0, [0x2104] * (W * H))
        for topology, indices in (("list", range(30)), ("strip", [3, 7, 1, 12, 20, 25, 6]), ("fan", [9, 2, 28, 17, 4])):
            if by_hand:
                r.load_vertices(0, points.tolist(), **more)
                drawn = r.draw_indexed(indices, topology, cull, 0x5A7F)
            else:
                drawn = r.draw_batch(points.tolist(), indices, topology, cull=cull, color=0x5A7F, **more)
            assert drawn == {"list": 10, "strip": 5, "fan": 3}[topology]
        pictures.append(picture(link))
        culled.append(link.units[1][1].culled)
    assert (pictures[0] == pictures[1]).all() and np.count_nonzero(pictures[0]) > 300
    assert culled[0] == culled[1] and (culled[0] > 0) == (cull is not None)


def test_what_a_list_of_vertices_refuses():
    _link, r = new_raster()
    three = [(0, 0, 0), (9, 0, 0), (0, 9, 0)]
    assert r.draw_batch(three, range(3)) == 1 and r.draw_batch([], []) == 0
    for wrong in ({"colors": [(1, 2, 3)]}, {"colors": [(1, 2, 256)] * 3}, {"colors": [(1, 2, 3), (1, 2, 3), (1, 2, 3, 4)]}, {"uvs": [(0, 0)] * 2}, {"ws": [1, 1, 0], "uvs": [(0, 0)] * 3},
                  {"uvs": [(2049, 0)] * 3, "ws": [1, 1, 1]}, {"indices": [0, 1, 3]}, {"points": [(3000, 0, 0)] * 3}, {"points": [(0, 0, 0)] * 257}):
        with pytest.raises(ValueError):
            r.draw_batch(**{"points": three, "indices": [0, 1, 2], **wrong})
    r.draw_batch(three, range(3), uvs=[(2049, 0)] * 3)                     # without perspective: further
    r.texture2(raster.Textures(r, W * H).add([[1] * 8] * 8), clamp=True)
    with pytest.raises(ValueError):
        r.draw_batch(three, range(3), uvs=[(0, 0)] * 3, uvs2=[(raster.MAX_UV_CLAMP + 1, 0)] * 3)


def test_a_pause_after_each_batch(monkeypatch):
    """slow() lets one see how a picture is made: every batch is on the screen before the pause."""
    _link, r = new_raster()
    done = []
    monkeypatch.setattr(r, "sync", lambda: done.append("drawn"))
    monkeypatch.setattr(raster.time, "sleep", done.append)
    r.slow(0.25)
    done.clear()
    r.draw_batch([(0, 0, 0), (9, 0, 0), (0, 9, 0)], range(3))
    assert done == ["drawn", 0.25]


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
                    r.send_batch(table, [index for _at, three in primitives(run, topology) for index in three], shade=True)
            pictures.append(picture(link))
        assert (pictures[0] == pictures[1]).all() and (pictures[0] == pictures[2]).all() and pictures[0].any()


def test_what_a_batch_refuses():
    _link, r = new_raster()
    table = np.zeros((257, 15), np.uint16)
    assert r.send_batch(table[:3], []) == 0
    for rows, indices in ((table, [0, 1, 2]), (table[:3], [0, 1, 3])):
        with pytest.raises(ValueError):
            r.send_batch(rows, indices)


# ---- cutting ---------------------------------------------------------------------------------
def slowly_packed(at, counts, runs, most):
    """The batches, each its polygons as tuples of vertices, by the rule as it reads."""
    batches, have, polygons = [], None, [tuple(part.tolist()) for part in np.split(at, np.cumsum(counts)[:-1])]
    for number, polygon in enumerate(polygons):
        if number in runs or len(have | set(polygon)) > most:
            batches.append([])
            have = set()
        have |= set(polygon)
        batches[-1].append(polygon)
    return batches


@pytest.mark.parametrize("most", [8, 20, 256])
def test_pack(most):
    """Every polygon once and in its order, as many to a batch as fit, and each batch's vertices once, in the order in which they are first used."""
    rnd = np.random.default_rng(most)
    for vertices in (9, 60, 700, 5000):
        counts = rnd.integers(3, 8, 900)
        runs = np.append(0, np.sort(rnd.choice(np.arange(1, 900), rnd.integers(0, 30), replace=False)))
        run_of = np.repeat(np.arange(len(runs)), np.diff(np.append(runs, 900)))
        at = np.concatenate([rnd.choice(vertices, n, replace=False) + vertices * run for n, run in zip(counts, run_of)])
        rows, vertex_starts, polygon_starts, numbers = gpu_pass.pack(at, counts, runs, most)
        want = slowly_packed(at, counts, set(runs.tolist()), most)
        assert polygon_starts.tolist() == np.cumsum([0] + [len(batch) for batch in want])[:-1].tolist()
        corner_ends = np.append(0, np.cumsum(counts))
        for n, (first, row) in enumerate(zip(polygon_starts, vertex_starts)):
            last, last_row = np.append(polygon_starts, 900)[n + 1], np.append(vertex_starts, len(rows))[n + 1]
            corners = slice(corner_ends[first], corner_ends[last])
            own = rows[row:last_row]
            assert own.tolist() == list(dict.fromkeys(at[corners].tolist())) and len(own) <= most
            assert (own[numbers[corners]] == at[corners]).all()


def test_pack_at_the_limit():
    fan = np.arange(256)
    assert gpu_pass.pack(fan, np.array([256]), np.array([0]))[1].tolist() == [0]
    assert gpu_pass.pack(np.append(fan, [0, 1, 256]), np.array([256, 3]), np.array([0]))[1].tolist() == [0, 256]
    assert gpu_pass.pack(np.append(fan, [0, 1, 255]), np.array([256, 3]), np.array([0]))[1].tolist() == [0]
    with pytest.raises(ValueError):
        gpu_pass.pack(np.arange(257), np.array([257]), np.array([0]))
    assert all(len(part) == 0 for part in gpu_pass.pack(np.zeros(0, int), np.zeros(0, int), np.zeros(0, int)))


def polygons_of(shape):
    """[(range, vertices of a polygon)], and that each meshlet is small enough, and its vertices are each there once."""
    ends = np.cumsum(shape.sheets)
    for part in np.split(shape.vertices, ends[:-1]):
        assert 0 < len(part) <= 256 and len(np.unique(part)) == len(part)
    corners = np.split(shape.at, np.cumsum(shape.counts)[:-1])
    begins = ends - shape.sheets
    assert all(begins[sheet] <= part.min() and part.max() < ends[sheet] for part, sheet in zip(corners, shape.sheet_of))
    assert (shape.sheet_runs[shape.sheet_of] == shape.run_of).all()
    return [(run, tuple(shape.vertices[part].tolist())) for run, part in zip(shape.run_of.tolist(), corners)]


@pytest.mark.parametrize("name", ["terrain", "shuffled", "knot", "random"])
def test_meshlets_have_every_triangle_once(name):
    flat = workloads.grid(97, 97)
    indices = {"terrain": flat, "shuffled": np.random.default_rng(5).permutation(flat.reshape(-1, 3)).ravel(), "knot": workloads.grid(300, 20, closed=True),
               "random": np.random.default_rng(6).integers(0, 5000, 9000)}[name].astype(int)
    cut = gpu_pass.Meshlets(indices, "triangle_list")
    for ranges in ([(0, len(indices))], [(300, 900), (0, 3), (300, 900), (7, 32), (12, 0), (3000, 3000)], [(0, 3), (9, 6)]):
        firsts, counts = np.array(ranges).T
        want = [(run, tuple(three)) for run, (first, count) in enumerate(ranges) for three in indices[first:first + count // 3 * 3].reshape(-1, 3).tolist()]
        assert polygons_of(cut.shape(firsts, counts)) == want
    known = len(cut.at)
    assert cut.shape(firsts, counts).at.tolist() and len(cut.at) == known                 # a range is cut once


def test_ranges_that_never_come_again_are_forgotten():
    cut = gpu_pass.Meshlets(np.arange(30000) % 500, "triangle_list")
    for first in range(0, 90, 3):
        assert len(polygons_of(cut.shape(np.array([first]), np.array([29100])))) == 9700
    assert len(cut.at) < 9 * 65536 + 29100 and len(cut.keys) < 25


@pytest.mark.parametrize("restarts", [True, False])
def test_strips(restarts):
    rnd = np.random.default_rng(7)
    indices = np.where(rnd.random(3000) < 0.02 * restarts, 65535, rnd.integers(0, 2000, 3000))
    cut = gpu_pass.Meshlets(indices, "triangle_strip", 65535)
    ranges = [(0, 3000), (5, 40), (6, 40), (100, 2)]
    want, places = [], []
    for run, (first, count) in enumerate(ranges):
        strip = []
        for at in range(first, first + count):
            strip = [] if indices[at] == 65535 else [*strip, int(indices[at])]
            if len(strip) >= 3:
                a, b, c = strip[-3:]
                want.append((run, (a, b, c) if len(strip) % 2 else (a, c, b)))
                places.append(len(strip) - 3)
    shape = cut.shape(*np.array(ranges).T)
    assert polygons_of(shape) == want
    assert (shape.place % 2 == np.array(places) % 2).all() and ((np.diff(shape.place) == 1) == (np.diff(places) == 1)).all()
    in_a_row = gpu_pass.Meshlets(None, "triangle_strip").shape(np.array([0, 0]), np.array([700, 5]))
    assert in_a_row.sheets.tolist() == [256, 256, 192, 5]


def test_faces():
    """A face of which a range has all triangles is one polygon; one that it has in part, or that is not where triangles begin, is triangles."""
    indices, faces = mesh.polygons([4, 3, 6, 5])
    buffer = gpu.Buffer(indices, faces)
    cut = buffer.meshlets("triangle_list")
    fan = lambda first, last: [tuple(range(first, last))]  # noqa: E731
    split = lambda first, last: [(first, n, n + 1) for n in range(first + 1, last - 1)]  # noqa: E731
    for (first, count), want in {(0, 30): fan(0, 4) + fan(4, 7) + fan(7, 13) + fan(13, 18), (3, 27): split(0, 4)[1:] + fan(4, 7) + fan(7, 13) + fan(13, 18),
                                 (0, 27): fan(0, 4) + fan(4, 7) + fan(7, 13) + split(13, 18)[:2], (12, 6): split(7, 13)[1:3], (9, 13): fan(7, 13)}.items():
        assert polygons_of(cut.shape(np.array([first]), np.array([count]))) == [(0, polygon) for polygon in want]
    odd = cut.shape(np.array([1]), np.array([12]))
    assert [part for _run, part in polygons_of(odd)] == [tuple(row) for row in indices[1:13].reshape(-1, 3).tolist()]
    large, faces = mesh.polygons([242, 243])
    shape = gpu.Buffer(large, faces).meshlets("triangle_list").shape(np.array([0]), np.array([len(large)]))
    assert shape.counts.tolist() == [242] + [3] * 241


@pytest.mark.parametrize("indices, faces", [([0, 1, 2, 0, 2, 3], [1]), ([0, 1, 2, 0, 2, 3], [3]), ([0, 1, 2, 0, 3, 4], [2]), ([0, 1, 2, 5, 2, 3], [2]), ([0, 1, 2], [1, 0])])
def test_faces_that_are_none(indices, faces):
    with pytest.raises(ValueError):
        gpu.Buffer(np.array(indices, np.uint16), faces)


def test_faces_are_of_indices():
    with pytest.raises(ValueError):
        gpu.Buffer({"position": np.zeros((3, 3))}, faces=[1])
    buffer = gpu.Buffer(np.array([0, 1, 2, 0, 2, 3], np.uint16), faces=[2])
    with pytest.raises(ValueError):
        buffer.write(np.array([7], np.uint16), 3)


def drawn(words, topology):
    """The triangles that index words make, without their winding."""
    runs = []
    for word in words.tolist():
        if word & raster.INDEX_RESTART:
            runs.append([])
        runs[-1].append(word & 0xFF)
    return [tuple(sorted(three)) for run in runs for _at, three in primitives(run, topology)]


def test_index_words():
    # Triangles 0 to 5 of a strip and what clipping left of one, a pentagon; 3 is missing, and a batch ends behind 6.
    strip = lambda n: [n, n + 1, n + 2] if n % 2 == 0 else [n, n + 2, n + 1]  # noqa: E731
    polygons, place = [strip(0), strip(1), strip(2), strip(4), strip(5), [20, 21, 22, 23, 24], strip(6), strip(7)], np.array([0, 1, 2, 4, 5, -1, 6, 7])
    counts, sheet_of, batch_of = np.array([len(part) for part in polygons]), np.where(place < 0, -1, 0), np.array([0] * 7 + [1])
    words, many = gpu_pass.index_words(np.concatenate(polygons), counts, batch_of, np.array([True, True]), sheet_of, place)
    r = raster.INDEX_RESTART
    assert words.tolist() == [r, 1, 2, 3, 4, r | 4, 5, 6, 7, r | 20, 21, 24, 22, 23, r | 6, 7, 8, r | 7, 8, 9] and many.tolist() == [17, 3]
    words, many = gpu_pass.index_words(np.concatenate(polygons), counts, batch_of, np.array([False, False]), sheet_of, place)
    assert drawn(words, "fan") == [tuple(sorted((part[0], *two))) for part in polygons for two in zip(part[1:], part[2:])] and many.tolist() == [23, 3]


# ---- drawing ---------------------------------------------------------------------------------
VIEW = gpu.perspective(90, W / H, 1)


def frame_of(calls, **desc):
    """The picture that calls(device, frame) draw, the words on the link for each vertex by its place, and the Stats."""
    link = ModelLink()
    device = gpu.Device(link, W, H, fmt="indexed")
    tables, write = [], device.raster.send_batch
    device.raster.send_batch = lambda rows, indices, *rest: (tables.append((np.array(rows), np.array(indices))), write(rows, indices, *rest))[1]
    frame = device.begin_pass(clear_color=(0, 0, 0), clear_depth=1.0)
    frame.set_pipeline(device.create_pipeline(**{"depth_compare": "less", **desc}))
    frame.set_uniforms(transform=VIEW)
    calls(device, frame)
    stats = frame.end()
    return picture(link), tables, stats


def hills(n=20, repeats=2.0):
    """A piece of land before the eye, all of it in view, and its triangles."""
    z, x = np.meshgrid(np.linspace(-9, -2, n), np.linspace(-0.9, 0.9, n), indexing="ij")
    part = np.linspace(0, repeats, n)
    return {"position": np.stack([-x * z, (part[:, None] / repeats - 0.5) * z * -1.3 + 0.1 * np.sin(5 * x + z), z], axis=2).reshape(-1, 3),
            "uv0": np.stack([np.tile(part, n), np.repeat(part, n)], axis=1)}, workloads.grid(n, n).astype(np.uint32)


def noise(device, low=0.0):
    return device.create_texture(np.random.default_rng(3).uniform(low, 1 - low, (16, 16, 3)))


def steps(one, other):
    """For each pixel the largest difference of its three parts."""
    return np.max([np.abs((one >> at & most).astype(int) - (other >> at & most)) for at, most in ((11, 31), (5, 63), (0, 31))], axis=0)


def test_a_shared_vertex_is_sent_once():
    vertices, indices = hills()

    def draw(device, frame):
        frame.set_texture(0, noise(device, 0.4))
        frame.set_vertex_buffer(device.create_buffer(vertices))
        frame.set_index_buffer(device.create_buffer(indices))
        frame.draw_indexed(0, len(indices))

    shared, tables, stats = frame_of(draw)
    assert stats.clipped == stats.culled == 0 and stats.triangles == 2 * 19 * 19 and 400 <= stats.vertices < 450
    assert stats.vertices == sum(len(rows) for rows, _indices in tables) and stats.words == 9 * stats.vertices + 3 * stats.triangles

    def draw_apart(device, frame):
        frame.set_texture(0, noise(device, 0.4))
        frame.set_vertex_buffer(device.create_buffer({name: column[indices] for name, column in vertices.items()}))
        frame.draw(0, len(indices))

    apart, _tables, more = frame_of(draw_apart)
    assert more.vertices == 3 * more.triangles and np.count_nonzero(shared) > W * H / 4
    # (The texture's coordinates are moved for each triangle there and not at all here. The FPGA rounds them the other way then on many pixels, by a sixteenth of a texel: hence so little contrast.)
    assert steps(shared, apart).max() <= 2


@pytest.mark.parametrize("cull", ["none", "back", "front"])
def test_strips_are_what_a_list_draws(cull):
    """A strip by index with restarts, and vertices in a row, parts of them out of view: the same triangles as a list of them."""
    n = 14
    vertices, indices = hills(n)
    vertices["position"] = vertices["position"] * (2.2, 1, 1)                          # beyond both sides
    vertices["position"][::5, 1] += 1.0                                                # some are turned away
    rows = np.concatenate([[place for column in range(n) for place in (row * n + column, (row + 1) * n + column)] + [0xFFFFFFFF] for row in range(n - 1)]).astype(np.uint32)
    ways = []
    for way in ("list", "strip", "row"):
        def draw(device, frame):
            frame.set_vertex_buffer(device.create_buffer({"position": vertices["position"], "color": np.random.default_rng(8).uniform(0, 1, (n * n, 3))} if way != "row" else
                                                         {"position": vertices["position"][rows[:2 * n]], "color": np.random.default_rng(8).uniform(0, 1, (n * n, 3))[rows[:2 * n]]}))
            if way == "row":
                return frame.draw(0, 2 * n)
            three = [strip[at:at + 3] if at % 2 == 0 else strip[[at, at + 2, at + 1]] for strip in rows.reshape(n - 1, -1)[:, :-1] for at in range(2 * n - 2)]
            used = np.concatenate(three).astype(np.uint32) if way == "list" else rows
            frame.set_index_buffer(device.create_buffer(used))
            frame.draw_indexed(0, len(used))
        ways.append(frame_of(draw, topology="triangle_list" if way == "list" else "triangle_strip", cull=cull, dither=False))
    (listed, _t, a), (striped, tables, b), (_row, _t2, c) = ways
    assert a[2:6] == b[2:6] and a.clipped and (a.culled > 0) == (cull != "none") and listed.any()
    assert steps(listed, striped).max() <= 1 and (listed != striped).mean() < 0.01 and b.words < a.words       # (what is left of a clipped triangle is divided another way)
    assert c.triangles and c.vertices < 3 * n + 9


def test_faces_draw_the_same_with_less():
    rnd = np.random.default_rng(11)
    places, counts = [], []
    for n in range(40):
        many = int(rnd.integers(3, 8))
        turn, tilt = np.sort(rnd.uniform(0, 2 * np.pi, many)), rnd.uniform(-1, 1, 2)
        flat = np.stack([np.cos(turn), np.sin(turn), np.cos(turn) * tilt[0] + np.sin(turn) * tilt[1]], axis=1)
        places.append(flat * rnd.uniform(0.5, 2) + (rnd.uniform(-5, 5), rnd.uniform(-4, 4), -rnd.uniform(2.5, 8)))
        counts.append(many)
    indices, faces = mesh.polygons(counts)
    pictures = []
    for hint in (faces, None):
        def draw(device, frame):
            frame.set_vertex_buffer(device.create_buffer({"position": np.concatenate(places), "color": np.repeat(rnd.uniform(0.2, 1, (40, 3)) if hint is None else colours, counts, axis=0)}))
            frame.set_index_buffer(device.create_buffer(indices, faces=hint))
            frame.multi_draw_indexed((3 * (np.cumsum(faces) - faces)).tolist(), (3 * faces).tolist())
        colours = np.random.default_rng(12).uniform(0.2, 1, (40, 3))
        rnd = np.random.default_rng(12)
        pictures.append(frame_of(draw, dither=False))
    (one, _tables, few), (other, _more, many) = pictures
    assert few.polygons == 40 and many.polygons == faces.sum() and few.clipped > 5
    assert (one == other).mean() > 0.995 and few.words < many.words and np.count_nonzero(one) > 500


def test_a_picture_does_not_depend_on_what_else_is_drawn():
    """Each vertex goes out with the same words, up to the shift of 1/w, and the picture stays the same in every pixel, when something is drawn behind it, and near the eye
    but out of view, in the same draw call."""
    vertices, indices = hills()
    behind = np.array([(-30, -20, -40), (30, -20, -40), (0, 30, -40)], float)
    near = np.array([(3, 0, -1.2), (4, 0, -1.2), (3, 1, -1.2)], float)
    small = np.array([(0.001, 0.9, -1.01), (0.002, 0.9, -1.01), (0.001, 0.901, -1.01)], float)       # in view, nearer than all else, and no pixel
    pictures, words = [], []
    for more in ([], [behind], [near, behind], [small, behind]):
        extra = np.concatenate([np.zeros((0, 3)), *more])
        together = {"position": np.concatenate([vertices["position"], extra]), "uv0": np.concatenate([vertices["uv0"], np.zeros((len(extra), 2))])}
        order = np.concatenate([len(vertices["uv0"]) + np.arange(len(extra)), indices]).astype(np.uint32)

        def draw(device, frame):
            frame.set_texture(0, noise(device), gpu.Sampler(mip="nearest"))
            frame.set_vertex_buffer(device.create_buffer(together))
            frame.set_index_buffer(device.create_buffer(order))
            frame.draw_indexed(0, len(order))

        shot, tables, _stats = frame_of(draw)
        pictures.append(shot)
        words.append({tuple(row[:9]): int(row[9]) | int(row[10]) << 16 for rows, _indices in tables for row in rows.tolist()})
    for shot, sent in zip(pictures[1:], words[1:]):
        assert (shot[pictures[0] != 0] == pictures[0][pictures[0] != 0]).all()
        assert all(np.log2(sent[key] / near_w) % 1 == 0 for key, near_w in words[0].items())
    assert (pictures[1] != pictures[0]).any() and np.count_nonzero(pictures[0]) > W * H / 4


@pytest.mark.parametrize("repeats, shift, shared", [(127, 0, True), (129, 0, True), (255, 0, True), (257, 0, False), (4, 1e4, True), (4, -1e4, True)])
def test_texture_coordinates_beyond_the_range(repeats, shift, shared):
    """A mesh in one meshlet, with a texture of 16 texels: within 2,048 of 0 as it is, up to 4,096 across after it was moved as a whole, and beyond that each triangle alone.
    The same picture as with a texture coordinate that is near 0."""
    vertices, indices = hills(12, repeats)
    pictures = []
    for moved in (True, False):
        def draw(device, frame):
            frame.set_texture(0, noise(device), gpu.Sampler(mip="none", mag="nearest"))
            at = vertices["uv0"] + shift
            if not moved:
                at = at[indices].reshape(-1, 3, 2)
                at = (at - np.floor(at.mean(axis=1, keepdims=True))).reshape(-1, 2)
            frame.set_vertex_buffer(device.create_buffer({"position": vertices["position"] if moved else vertices["position"][indices], "uv0": at}))
            frame.set_index_buffer(device.create_buffer(indices if moved else np.arange(len(indices), dtype=np.uint32)))
            frame.draw_indexed(0, len(indices))
        shot, _tables, stats = frame_of(draw)
        pictures.append(shot)
        assert not moved or stats.vertices == (144 if shared else 3 * stats.triangles)
    assert (pictures[0] == pictures[1]).mean() > 0.97


def test_multi_draw_indexed():
    """Parts of an index buffer, each with a base of its own, and draws with uniforms of their own: what single draws make, and fewer batches."""
    square = {"position": np.concatenate([np.array([(-1, -1, 0), (1, -1, 0), (1, 1, 0), (-1, 1, 0)]) * 0.2 + (x, y, -1.5) for x in (-0.8, 0, 0.8) for y in (-0.5, 0.5)]),
              "color": np.random.default_rng(2).uniform(0.2, 1, (24, 3))}
    indices = np.array([0, 1, 2, 0, 2, 3, 9, 9, 9, 3, 0, 1], np.uint16)
    firsts, counts, bases = [0, 0, 9, 0, 3], [6, 6, 3, 3, 3], [0, 4, 8, 12, 20]
    shots = []
    for way in ("many", "single"):
        def draw(device, frame):
            frame.set_vertex_buffer(device.create_buffer(square))
            frame.set_index_buffer(device.create_buffer(indices))
            if way == "many":
                frame.multi_draw_indexed(firsts, counts, bases)
            else:
                for what in zip(firsts, counts, bases):
                    frame.set_uniforms(transform=VIEW + 0)
                    frame.draw_indexed(*what)
        shots.append(frame_of(draw))
    assert (shots[0][0] == shots[1][0]).all() and shots[0][0].any()
    assert shots[0][2].triangles == 7 and shots[0][2].vertices == 4 + 4 + 3 + 3 + 3
    assert len(shots[0][1]) == len(shots[1][1]) == 1


def test_draws_with_one_state_share_a_batch():
    """However many draw calls; and a draw whose vertices all have one colour, which is in a register, does not share with one of another colour."""
    corner = {"position": np.array([(-0.5, -0.5, -1.5), (0.5, -0.5, -1.5), (0, 0.5, -1.5)])}

    def draw(device, frame, tints=((1, 0, 0, 1), (1, 0, 0, 1), (0, 1, 0, 1))):
        frame.set_vertex_buffer(device.create_buffer(corner))
        frame.set_index_buffer(device.create_buffer(np.arange(3, dtype=np.uint16)))
        for n, tint in enumerate(tints):
            move = np.eye(4)
            move[0, 3] = 0.1 * n
            frame.set_uniforms(transform=VIEW @ move, color=tint)
            frame.draw_indexed(0, 3)

    assert [len(rows) for rows, _indices in frame_of(draw)[1]] == [6, 3]


def test_writing_indices_cuts_them_again():
    vertices = {"position": np.array([(-1, -1, -2), (0, -1, -2), (0, 1, -2), (0, -1, -2), (1, -1, -2), (1, 1, -2)], float)}
    link = ModelLink()
    device = gpu.Device(link, W, H, fmt="indexed")
    indices = device.create_buffer(np.array([0, 1, 2], np.uint16))
    seen = []
    for change in (None, [3, 4, 5]):
        if change:
            indices.write(np.array(change, np.uint16))
        frame = device.begin_pass(clear_color=(0, 0, 0), clear_depth=1.0)
        frame.set_pipeline(device.create_pipeline())
        frame.set_uniforms(transform=VIEW)
        frame.set_vertex_buffer(device.create_buffer(vertices))
        frame.set_index_buffer(indices)
        frame.draw_indexed(0, 3)
        frame.end()
        shot = picture(link).reshape(H, W) != 0
        seen.append((shot[:, :W // 2].any(), shot[:, W // 2:].any()))
    assert seen == [(True, False), (False, True)]


def test_a_strip_that_goes_on_in_the_next_meshlet():
    """Of a long strip only the middle is in view, where one meshlet ends and the next begins: the vertices on the border are in the batch twice, and the strip begins anew."""
    n = np.arange(600)
    places = np.stack([(n - 255) * 0.02, np.where(n % 2, 0.5, -0.5), np.full(600, -1.5)], axis=1)
    colours = np.random.default_rng(4).uniform(0.2, 1, (600, 3))
    shots = []
    for strip in (True, False):
        def draw(device, frame):
            frame.set_vertex_buffer(device.create_buffer({"position": places, "color": colours}))
            three = np.concatenate([[at, at + 1 + at % 2, at + 2 - at % 2] for at in range(598)])
            frame.set_index_buffer(device.create_buffer((n if strip else three).astype(np.uint32)))
            frame.draw_indexed(0, 600 if strip else len(three))
        shots.append(frame_of(draw, topology="triangle_strip" if strip else "triangle_list", dither=False))
    (one, tables, stats), (other, _tables, _stats) = shots
    assert len(tables) == 1 and np.count_nonzero(tables[0][1] & raster.INDEX_RESTART) == 2 + stats.clipped and stats.triangles > 100
    assert steps(one, other).max() <= 1 and (one != other).mean() < 0.01 and np.count_nonzero(one) > W * H / 3


def test_draws_of_all_kinds_in_one_pass():
    """Vertices in a row, by index, strips, and lines, in one pass and with one index buffer there all the time: what a pass for each draws. With a texture that repeats
    further than a vertex reaches, so that meshlets are moved, whatever is drawn before them."""
    vertices, indices = hills(12, 200)
    vertices["position"][:, 0] *= 0.4
    kinds = [("triangle_list", False, 99), ("triangle_list", True, len(indices)), ("triangle_strip", False, 24), ("line_list", False, 20), ("triangle_list", True, 150), ("triangle_list", False, 30)]
    pictures = []
    for together in (True, False):
        link = ModelLink()
        device = gpu.Device(link, W, H, fmt="indexed")
        texture, buffers, order = noise(device), device.create_buffer(vertices), device.create_buffer(indices)
        pipelines = {topology: device.create_pipeline(topology=topology, depth_compare="lequal") for topology, _indexed, _count in kinds}
        frame = None
        for n, (topology, indexed, count) in enumerate(kinds):
            if frame is None:
                frame = device.begin_pass(clear_color=None if n else (0, 0, 0), clear_depth=None if n else 1.0)
            frame.set_pipeline(pipelines[topology])
            frame.set_texture(0, texture, gpu.Sampler(mip="none"))
            frame.set_vertex_buffer(buffers)
            frame.set_index_buffer(order)
            move = np.eye(4)
            move[0, 3] = 0.5 * n - 1.2
            frame.set_uniforms(transform=VIEW @ move)
            (frame.draw_indexed if indexed else frame.draw)(0, count)
            if not together or n == len(kinds) - 1:
                frame.end()
                frame = None
        pictures.append(picture(link))
    assert (pictures[0] == pictures[1]).all() and np.count_nonzero(pictures[0]) > W * H / 3


def test_bias_by_slope_of_triangles_with_common_vertices():
    """Two triangles with a common edge, one facing the eye and one steep: each has the bias of its own slope, as when they share nothing."""
    places = np.array([(-1, -0.6, -2), (0, -0.6, -2), (0, 0.6, -2), (1.5, 0, -6)], float)
    indices = np.array([0, 1, 2, 2, 1, 3], np.uint16)
    sent = []
    for shared in (True, False):
        def draw(device, frame):
            frame.set_vertex_buffer(device.create_buffer({"position": places if shared else places[indices]}))
            frame.set_index_buffer(device.create_buffer(indices if shared else np.arange(6, dtype=np.uint16)))
            frame.draw_indexed(0, 6)
        _shot, tables, _stats = frame_of(draw, depth_bias_slope=3.0)
        sent.append([rows[numbers & 0xFF, :3].tolist() for rows, numbers in tables])
    assert sent[0] == sent[1] and sent[0][0][1][2] != sent[0][0][4][2]


def test_vertices_at_and_behind_the_eye():
    """A mesh that goes through the eye: what is not before it is cut off, without a division by 0."""
    z = np.linspace(-6, 6, 13)                                    # one of them is 0
    places = np.stack([np.tile([-1.0, 1.0], 13), np.full(26, -0.5), np.repeat(z, 2)], axis=1)

    def draw(device, frame):
        frame.set_vertex_buffer(device.create_buffer({"position": places}))
        frame.draw(0, 26)

    with np.errstate(all="raise"):
        shot, _tables, stats = frame_of(draw, topology="triangle_strip")
    assert stats.clipped and stats.drawn < 14 and shot.reshape(H, W)[38, 6:58].all() and not shot.reshape(H, W)[:H // 2].any()
