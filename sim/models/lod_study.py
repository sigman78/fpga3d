"""The triangle LOD without division or logarithm function: how good is it,
and how many bits does it need?   (GEO-18)

    python sim/models/lod_study.py            the tables, about a quarter of a minute

A study, not part of the design, which it was made for: what was built of it
is `triangle_lod_word` in raster_model.py. (The pictures are drawn in the
format pc_setup, the one that still has the PC's word.) The PC works out one number a
triangle, the triangle LOD (raster.mip_base): the log2 of how many texels a
step of one pixel crosses at the triangle's middle, as the word that the FPGA
adjusts for each pixel's distance. Can triangle setup do it?

With S = u * Q, T = v * Q and Q at the vertices, the texels crossed by a step
in x at a place are |S' * Q - S * Q'| / Q**2 (S' the gradient). The word is
counted from Q = 2**31, which multiplies by Q**2 again: so Q's square goes
away, and the word is 16 * log2 |N| and a constant, with N = S' * Q - S * Q'.
At the triangle's middle, with the three vertices i, j, k:

    N * 3 * area = sum over the pairs (i, j) of  w_ij * M_ij
    M_ij = S_i * Q_j - S_j * Q_i  =  Q_i * Q_j * (u_i - u_j)
    w_ij = differences of the vertices' y (for a step in x) or x (in y)

No division: the area comes off as its log2. Two ways to M:

  "stq"  from S, T and Q, which are in the parameter list in every format:
         two products of nearly the same size taken from each other
  "uvq"  from u, v and Q, which only an indexed triangle has: no such loss
  "full" from S, T and Q, the two products and their difference in full: no
         such loss either, and four multiplications of 16 bits for one
  "full0" the same, and a difference that can be all from the rounding of S
         and T (each up to a half: (Q_i + Q_j) / 2) is taken for 0

Every number is cut to `bits` bits below its first 1 (a floating point number
with so short a mantissa) before each multiplication, so that one multiplier
block does it. The length of (N_u, N_v) is by its square, N_u**2 + N_v**2, and
log2 is the place of the first 1 with the bits below it as the fraction.
"""
import math
import random
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "sw" / "host"), str(ROOT / "sim" / "models")]
import raster  # noqa: E402
import raster_model as rm  # noqa: E402

LOWEST = -32768
CONSTANT = 12 + 0.5 - raster.LOG_ERROR - 62     # see the module's text, and raster.mip_base


def cut(x, bits):
    """x with only its upper `bits` bits kept, towards 0."""
    n = max(abs(x).bit_length() - bits, 0)
    return (abs(x) >> n << n) * (1 if x >= 0 else -1)


def total(parts, bits):
    """A sum in a register of `bits` + 2: what is far below the largest is lost."""
    n = max(max(abs(p).bit_length() for p in parts) - bits - 2, 0)
    return sum(p >> n for p in parts) << n


def log2_16(x):
    """log2 in sixteenths, as rast_persp has it: the first 1's place, and the bits below."""
    n = x.bit_length() - 1
    return 16 * n + (((x << 4) >> n) & 15), 256 * n + (((x << 8) >> n) & 255)


def triangle_lod(points, stq, uv, bias, bits, way):
    """The word. `points` (x, y) in sixteenths, `stq` whole numbers of 32 bits
    (Q = 2**28 without perspective), `uv` whole numbers of 1/65536."""
    (ax, ay), (bx, by), (cx, cy) = points
    area = abs((bx - ax) * (cy - ay) - (cx - ax) * (by - ay))
    if not area:
        return 0
    step = {"x": (by - cy, cy - ay, ay - by), "y": (cx - bx, ax - cx, bx - ax)}
    squares = []
    for axis in "xy":
        w = step[axis]
        square = []
        for k in (0, 1):
            parts = []
            for i, j in ((0, 1), (1, 2), (2, 0)):
                if way in ("full", "full0"):
                    m = stq[i][k] * stq[j][2] - stq[j][k] * stq[i][2]
                    if way == "full0" and abs(m) <= (stq[i][2] + stq[j][2] + 1) // 2 and stq[0][2] | stq[1][2] | stq[2][2] != raster.Q_ONE:
                        m = 0
                elif way == "stq":
                    one, other = cut(stq[i][k], bits) * cut(stq[j][2], bits), cut(stq[j][k], bits) * cut(stq[i][2], bits)
                    m = total((one, -other), 2 * bits)
                else:
                    m = cut(cut(stq[i][2], bits) * cut(stq[j][2], bits), bits) * cut(uv[i][k] - uv[j][k], bits) >> 28
                parts.append(cut(m, bits) * (w[i] - w[j]))
            n = cut(total(parts, bits + 4), bits)
            square.append(n * n)
        squares.append(sum(square))
    most = max(squares)
    if not most:
        return LOWEST
    # |N| = 16 / 3 * sqrt(most) / area
    lod = log2_16(most)[1] / 2 - log2_16(area)[1] + 256 * (4 - math.log2(3) + CONSTANT + bias)
    lod += 256 * (raster.LOG_ERROR / 4 - raster.LOG_ERROR / 2)            # the two logs' mean errors
    return min(max(math.floor(lod / 16 + 0.5), LOWEST), 32767)


