"""The study behind docs/archive/perspective-colour.md: a vertex colour taken through the per-pixel division, how far it is
from exact, by how many bits it is moved up first (k); and how far linear colour is from it. In the hardware's whole numbers (the model's
own setup and division), against fractions. About two seconds: python sim/models/persp_colour_study.py"""
import math, random, sys
from concurrent.futures import ProcessPoolExecutor
from fractions import Fraction as F
from pathlib import Path
sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[2] / "sw" / "host")]
import numpy as np
import raster
import raster_model as rm
KS = (0, 2, 4)
def linear_is_exact():
    """A linear colour (8.16, the half for rounding in it) through the same shift and product, with the reciprocal of a
    power of two: n = 7 (Q = 2**24) gives its whole part back; n = 3 (Q = 2**28, the texture's) a sixteenth of it."""
    values = [c << 16 | low for c in range(256) for low in (0, 1, 0x7FFF, 0x8000, 0xFFFF)]
    return [all(rm.colour_quotient(v, 1 << 31 - n) >> 8 == v >> 16 for v in values) for n in (7, 3)]


def one(seed, wild=False):
    rng = random.Random(f"{seed} {wild}" if wild else seed); triangles = 0; res = {k: [0, 0.0, 0, 0] for k in KS}; lin = [0.0, 0.0, 0]; bucket = {}
    for _ in range(170):
        ratio = rng.choice([1e4, 1e5, 1e6, 1e8] if wild else [1.2, 2, 4, 16, 100, 1000, 4000]); spread = rng.choice([4, 11] if wild else [1, 1, 4])
        pts = [(rng.randint(-spread * 100, (1 + spread) * 160), rng.randint(-spread * 80, (1 + spread) * 120)) for _ in range(3)]
        pts = [(16 * x + rng.randrange(16), 16 * y + rng.randrange(16)) for x, y in pts]
        ws = [1.0, ratio, rng.uniform(1, ratio)]; rng.shuffle(ws)
        cols = [rng.choice([0, 255, rng.randrange(256)]) for _ in range(3)]
        near = raster.one_over_w(np.array(ws)).tolist()
        order = sorted(range(3), key=lambda i: (pts[i][1], pts[i][0]))
        p, c, q = ([v[i] for i in order] for v in (pts, cols, near))
        q = rm.scaled_q(q)
        area = (p[1][0]-p[0][0])*(p[2][1]-p[0][1]) - (p[2][0]-p[0][0])*(p[1][1]-p[0][1])
        if abs(area) < 256 * 40: continue
        verts = [v & 0xFFFF for xy in p for v in xy]
        head = rm.edge_setup_words(verts, 240)
        if head is None: continue
        def plane(values, half=False):
            w = rm.attr_setup_words(verts, head, values, half); g = [w[i] | w[i+1] << 16 for i in (0, 2, 4)]
            g = [rm.signed32(x) for x in g]; step = (p[2][0]-p[0][0]) // (p[2][1]-p[0][1])
            x0, y0 = rm.signed16(head[rm.P_MAJOR]) - (area < 0), head[rm.P_Y]
            return lambda x, y: (g[0] + (y-y0)*(g[1]-step*g[2]) + (x-x0)*g[2]) & 0xFFFFFFFF
        qp = plane(q); lp = plane([v << 16 for v in c], True)
        cp = {k: plane([(((v << 16+k) * z + (1 << 27)) >> 28) for v, z in zip(c, q)]) for k in KS}
        triangles += 1
        n = tries = 0
        while n < 25 and tries < 600:
            tries += 1; x, y = rng.randrange(320), rng.randrange(240); X, Y = 16*x+8, 16*y+8
            e = [(p[(i+1)%3][0]-p[i][0])*(Y-p[i][1]) - (p[(i+1)%3][1]-p[i][1])*(X-p[i][0]) for i in range(3)]
            if area < 0: e = [-v for v in e]
            if min(e) <= 0: continue
            n += 1; bary = [e[1], e[2], e[0]]
            exact = F(sum(b*z*v for b, z, v in zip(bary, q, c)), sum(b*z for b, z in zip(bary, q)))
            want = math.floor(exact + F(1, 2)); Q = qp(x, y)
            for k in KS:
                out = rm.colour_quotient(cp[k](x, y), Q); got = (out + (8 << k)) >> 4 + k; r = res[k]
                r[0] += 1; r[1] = max(r[1], abs(float(F(out, 16 << k) - exact))); r[2] += got != want; r[3] += not 0 <= got <= 255
                b = bucket.setdefault((k, ratio), [0, 0]); b[0] += 1; b[1] += abs(got - want) > 1
            d = abs((lp(x, y) >> 16 & 255) - float(exact)); lin[0] = max(lin[0], d); lin[1] += d; lin[2] += 1
    return res, lin, bucket, triangles
def run(ex, wild):
    """All the triangles of one kind: those that the library lets through, or (`wild`) farther vertices, up to the guard band."""
    total = {k: [0, 0.0, 0, 0] for k in KS}
    linear, count, far_off = [0.0, 0.0, 0], 0, 0
    for res, lin, bucket, triangles in ex.map(one, range(200), [wild] * 200):
        count += triangles
        for k in KS:
            for at, value in enumerate(res[k]):
                total[k][at] = max(total[k][at], value) if at == 1 else total[k][at] + value
        linear = [max(linear[0], lin[0]), linear[1] + lin[1], linear[2] + lin[2]]
        far_off += sum(v[1] for (k, _), v in bucket.items() if k == 4)
    print(f"{'wild' if wild else 'as the library sends them'}: {count} triangles, {total[4][0]} pixels")
    for k, (pixels, worst, other, outside) in total.items():
        print(f"  moved up {k} bits: worst {worst:.3f} of 255 off, {100 * other / pixels:.2f} % not the exact one rounded, {outside} outside 0..255")
    print(f"  4 bits: {far_off} more than one step off;  linear colour: worst {linear[0]:.0f}, mean {linear[1] / linear[2]:.1f} of 255 off")


if __name__ == "__main__":
    print("linear colour comes out as it is with n = 7, n = 3:", linear_is_exact())
    with ProcessPoolExecutor(20) as pool:
        run(pool, False)
        run(pool, True)