calls = []


def catch(a, b, c, attrs, bias=0, still=False):
    word = original(a, b, c, attrs, bias, still)
    if len(attrs[0]) == 2:
        stq = [(round(u * 65536), round(v * 65536), raster.Q_ONE) for u, v in attrs]
    else:
        stq = [tuple(math.floor(part * 65536 + 0.5) for part in at) for at in attrs]
    uv = [(round(s * 2**28 / q), round(t * 2**28 / q)) if q else (0, 0) for s, t, q in stq]
    points = [(k[0], k[1]) for k in (a, b, c)]
    calls.append((points, stq, uv, bias, rm.signed16(word)))
    return replace(points, stq, uv, bias) & 0xFFFF if replace else word


original, replace = raster.mip_base, None
raster.mip_base = catch


from corridor import EYE, ModelLink, draw  # noqa: E402


def random_triangles(rng, count, kind):
    """Triangles of many kinds, given to mip_base as the library does."""
    for _ in range(count):
        size = 2 ** rng.uniform(1.5, 8.5)
        x, y = rng.uniform(0, 320), rng.uniform(0, 240)
        points = [(round(16 * (x + rng.uniform(-size, size))), round(16 * (y + rng.uniform(-size, size)))) for _ in range(3)]
        if kind == "thin":
            points[2] = tuple(round((p + q) / 2 + rng.uniform(-12, 12)) for p, q in zip(points[0], points[1]))
        points.sort(key=lambda p: (p[1], p[0]))
        (ax, ay), (bx, by), (cx, cy) = points
        if (bx - ax) * (cy - ay) == (cx - ax) * (by - ay):
            continue
        dense = 2 ** rng.uniform(-3, 5) / 16                      # texels a sixteenth of a pixel
        turn, squeeze = rng.uniform(0, 6.3), 2 ** rng.uniform(-3, 0)
        off = [rng.uniform(-1500, 1500) for _ in range(2)] if kind == "far off" else [rng.uniform(-100, 100) for _ in range(2)]
        ws = [rng.uniform(1, rng.choice([1.05, 3, 30])) for _ in range(3)] if kind != "flat" else None
        uv = []
        for px, py in points:
            px, py = px - ax, py - ay
            uv.append((off[0] + dense * (px * math.cos(turn) - py * math.sin(turn)),
                       off[1] + dense * squeeze * (px * math.sin(turn) + py * math.cos(turn))))
        uv = [tuple(min(max(part, -2047), 2047) for part in at) for at in uv]
        if ws:
            near = min(ws)
            q = [2**31 / 1.01 * near / w for w in ws]
            attrs = [(u * k / 2**28, v * k / 2**28, k / 65536) for (u, v), k in zip(uv, q)]
        else:
            attrs = uv
        raster.mip_base(*[(px, py, 0) for px, py in points], attrs, 0)


def highest(word, stq):
    """The largest LOD that a pixel at a vertex gets with this word, in sixteenths."""
    return word + max(32 * (31 - math.log2(max(q, 1))) for _s, _t, q in stq)


def spread(some, bits, way):
    """How far the words are from the PC's, in sixteenths of a level, where it
    matters: a triangle is left out only if every pixel is below level 0 by
    both words. Then how many are drawn from level 0 alone by the PC's word,
    and not by this one."""
    away, lifted = [], 0
    for points, stq, uv, bias, word in some:
        mine = triangle_lod(points, stq, uv, bias, bits, way)
        by_pc, by_this = highest(word, stq), highest(mine, stq)
        if by_pc < 0 and by_this < 0:
            continue
        lifted += by_pc < 0 and by_this >= 16
        away.append(abs(mine - word))
    away.sort()
    return len(away), sum(away) / len(away), away[len(away) * 99 // 100], away[-1], lifted


def magnified(rng, count):
    """Large texels, far from texture coordinate 0, and the distance very different over the triangle:
    S' * Q and S * Q' are then nearly the same, and nothing much is left."""
    for _ in range(count):
        size = 2 ** rng.uniform(1.5, 8.5)
        points = sorted(((round(16 * rng.uniform(0, size)), round(16 * rng.uniform(0, size))) for _ in range(3)), key=lambda p: (p[1], p[0]))
        (ax, ay), (bx, by), (cx, cy) = points
        if (bx - ax) * (cy - ay) == (cx - ax) * (by - ay):
            continue
        off, dense = [rng.uniform(-2000, 2000) for _ in range(2)], 2 ** rng.uniform(-10, -2) / 16
        uv = [(off[0] + dense * (px - ax), off[1] + dense * (py - ay)) for px, py in points]
        ws = [2 ** rng.uniform(0, 6) for _ in range(3)]
        q = [2**31 / 1.01 * min(ws) / w for w in ws]
        raster.mip_base(*[(px, py, 0) for px, py in points], [(u * k / 2**28, v * k / 2**28, k / 65536) for (u, v), k in zip(uv, q)], 0)


def one_texel(rng, count, bits, way):
    """The same texture coordinates at all three vertices (the PC's word is then the lowest there is):
    how many triangles have a pixel at level 1 or above by this word, and the highest LOD, in sixteenths."""
    high = []
    for _ in range(count):
        size = 2 ** rng.uniform(1.5, 8.5)
        points = [(round(16 * rng.uniform(0, size)), round(16 * rng.uniform(0, size))) for _ in range(3)]
        (ax, ay), (bx, by), (cx, cy) = points
        if (bx - ax) * (cy - ay) == (cx - ax) * (by - ay):
            continue
        u, v = rng.uniform(-2000, 2000), rng.uniform(-2000, 2000)
        ws = [2 ** rng.uniform(0, 6) for _ in range(3)]
        q = [round(2**31 / 1.01 * min(ws) / w) for w in ws]
        stq = [(round(u * k / 4096), round(v * k / 4096), k) for k in q]
        high.append(highest(triangle_lod(points, stq, None, 0, bits, way), stq))
    return sum(h >= 16 for h in high), len(high), max(high)


def pictures(job):
    """A picture drawn with the PC's words, or with these: its words."""
    global replace
    what, bits, way = job
    replace = (lambda points, stq, uv, bias: triangle_lod(points, stq, uv, bias, bits, way)) if way else None
    link = ModelLink()
    if what.startswith("corridor"):
        return draw(link, "walls", 400 if "400" in what else EYE, "tri" in what, fmt="pc_setup", say=lambda _t: None)
    r = raster.Raster(link, 0, 320, 240)                      # the demo's scene, without its display and its fog
    r.send_as("pc_setup")
    r.dither(True)
    r.filter(True)
    r.trilinear("tri" in what)
    r.clear_depth()
    tick = int(what.split()[1])
    at = 2 * 320 * 240
    link.mem_write(at, raster.texture_words(raster.texture_tiles(64)))
    r.texture(at, 64, levels=True)
    for shape, size, x in ((raster.cube(), 1.25, -1.5), (raster.octahedron(), 2.2, 1.5)):
        raster.draw_solid(r, shape, (255, 250, 240), size, (x, 0.0, 6.5), (0.011 * tick, 0.017 * tick, 0.005 * tick), True, False, 64, True)
    r.mip(bias=-1.0)
    raster.draw_floor(r, 64, True, slide=tick * 0.02)
    return link.mem_read(0, 320 * 240)


if __name__ == "__main__":
    rng = random.Random(1)
    sets = {}
    for kind in ("flat", "perspective", "far off", "thin"):
        calls.clear()
        random_triangles(rng, 3000, kind)
        sets[kind] = list(calls)
    calls.clear()
    magnified(rng, 6000)
    sets["magnified"] = list(calls)
    calls.clear()
    draw(ModelLink(), fmt="pc_setup", say=lambda _t: None)
    sets["corridor"] = list(calls)
    print("difference from the PC's word, in sixteenths of a level: mean / 99 % are within / worst / lifted off level 0")
    print(f"{'':>10}" + "".join(f"{k + ' (' + str(spread(v, 17, 'uvq')[0]) + ')':>24}" for k, v in sets.items()))
    for way, some in (("stq", (10, 12, 14, 17, 24, 40)), ("uvq", (12, 17)), ("full", (10, 12, 14, 17)), ("full0", (12, 14, 17))):
        for bits in some:
            print(f"{way:<5} {bits:>3} " + "".join("{:>24}".format("{:.2f} / {} / {} / {}".format(*spread(v, bits, way)[1:])) for v in sets.values()), flush=True)

    print("\none texel for the whole triangle: with a pixel at level 1 or above, of, highest LOD in sixteenths")
    for bits, way in ((17, "stq"), (24, "stq"), (17, "full"), (12, "full0"), (17, "full0")):
        print(f"{way:>5} {bits}: ", *one_texel(random.Random(5), 6000, bits, way))
    print("\npixels that are drawn otherwise, of a picture's, and the largest difference of a colour part (of 31 or 63)")
    scenes = ["corridor", "corridor tri", "corridor 400", "demo 40", "demo 40 tri", "demo 333 tri"]
    ways = [(40, None), (17, "stq"), (17, "uvq"), (17, "full0")]
    jobs = [(scene, bits, way) for scene in scenes for bits, way in ways]
    with ProcessPoolExecutor(12) as pool:
        drawn = dict(zip(jobs, pool.map(pictures, jobs)))
    for scene in scenes:
        right = drawn[scene, 40, None]
        line = f"{scene:>14}: "
        for bits, way in ways[1:]:
            pairs = [(a, b) for a, b in zip(right, drawn[scene, bits, way]) if a != b]
            most = max((max(abs((a >> 11) - (b >> 11)), abs((a >> 5 & 63) - (b >> 5 & 63)), abs((a & 31) - (b & 31))) for a, b in pairs), default=0)
            line += f"  {way} {bits}: {len(pairs):>5} ({100 * len(pairs) / len(right):.2f} %), {most}"
        print(line)
