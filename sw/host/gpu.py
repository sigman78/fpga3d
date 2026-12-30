"""The FPGA's rasteriser behind an interface like that of today's graphics
libraries: resources that are uploaded once, pipelines that are made once, and passes that draw.

    device = Device(link)
    wall = device.create_texture(picture)                      # an array of height x width x 3
    mesh = device.create_buffer({"position": places, "uv0": texture_coordinates})
    solid = device.create_pipeline(depth_compare="less")
    glass = device.create_pipeline(depth_compare="less", depth_write=False, blend="alpha")

    frame = device.begin_pass(clear_color=(0, 0, 0), clear_depth=1.0)
    frame.set_pipeline(solid)
    frame.set_texture(0, wall)
    frame.set_vertex_buffer(mesh)
    frame.set_uniforms(transform=perspective(90, 4 / 3, 4) @ view)
    frame.draw(0, 300)
    frame.end()
    device.present()

**It can say more than the FPGA can do.** What a program asks for is answered in one of four ways (FEATURES has the list, docs/graphics-api.md explains it):

    native       the FPGA does it
    pc           the picture is as asked for, but the PC does the work, or some of it
    approximate  it is drawn in the nearest way there is
    missing      it cannot be done; the rest is drawn without it, or, where that would do harm, nothing is

A pipeline has its answers in `notes`. Device.wanted counts how many primitives were drawn with something that was not to be had, and Device.report() says it in
words: run a program, and see what the FPGA should learn next. With Device(strict=True) the last two raise Missing where they are asked for.

Clip space is OpenGL's: x, y and z from -w to w. Depth goes from 0, near, to 1. Colours and alpha go from 0 to 1. Row 0 of a picture is its upper one, at v = 0.
"""

import collections
import dataclasses
import itertools
import math
import time

import numpy as np

import gpu_pass
import raster
from gfx import Gfx, rgb
from gpu_pass import COLOR, COLUMNS, UV0, UV1, perspective  # noqa: F401 (for programs)
from hostlink import FRAMES


class Missing(NotImplementedError):
    """Something that this, or the FPGA, does not have, asked of a strict Device."""


# ---- what there is -----------------------------------------------------------------
NATIVE, PC, APPROXIMATE, MISSING = ANSWERS = ("native", "pc", "approximate", "missing")

Feature = collections.namedtuple("Feature", "answer spec text needs", defaults=(None,))
Feature.__doc__ = """`answer`: one of ANSWERS. `spec`: its number in docs/gpu-spec.md. `text`: what is done. `needs`: the capability (raster.CAPABILITIES) that a design
must have for it; it is missing in one without."""

FEATURES = {
    "topology.triangles": Feature(NATIVE, "GEO-02", "lists, strips, fans; convex polygons and quads as fans"),
    "topology.lines": Feature(PC, "GEO-06", "drawn as thin rectangles; of any width"),
    "topology.points": Feature(PC, "GEO-06", "drawn as squares, or as sprites"),
    "fill.lines": Feature(PC, "GEO-06", "the edges of the polygons, drawn as lines"),
    "index.any": Feature(PC, "GEO-09", "indices of any size: the PC looks the vertices up"),
    "vertex.program": Feature(PC, "GEO-21", "a Python function over all the vertices of a draw"),
    "cull": Feature(PC, "GEO-14", "what is turned away is not sent"),
    "shade.flat": Feature(PC, "SHD-03", "each corner is sent with the first one's colour"),
    "depth.compare": Feature(NATIVE, "DEP-04", "all eight", "depth_state"),
    "depth.bias": Feature(PC, "DEP-08", "added to each corner's depth"),
    "depth.bias_slope": Feature(PC, "DEP-12", "worked out for each polygon"),
    "depth.only": Feature(NATIVE, "TGT-13", "no colour is written", "depth_state"),
    "alpha_test": Feature(NATIVE, "BLD-01", "all eight compare functions", "alpha_test"),
    "blend": Feature(NATIVE, "BLD-05", "exactly one of the FPGA's modes", "blend_modes"),
    "blend.near": Feature(APPROXIMATE, "BLD-11", "the mode that comes nearest"),
    "blend.other": Feature(MISSING, "BLD-11", "no mode comes near: not drawn"),
    "color_write.part": Feature(MISSING, "TGT-14", "all of red, green and blue are written"),
    "stencil": Feature(MISSING, "BLD-03", "drawn without it if it lets everything pass, else not drawn"),
    "logic_op": Feature(MISSING, "TGT-17", "drawn without it"),
    "multisample": Feature(MISSING, "TGT-19", "drawn without it"),
    "textures.two": Feature(NATIVE, "TEX-02", "two on a pixel", "two_textures"),
    "textures.more": Feature(MISSING, "TEX-33", "only the first two are drawn"),
    "texture_combine": Feature(NATIVE, "TEX-35", "as the FPGA has it", "two_textures"),
    "texture_combine.mix": Feature(NATIVE, "TEX-37", "by the vertices' alpha or the second texture's", "texture_mix"),
    "color_combine": Feature(NATIVE, "TEX-26", "as the FPGA has it", "color_combine"),
    "color_combine.replace": Feature(PC, "TEX-24", "the colour is sent as white"),
    "combine.other": Feature(MISSING, "TEX-26", "\"modulate\" in its place"),
    "fog.depth": Feature(NATIVE, "FOG-01", "from a table of 64 amounts"),
    "fog.vertex": Feature(MISSING, "FOG-05", "drawn without fog"),
    "texture.rgb": Feature(NATIVE, "TEX-06", "5, 6 and 5 bits"),
    "texture.cutout": Feature(NATIVE, "TEX-07", "5 bits a colour, alpha 0 or 1"),
    "texture.alpha": Feature(APPROXIMATE, "TEX-08", "4 bits a colour and 4 of alpha"),
    "texture.grey": Feature(PC, "TEX-09", "kept as a colour: 16 bits a texel, not 8"),
    "texture.size": Feature(APPROXIMATE, "TEX-05", "sides that are not powers of two: resized"),
    "texture.large": Feature(APPROXIMATE, "TEX-04", "more than 256 texels: made smaller"),
    "texture.other": Feature(MISSING, "TEX-32", "cube maps, 3D textures, compressed ones: none"),
    "sampler.mip_auto": Feature(PC, "TEX-19", "trilinear only on surfaces where the level changes: a pixel less without"),
    "sampler.filters": Feature(APPROXIMATE, "TEX-17", "one filter for enlarging and reducing: that for enlarging"),
    "sampler.mirror": Feature(APPROXIMATE, "TEX-13", "repeats and does not mirror"),
    "sampler.border": Feature(APPROXIMATE, "TEX-14", "the edge's colour goes on"),
    "sampler.anisotropy": Feature(APPROXIMATE, "TEX-22", "one sample, from a sharper mip level the more obliquely a surface is seen"),
    "sampler.lod_range": Feature(APPROXIMATE, "TEX-21", "all levels are used"),
    "target.texture": Feature(NATIVE, "TGT-08", "drawing into a texture of 565 colours"),
    "target.alpha": Feature(MISSING, "TGT-09", "a texture that is drawn into has no alpha"),
}

Note = collections.namedtuple("Note", "feature answer")

TOPOLOGIES = ("triangle_list", "triangle_strip", "triangle_fan", "convex_polygons", "quad_list", "line_list", "line_strip", "point_list")
COMPARES = raster.DEPTH_FUNCS
STENCIL_OPS = ("keep", "zero", "replace", "increment", "decrement", "increment_wrap", "decrement_wrap", "invert")
WRAPS = ("repeat", "clamp", "mirror", "border")
OTHER_COMBINES = ("subtract", "interpolate", "dot3", "modulate4x", "blend_constant")       # known, and not there


def one_of(value, names, what):
    if value not in names:
        raise ValueError(f"{what} is one of {', '.join(map(str, names))}, not {value!r}")


# ---- blending ----------------------------------------------------------------------
Blend = collections.namedtuple("Blend", "source destination op", defaults=("add",))
Blend.__doc__ = """The new pixel times `source`, and what is there times `destination`, put together by `op`. (A separate
blend for alpha needs no saying: the picture has no alpha, and what is there counts as opaque.)"""

BLENDS = {"alpha": Blend("src_alpha", "one_minus_src_alpha"), "add": Blend("src_alpha", "one"), "add_all": Blend("one", "one"),
          "multiply": Blend("dst_color", "zero"), "premultiplied": Blend("one", "one_minus_src_alpha")}

_FACTORS = {"zero": lambda s, d, a: 0 * s, "one": lambda s, d, a: 0 * s + 1, "src_color": lambda s, d, a: s, "one_minus_src_color": lambda s, d, a: 1 - s,
            "dst_color": lambda s, d, a: d, "one_minus_dst_color": lambda s, d, a: 1 - d, "src_alpha": lambda s, d, a: a,
            "one_minus_src_alpha": lambda s, d, a: 1 - a, "dst_alpha": lambda s, d, a: 0 * s + 1, "one_minus_dst_alpha": lambda s, d, a: 0 * s,
            "src_alpha_saturate": lambda s, d, a: 0 * s}
BLEND_FACTORS = tuple(_FACTORS)
_OPS = {"add": lambda s, d: s + d, "subtract": lambda s, d: s - d, "reverse_subtract": lambda s, d: d - s}
BLEND_OPS = (*_OPS, "min", "max")

# What the FPGA can do with a pixel's colour s and alpha a and what is there, d; the quickest first. "add_all" is its
# additive mode with the alphas left out, and "keep" writes the depth alone.
_MODES = {"off": lambda s, d, a: s, "keep": lambda s, d, a: d, "over": lambda s, d, a: a * s + (1 - a) * d, "add": lambda s, d, a: a * s + d,
          "add_all": lambda s, d, a: s + d, "multiply": lambda s, d, a: s * d, "premultiplied": lambda s, d, a: s + (1 - a) * d}
_SDA = np.array(list(itertools.product(np.linspace(0, 1, 6), repeat=3))).T
NEAR_ENOUGH = 0.18       # the mean difference, over all s, d and a, up to which another mode is taken


def blend_mode(blend, alpha_counts=False):
    """The FPGA's mode that comes nearest to a Blend, and by how much it is out in the mean: 0 is exact. `alpha_counts`: the alpha is needed for the
    alpha test too, and cannot be left out."""
    s, d, a = _SDA
    if blend.op in ("min", "max"):
        wanted = getattr(np, blend.op + "imum")(s, d)
    else:
        wanted = _OPS[blend.op](s * _FACTORS[blend.source](s, d, a), d * _FACTORS[blend.destination](s, d, a))
    wanted = np.clip(wanted, 0, 1)
    out = {name: float(np.abs(np.clip(mode(s, d, a), 0, 1) - wanted).mean()) for name, mode in _MODES.items() if not (alpha_counts and name == "add_all")}
    out = {name: round(error, 9) for name, error in out.items() if name not in ("off", "keep") or error < 1e-9}       # (these two exactly or not at all)
    best = min(out, key=out.get)
    return best, out[best]


# ---- samplers and textures ---------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class Sampler:
    """How a texture is read. `min`, `mag`: "linear" or "nearest". `mip`: "linear" (trilinear filtering), "nearest", "none", or "auto": linear only on
    surfaces where it shows, which is quicker. `lod_bias`: levels, above 0 is smoother. `anisotropy`: above 1, surfaces that are seen obliquely are sharper, by at most log2 of it."""
    min: str = "linear"
    mag: str = "linear"
    mip: str = "linear"
    wrap_u: str = "repeat"
    wrap_v: str = "repeat"
    lod_bias: float = 0.0
    lod_min: float = 0.0
    lod_max: float = None
    anisotropy: int = 1

    def __post_init__(self):
        one_of(self.min, ("linear", "nearest"), "min")
        one_of(self.mag, ("linear", "nearest"), "mag")
        one_of(self.mip, ("linear", "nearest", "none", "auto"), "mip")
        one_of(self.wrap_u, WRAPS, "wrap_u")
        one_of(self.wrap_v, WRAPS, "wrap_v")
        # Worked out once: `clamps`, whether u and v stop at the edges; `needs`, the FEATURES it takes.
        wraps = self.wrap_u, self.wrap_v
        object.__setattr__(self, "clamps", tuple(wrap in ("clamp", "border") for wrap in wraps))
        object.__setattr__(self, "needs", tuple(name for name, asked in (("sampler.filters", self.min != self.mag), ("sampler.mirror", "mirror" in wraps),
                                         ("sampler.border", "border" in wraps), ("sampler.anisotropy", self.anisotropy > 1),
                                         ("sampler.lod_range", self.lod_min > 0 or self.lod_max is not None), ("sampler.mip_auto", self.mip == "auto")) if asked))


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


_places = {}


def _place(width, height):
    """The other way round: where in the memory each texel of the picture is."""
    if (width, height) not in _places:
        _places[width, height] = np.argsort(_order(width, height))
    return _places[width, height]


def pack(picture, format="rgb565"):
    """An array of colours with alpha, 0 to 1 in its last dimension, as words of one of raster.TEX_FORMATS."""
    bits = raster.TEXEL_BITS[format]
    word = np.zeros(picture.shape[:2], np.int64)
    for part, n in zip((3, 0, 1, 2), bits):
        value = picture[..., part] >= 0.5 if n == 1 else np.rint(picture[..., part] * ((1 << n) - 1))
        word = word << n | value.astype(np.int64)
    return word


def image_words(picture, levels=True, format="rgb565"):
    """What raster.texture_words does, for an array of height x width x 4 with
    colours and alpha from 0 to 1: a few hundred times as fast. The mip levels are worked out
    from the picture's own colours, before they are cut to 16 bits."""
    out = []
    while True:
        height, width = picture.shape[:2]
        out.append(pack(picture, format).ravel()[_order(width, height)])
        if not levels or (width, height) == (1, 1):
            return np.concatenate(out)
        parts = [picture]
        if height > 1:
            parts = [parts[0][::2], parts[0][1::2]]
        if width > 1:
            parts = [part[:, at::2] for part in parts for at in (0, 1)]
        cover = sum(part[..., 3:] for part in parts)
        weighted = sum(part[..., :3] * part[..., 3:] for part in parts) / np.where(cover, cover, 1)
        plain = sum(part[..., :3] for part in parts) / len(parts)
        picture = np.concatenate([np.where(cover, weighted, plain), cover / len(parts)], axis=2)


def size_for(side):
    """The power of two that a texture of `side` texels is resized to: the
    nearest one by ratio, 256 at most."""
    return min(256, 1 << max(0, round(float(np.log2(side)))))


def with_alpha(picture):
    """A picture, height x width (grey) or x 1 to 4 (grey, grey and alpha, colour, colour and alpha), bytes or fractions, as fractions x 4."""
    picture = np.asarray(picture)
    picture = picture / 255.0 if picture.dtype == np.uint8 else picture.astype(float)
    if picture.ndim == 2:
        picture = picture[..., None]
    if picture.ndim != 3 or not 1 <= picture.shape[2] <= 4:
        raise ValueError("a picture is height x width, or that x 1 to 4")
    if picture.shape[2] <= 2:
        picture = np.concatenate([np.repeat(picture[..., :1], 3, axis=2), picture[..., 1:]], axis=2)
    return picture if picture.shape[2] == 4 else np.concatenate([picture, np.ones((*picture.shape[:2], 1))], axis=2)


class Texture:
    """What Device.create_texture returns. `native`: the raster.Texture. `size`: as it was asked for, width and height."""

    def __init__(self, device, native, size, picture, notes):
        self.device, self.native, self.size, self.picture, self.notes = device, native, size, picture, notes
        self._words = None

    def write(self, picture, x=0, y=0):
        """Put a picture over part of the texture, or all of it; its mip levels follow. Only what changes is sent. Between passes: a pass
        draws when it ends."""
        self.device._between_passes("a texture is written")
        picture = with_alpha(picture)
        height, width = picture.shape[:2]
        if self.picture is None:
            raise ValueError("a texture made to be drawn into has no picture on the PC")
        if (width, height) == self.size and self.size != raster.sides(self.native.size):
            picture = _resized(picture, raster.sides(self.native.size))
            height, width = picture.shape[:2]
        elif self.size != raster.sides(self.native.size):
            raise ValueError("a texture that was resized can only be written as a whole")
        if x < 0 or y < 0 or y + height > self.picture.shape[0] or x + width > self.picture.shape[1]:
            raise ValueError("the picture reaches beyond the texture")
        self.picture[y:y + height, x:x + width] = picture
        self._upload()

    def write_texels(self, x, y, colors):
        """Other colours for single texels: `x` and `y` say where, `colors` (red, green, blue, 0 to 1) are a row for each. For many small parts of a
        texture at once, which are then sent once: light maps. Not for one with mip levels, or one that was resized. Between passes."""
        self.device._between_passes("a texture is written")
        if self.picture is None or self.native.levels or self.size != raster.sides(self.native.size):
            raise ValueError("texels can be written in a texture that was made from a picture, without mip levels, and not resized")
        x, y, colors = np.asarray(x), np.asarray(y), np.asarray(colors, float)
        width, height = self.size
        if len(x) and (x.min() < 0 or y.min() < 0 or x.max() >= width or y.max() >= height):
            raise ValueError("the texels reach beyond the texture")
        self.picture[y, x, :colors.shape[1]] = colors
        places = _place(width, height)[y * width + x]
        words, old = pack(self.picture[y, x][None], self.native.format)[0], self._words.reshape(-1)
        changed = np.unique(places[old[places] != words] // 64)
        old[places] = words
        self._write_blocks(changed)

    def _upload(self):
        words = image_words(self.picture, self.native.levels, self.native.format)
        blocks = np.append(words, np.zeros(-len(words) % 64, int)).reshape(-1, 64)
        changed = np.arange(len(blocks)) if self._words is None else np.flatnonzero((blocks != self._words).any(axis=1))
        self._words, self._length = blocks, len(words)
        self._write_blocks(changed)

    def _write_blocks(self, changed):
        words = self._words.reshape(-1)
        for run in np.split(changed, np.flatnonzero(np.diff(changed) != 1) + 1):
            if len(run):
                first, last = int(run[0]) * 64, min(int(run[-1] + 1) * 64, self._length)
                self.device.link.mem_write(self.native.base + first, words[first:last].tolist())
        if len(changed):
            self.device.raster.textures_changed()


def _resized(picture, size):
    from PIL import Image
    image = Image.fromarray(np.rint(np.clip(picture, 0, 1) * 255).astype(np.uint8), "RGBA").resize(size, Image.LANCZOS)
    return np.asarray(image) / 255.0


# ---- buffers -----------------------------------------------------------------------
class Buffer:
    """What Device.create_buffer returns: named columns, or indices. It is kept on the PC, which does the vertices' work; the interface does not say so, and the day the FPGA can use it
    there it can go to the board."""

    def __init__(self, data):
        self.restart = None
        if isinstance(data, Buffer):
            data = data.fields
        if not hasattr(data, "keys") and np.asarray(data).dtype.names is None:
            data = np.asarray(data)
            if data.ndim != 1 or data.dtype.kind not in "iu":
                raise ValueError("a buffer is a dictionary of arrays or an array with named fields, for vertices; or a flat array of whole numbers, for indices")
            self.fields, self.indices, self.count = None, data.astype(np.int64), len(data)
            self.restart = np.iinfo(data.dtype).max if data.dtype.kind == "u" else -1
            return
        names = list(data.keys()) if hasattr(data, "keys") else data.dtype.names
        self.fields, self.indices = {name: self._column(np.asarray(data[name])) for name in names}, None
        lengths = {len(column) for column in self.fields.values()}
        if len(lengths) != 1:
            raise ValueError("all columns of a vertex buffer are as long")
        self.count = lengths.pop()

    @staticmethod
    def _column(values):
        """As fractions: whole numbers without sign count from 0 to 1, as colours in bytes do."""
        values = values / np.iinfo(values.dtype).max if values.dtype.kind == "u" else values.astype(float)
        return values[:, None] if values.ndim == 1 else values

    def write(self, data, first=0):
        """Other values from element `first` on. Between passes, as Texture.write."""
        new = Buffer(data)
        if first < 0 or first + new.count > self.count:
            raise ValueError("beyond the buffer's end")
        if self.indices is not None:
            self.indices[first:first + new.count] = new.indices
        else:
            for name, column in new.fields.items():
                self.fields[name][first:first + new.count] = column


# ---- pipelines ---------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class Stencil:
    compare: str = "always"
    reference: int = 0
    mask: int = 255
    fail: str = "keep"
    depth_fail: str = "keep"
    passed: str = "keep"

    def __post_init__(self):
        one_of(self.compare, COMPARES, "a stencil compare function")
        for op in (self.fail, self.depth_fail, self.passed):
            one_of(op, STENCIL_OPS, "a stencil operation")


@dataclasses.dataclass(frozen=True)
class PipelineDesc:
    """Everything about how something is drawn that is known beforehand.

    vertex: None, or the vertex stage: a function of (fields, uniforms), the buffer's columns with a row for each vertex and what
        set_uniforms() was given. It returns {"position": x y z w} and, if there are, "color", "uv0", "uv1". None: position times
        `transform`, colour times `color`, and u and v times `uv0_transform`, `uv1_transform` (2 rows x 3)
    attributes: which of the buffer's columns is which: {"position": "place"}; what is not named has its own name
    front_face: "ccw" or "cw", as seen on the screen. cull: "none", "back", "front"
    depth_compare: None: no depth test, and no depth is written
    depth_bias: in steps of the 65536 that the depth has; depth_bias_slope: times the polygon's change of depth a pixel
    blend: None, a Blend, or one of BLENDS. color_write: "rgb", part of it, or "" for the depth alone
    alpha_test: None, or a compare function and a number: ("gequal", 0.5)
    texture_combine: how texture 1 joins texture 0; color_combine: how the vertices' colour joins the two (raster.Raster.texture2, color_combine)
    texture_alpha, vertex_alpha: whether these are part of the pixel's alpha. texture_alpha None: except for "decal"
    fog: None, "depth" (Pass.set_fog) or "vertex\""""
    topology: str = "triangle_list"
    vertex: object = None
    attributes: tuple = ()
    cull: str = "none"
    front_face: str = "ccw"
    fill: str = "solid"
    line_width: float = 1.0
    point_size: float = 1.0
    shade: str = "smooth"
    perspective_color: bool = True
    depth_compare: str = None
    depth_write: bool = True
    depth_bias: float = 0.0
    depth_bias_slope: float = 0.0
    blend: object = None
    color_write: str = "rgb"
    alpha_test: tuple = None
    stencil: Stencil = None
    texture_combine: str = "modulate"
    color_combine: str = "modulate"
    texture_alpha: bool = None
    vertex_alpha: bool = True
    fog: str = None
    dither: bool = True
    logic_op: str = None
    samples: int = 1

    def __post_init__(self):
        one_of(self.topology, TOPOLOGIES, "a topology")
        one_of(self.cull, ("none", "back", "front"), "cull")
        one_of(self.front_face, ("ccw", "cw"), "front_face")
        one_of(self.fill, ("solid", "lines"), "fill")
        one_of(self.shade, ("smooth", "flat"), "shade")
        one_of(self.depth_compare, (None, *COMPARES), "depth_compare")
        one_of(self.fog, (None, "depth", "vertex"), "fog")
        one_of(self.texture_combine, (*raster.TEXTURE_COMBINES, *OTHER_COMBINES), "texture_combine")
        one_of(self.color_combine, (*raster.COLOR_COMBINES, "replace", *OTHER_COMBINES), "color_combine")
        if set(self.color_write) - set("rgba"):
            raise ValueError("color_write is made of r, g, b and a")
        if self.stencil is not None and not isinstance(self.stencil, Stencil):
            raise ValueError("stencil is None or a Stencil")
        if self.alpha_test is not None:
            one_of(self.alpha_test[0], COMPARES, "an alpha compare function")


Native = collections.namedtuple("Native", "depth_test depth_write depth_func depth_only blend alpha_test texture_combine color_combine texture_alpha vertex_alpha fog skip white")
Native.__doc__ = "What a pipeline is in the FPGA's terms. `skip`: nothing is drawn. `white`: colours are sent as white, their alpha as it is."


class Pipeline:
    """What Device.create_pipeline returns; it does not change. `desc`: as asked for. `notes`: what it needs (Note), with the answer to each."""

    def __init__(self, desc, answer):
        self.desc = desc
        lines, points = desc.topology.startswith("line"), desc.topology == "point_list"
        needs = ["topology.lines" if lines else "topology.points" if points else "topology.triangles"]
        needs += [name for name, asked in (
            ("fill.lines", desc.fill == "lines" and not lines and not points), ("vertex.program", desc.vertex is not None),
            ("cull", desc.cull != "none"), ("shade.flat", desc.shade == "flat"),
            ("depth.compare", desc.depth_compare not in (None, "less")), ("depth.bias", desc.depth_bias), ("depth.bias_slope", desc.depth_bias_slope),
            ("alpha_test", desc.alpha_test is not None), ("stencil", desc.stencil is not None), ("logic_op", desc.logic_op is not None),
            ("multisample", desc.samples > 1), ("fog.depth", desc.fog == "depth"), ("fog.vertex", desc.fog == "vertex")) if asked]

        blend = BLENDS[desc.blend] if isinstance(desc.blend, str) and desc.blend in BLENDS else desc.blend
        mode, self.blend_error = "off", 0.0
        if blend is not None:
            if not isinstance(blend, Blend):
                raise ValueError(f"blend is None, a Blend or one of {', '.join(BLENDS)}")
            one_of(blend.source, BLEND_FACTORS, "a blend factor")
            one_of(blend.destination, BLEND_FACTORS, "a blend factor")
            one_of(blend.op, BLEND_OPS, "a blend operation")
            mode, self.blend_error = blend_mode(blend, alpha_counts=desc.alpha_test is not None)
            needs.append("blend" if self.blend_error == 0 else "blend.near" if self.blend_error <= NEAR_ENOUGH else "blend.other")
        written = set(desc.color_write) & set("rgb")
        if not written or mode == "keep":
            needs.append("depth.only")
        elif len(written) < 3:
            needs.append("color_write.part")
        combine, color = desc.texture_combine, desc.color_combine
        if combine in OTHER_COMBINES or color in OTHER_COMBINES:
            needs.append("combine.other")
        if combine.startswith("mix"):
            needs.append("texture_combine.mix")
        elif combine != "modulate" and combine not in OTHER_COMBINES:
            needs.append("texture_combine")
        if color == "replace":
            needs.append("color_combine.replace")
        elif color != "modulate" and color not in OTHER_COMBINES:
            needs.append("color_combine")
        self.notes = tuple(answer(name) for name in needs)
        answers = {note.feature: note.answer for note in self.notes}
        self.wants = tuple(note.feature for note in self.notes if note.answer in (APPROXIMATE, MISSING))

        all_alpha = mode == "add_all"
        reference = desc.alpha_test and min(max(round(255 * desc.alpha_test[1]), 0), 255)
        self.native = Native(
            depth_test=desc.depth_compare is not None, depth_write=desc.depth_compare is not None and desc.depth_write,
            depth_func=desc.depth_compare or "always", depth_only=not written or mode == "keep",
            blend={"off": None, "keep": None, "add_all": "add"}.get(mode, mode),
            alpha_test=(desc.alpha_test[0], reference) if desc.alpha_test else ("always", 0),
            texture_combine="modulate" if combine in OTHER_COMBINES else combine,
            color_combine="modulate" if color in ("replace", *OTHER_COMBINES) else color,
            texture_alpha=False if all_alpha else desc.texture_alpha, vertex_alpha=desc.vertex_alpha and not all_alpha,
            fog=desc.fog == "depth", white=color == "replace",
            skip=answers.get("blend.other") is not None or desc.stencil is not None and desc.stencil.compare != "always")
        self.all_alpha = all_alpha


# ---- passes ------------------------------------------------------------------------
State = collections.namedtuple("State", "pipeline textures samplers vertices indices uniforms viewport scissor fog")
Draw = collections.namedtuple("Draw", "state firsts counts base indexed groups")

Stats = collections.namedtuple("Stats", "calls polygons drawn clipped culled triangles vertices words prepare send")
Stats.__doc__ = """What a pass did. `calls` and `polygons`: given to it.
`drawn`: the polygons of them that were in view and not culled, and `clipped`: those that
reached beyond it. `triangles` and `vertices`: sent. `words`: 16-bit words of
vertices and indices sent. `prepare` and `send`: seconds."""

DEFAULT_SAMPLER = Sampler()


class Pass:
    """What Device.begin_pass returns. set_...() is for the draw calls after it; a draw call only notes what is to be drawn, and end() works it all out and sends it.
    What is given to it must stay as it is until then."""

    def __init__(self, device, width, height):
        self.device, self.width, self.height = device, width, height
        self.state = State(None, (None, None), (DEFAULT_SAMPLER, DEFAULT_SAMPLER), None, None, {}, (0, 0, width, height, 0.0, 1.0), None, None)
        self.draws, self.skipped, self.open = [], 0, True

    def _set(self, **what):
        self.state = self.state._replace(**what)

    def set_pipeline(self, pipeline):
        self._set(pipeline=pipeline)

    def set_texture(self, unit, texture, sampler=None):
        """The texture for unit 0 or 1 and how it is read; None: that unit is off."""
        if unit > 1:
            if texture is not None:
                self.device._note("textures.more", 1)
            return
        textures, samplers = list(self.state.textures), list(self.state.samplers)
        textures[unit], samplers[unit] = texture, sampler or DEFAULT_SAMPLER
        for name in self.device._sampler_wants(samplers[unit]):
            self.device._note(name, 0)
        self._set(textures=tuple(textures), samplers=tuple(samplers))

    def set_vertex_buffer(self, buffer):
        self._set(vertices=buffer)

    def set_index_buffer(self, buffer):
        self._set(indices=buffer)

    def set_uniforms(self, **values):
        """Values for the vertex stage; those not named stay. The one there is if a pipeline has none of its own takes `transform` (4x4), `color` (red, green, blue, alpha), and
        `uv0_transform`, `uv1_transform`."""
        self._set(uniforms={**self.state.uniforms, **{name: np.asarray(value, float) for name, value in values.items()}})

    def set_viewport(self, x, y, width, height, near=0.0, far=1.0):
        """Where the picture goes, in pixels from the upper left, and the range of depth it takes."""
        self._set(viewport=(x, y, width, height, near, far))

    def set_scissor(self, x=None, y=0, width=0, height=0):
        """Draw only in this rectangle; without arguments: everywhere."""
        self._set(scissor=None if x is None else (x, y, width, height))

    def set_fog(self, color, amount):
        """For pipelines with fog="depth". `amount`: a function of the depth, 0 to 1, to how much fog there is, 0 to 1 (fog_by_distance makes one)."""
        self._set(fog=(tuple(color), amount))

    def draw(self, first, count):
        self.multi_draw([first], [count])

    def draw_indexed(self, first, count, base_vertex=0):
        """Vertices `base_vertex` + index, for `count` indices from `first` on. The highest number that the indices' type has (without sign; else -1)
        starts a strip or a fan anew."""
        indices, topology = self.state.indices, self.state.pipeline.desc.topology
        if indices is None or indices.indices is None:
            raise ValueError("draw_indexed() without an index buffer")
        if first < 0 or first + count > indices.count:
            raise ValueError("beyond the index buffer's end")
        firsts, counts = [first], [count]
        if topology in ("triangle_strip", "triangle_fan", "line_strip", "convex_polygons"):
            cuts = first + np.flatnonzero(indices.indices[first:first + count] == indices.restart)
            begins = np.append(first, cuts + 1)
            firsts, counts = begins, np.append(cuts, first + count) - begins
        self._add(firsts, counts, base_vertex, True, None)

    def multi_draw(self, firsts, counts, groups=None):
        """Many draws in one, each `counts` vertices from `firsts` on; with "convex_polygons" each is a polygon.
        `groups`: a number for each, the same for those that are parts of one flat surface with one texture. They
        then get the same filter (Sampler mip="auto"), so that no seam shows between them. Without it every polygon is a surface."""
        self._add(firsts, counts, 0, False, groups)

    def _add(self, firsts, counts, base, indexed, groups):
        if not self.open:
            raise ValueError("the pass has ended")
        state, firsts, counts = self.state, np.asarray(firsts, int), np.asarray(counts, int)
        if state.pipeline is None or state.vertices is None or state.vertices.fields is None:
            raise ValueError("a draw needs a pipeline and a vertex buffer")
        if not len(firsts):
            return
        if not indexed and (firsts.min() < 0 or counts.min() < 0 or (firsts + counts).max() > state.vertices.count):
            raise ValueError("beyond the vertex buffer's end")
        self.draws.append(Draw(state, firsts, counts, base, indexed, groups))

    def end(self):
        """Work out and send everything. Returns the Stats."""
        self.open, self.device.open_pass = False, None
        started = time.perf_counter()
        work = self._prepare([draw for draw in self.draws])
        prepared = time.perf_counter()
        triangles, vertices, words = self._send(*work[1:]) if work[1] is not None else (0, 0, 0)
        return Stats(len(self.draws), *work[0], triangles, vertices, words, prepared - started, time.perf_counter() - prepared)

    # -- from draw calls to words
    def _vertices(self, draws, numbers):
        """The polygons of draws that differ in their textures only: their rows, how many corners each has, their draws' numbers and their groups."""
        state, desc = draws[0].state, draws[0].state.pipeline.desc
        firsts, counts = np.concatenate([draw.firsts for draw in draws]), np.concatenate([draw.counts for draw in draws])
        draw_of = np.repeat(numbers, [len(draw.firsts) for draw in draws])
        groups = np.concatenate([np.full(len(draw.firsts), -1) if draw.groups is None else np.asarray(draw.groups, int) for draw in draws])
        rows, sizes, run = gpu_pass.assemble(desc.topology, firsts, counts)
        if draws[0].indexed:
            rows = state.indices.indices[rows] + np.repeat(np.concatenate([np.full(len(draw.firsts), draw.base) for draw in draws])[run], sizes)
            if len(rows) and (rows.min() < 0 or rows.max() >= state.vertices.count):
                raise ValueError("an index is beyond the vertex buffer's end")
        table = np.zeros((len(rows), COLUMNS))
        fields = {name: column[rows] for name, column in state.vertices.fields.items()}
        fields.update({name: fields[column] for name, column in desc.attributes})
        out = (desc.vertex or fixed_vertex_stage)(fields, state.uniforms)
        table[:, :4] = out["position"]
        for name, at in (("uv0", UV0), ("uv1", UV1)):
            if name in out:
                table[:, at:at + 2] = out[name][:, :2]
        table[:, COLOR:] = 1
        if "color" in out:
            table[:, COLOR:COLOR + out["color"].shape[1]] = out["color"]
        if state.pipeline.native.white:
            table[:, COLOR:COLOR + 3] = 1
        if desc.shade == "flat":
            starts = np.cumsum(sizes) - sizes
            table[:, COLOR:] = np.repeat(table[starts, COLOR:], sizes, axis=0)
        draw_of, groups = draw_of[run], groups[run]
        line = desc.topology.startswith("line")
        view = np.array([state.viewport[2:4]], float)
        if desc.topology == "point_list":
            table, left = gpu_pass.points_as_polygons(table, view.repeat(len(table), axis=0), desc.point_size, "uv0" not in out)
        elif line or desc.fill == "lines":
            of = np.arange(len(sizes))
            if not line:
                ends, of = gpu_pass.edges(sizes)
                table = table[ends]
            table, left = gpu_pass.lines_as_polygons(table, view.repeat(len(of), axis=0), desc.line_width)
            left = of[left]
        else:
            return table, sizes, draw_of, groups
        return table, np.full(len(left), 4), draw_of[left], groups[left]

    def _prepare(self, draws):
        """Everything up to the table of words: (polygons, drawn, clipped, culled), and what _send() takes."""
        parts, at = [], 0
        while at < len(draws):
            first, last = draws[at], at + 1
            same = lambda a, b: (a.state.pipeline is b.state.pipeline and a.state.vertices is b.state.vertices and a.state.indices is b.state.indices  # noqa: E731
                                 and a.state.uniforms is b.state.uniforms and a.state.viewport == b.state.viewport and a.indexed == b.indexed)
            while last < len(draws) and same(first, draws[last]):
                last += 1
            pipeline = first.state.pipeline
            part = self._vertices(draws[at:last], np.arange(at, last))
            for name in pipeline.wants:
                self.device._note(name, len(part[1]))
            for draw, polygons in zip(draws[at:last], np.bincount(part[2] - at, minlength=last - at).tolist()):
                names = [(*texture.notes, *self.device._sampler_wants(sampler)) for texture, sampler in zip(draw.state.textures, draw.state.samplers) if texture is not None]
                for name in {name for some in names for name in some} if any(names) else ():
                    self.device._note(name, polygons)
            parts.append((part, pipeline.native.skip))
            at = last
        polygons = sum(len(part[1]) for part, _skip in parts)
        parts = [part for part, skip in parts if not skip and len(part[1])]
        if not parts:
            return (polygons, 0, 0, 0), None
        corners, counts, draw_of, groups = (np.concatenate([part[n] for part in parts]) for n in range(4))
        groups = np.where(groups < 0, -1 - np.arange(len(groups)), groups)

        corners, counts, given, clipped = gpu_pass.in_view(corners, counts, np.arange(len(counts)), self._planes())
        draw_of, groups = draw_of[given], groups[given]
        points = self._on_screen(corners, counts, draws, draw_of)
        kept = self._not_culled(points, counts, draws, draw_of)
        culled = len(counts) - int(kept.sum())
        if culled:
            rows = np.repeat(kept, counts)
            corners, points, counts, draw_of, groups = corners[rows], points[rows], counts[kept], draw_of[kept], groups[kept]
        if not len(counts):
            return (polygons, 0, clipped, culled), None
        self._bias(points, counts, draws, draw_of)

        starts = np.cumsum(counts) - counts
        w = corners[:, 3]
        states = [draw.state for draw in draws]
        sizes = np.array([[side for texture in state.textures for side in (raster.sides(texture.native.size) if texture else (1, 1))] for state in states], float)
        clamps = np.array([[clamped for texture, sampler in zip(state.textures, state.samplers) for clamped in (sampler.clamps if texture else (True, True))] for state in states])
        texels = corners[:, UV0:COLOR] * np.repeat(sizes[draw_of], counts, axis=0)
        # Coordinates of a repeating texture moved by whole textures, so that the polygon's middle is near 0.
        middle = (np.minimum.reduceat(texels, starts) + np.maximum.reduceat(texels, starts)) / 2
        texels -= np.repeat(np.where(clamps[draw_of], 0, sizes[draw_of] * np.floor(middle / sizes[draw_of] + 0.5)), counts, axis=0)
        table = raster.vertex_table(points, w, texels[:, :2], texels[:, 2:], corners[:, COLOR:] * 255, starts)
        smooth, bias = self._filters(states, draw_of, groups, points, w, texels[:, :2], counts)
        # Within a draw, those with trilinear filtering last, and those with the same LOD bias together: each is changed as seldom as can be. Only
        # where the order does not matter.
        natives = [state.pipeline.native for state in states]
        free = np.array([n.depth_test and n.depth_write and n.depth_func == "less" and n.blend is None for n in natives])
        key = 1024 * draw_of + np.where(free[draw_of], 512 * smooth - bias, 0)
        if (np.diff(key) < 0).any():
            order = np.argsort(key, kind="stable")
            moved = np.cumsum(counts[order]) - counts[order]
            table = table[np.repeat(starts[order] - moved, counts[order]) + np.arange(len(table))]
            counts, draw_of, smooth, bias, starts = counts[order], draw_of[order], smooth[order], bias[order], moved
        return (polygons, len(counts), clipped, culled), states, table, counts, starts, draw_of, smooth, bias

    def _planes(self):
        # A little more than the view, so that what is cut off ends outside the picture.
        across, up = 1 + 8 / self.width, 1 + 8 / self.height
        return np.array([[0, 0, 1, 1], [1, 0, 0, across], [-1, 0, 0, across], [0, 1, 0, up], [0, -1, 0, up], [0, 0, -1, 1]], float)

    @staticmethod
    def _on_screen(corners, counts, draws, draw_of):
        """Pixels from the left and from the top, and the depth in steps."""
        views = np.array([draw.state.viewport for draw in draws], float)
        x, y, width, height, near, far = np.repeat(views[draw_of], counts, axis=0).T
        w = corners[:, 3]
        depth = near + (corners[:, 2] / w + 1) / 2 * (far - near)
        return np.stack([x + (corners[:, 0] / w + 1) * width / 2, y + (1 - corners[:, 1] / w) * height / 2, np.clip(depth, 0, 1) * 65535], axis=1)

    @staticmethod
    def _not_culled(points, counts, draws, draw_of):
        # 1: those that turn clockwise on the screen go; -1: the others.
        turns = np.array([0 if desc.cull == "none" or desc.fill == "lines" or desc.topology.startswith(("line", "point"))
                          else 1 if (desc.cull == "back") == (desc.front_face == "ccw") else -1 for desc in (draw.state.pipeline.desc for draw in draws)])[draw_of]
        if not turns.any():
            return np.ones(len(counts), bool)
        after, starts = gpu_pass.nexts(counts)
        return gpu_pass.areas(points, after, starts) * turns <= 0

    @staticmethod
    def _bias(points, counts, draws, draw_of):
        """The depth bias, into `points`."""
        biases = np.array([(draw.state.pipeline.desc.depth_bias, draw.state.pipeline.desc.depth_bias_slope) for draw in draws], float)[draw_of]
        if biases.any():
            bias = biases[:, 0] + biases[:, 1] * gpu_pass.depth_slopes(points, counts)
            points[:, 2] = np.clip(points[:, 2] + np.repeat(bias, counts), 0, 65535)

    @staticmethod
    def _filters(states, draw_of, groups, points, w, texels, counts):
        """For each polygon, whether it is drawn with trilinear filtering, and how much is added to the LOD because it is seen obliquely, in
        parts of a level (gpu_pass.BIAS_STEPS). All polygons of a surface get the same, or there would be a seam."""
        wants = [state.samplers[0].mip if state.textures[0] is not None and state.textures[0].native.levels else "none" for state in states]
        smooth = np.array([mip in ("linear", "auto") for mip in wants])[draw_of]
        asks = np.array([mip == "auto" for mip in wants])[draw_of]
        most = np.log2([state.samplers[0].anisotropy if mip != "none" else 1 for state, mip in zip(states, wants)])[draw_of]
        bias = np.zeros(len(counts), int)
        if not asks.any() and not most.any():
            return smooth, bias
        _numbers, which = np.unique(groups, return_inverse=True)
        if most.any():
            after, starts = gpu_pass.nexts(counts)
            size = np.abs(gpu_pass.areas(points, after, starts)) + 1e-3
            mean = np.bincount(which, gpu_pass.squeezes(points, w, texels, counts) * size) / np.bincount(which, size)
            bias = -np.rint(np.minimum(gpu_pass.SHARPER * mean[which], most) * gpu_pass.BIAS_STEPS).astype(int)
        given = np.array([state.samplers[0].lod_bias for state in states])[draw_of]
        low, high = (lod + given for lod in gpu_pass.lod_range(points, w, texels, counts))
        lowest, highest = np.full(which.max() + 1, np.inf), np.full(which.max() + 1, -np.inf)
        np.minimum.at(lowest, which, low)
        np.maximum.at(highest, which, high)
        bias[highest[which] <= 0] = 0                             # already from the largest level all over
        if not asks.any():
            return smooth, bias
        lowest, highest = (np.bincount(which, bias, len(lod)) / np.bincount(which, minlength=len(lod)) / gpu_pass.BIAS_STEPS + lod for lod in (lowest, highest))
        return smooth & (~asks | gpu_pass.level_changes(lowest, highest)[which]), bias

    # -- to the FPGA
    def _send(self, states, table, counts, starts, draw_of, smooth, bias):
        triangles = words = 0
        changes = np.flatnonzero((np.diff(draw_of) != 0) | (np.diff(smooth) != 0) | (np.diff(bias) != 0)) + 1
        before = None
        for first, last in zip([0, *changes.tolist()], [*changes.tolist(), len(counts)]):
            state = states[draw_of[first]]
            begin, end = int(starts[first]), int(starts[last - 1] + counts[last - 1])
            rows = table[begin:end]
            textured, two = state.textures[0] is not None, state.textures[1] is not None
            if two and not textured:
                raise ValueError("texture 1 without texture 0")
            # The colour and alpha of all of them, if they have but one, go into registers.
            one = bool((rows[:, 3:5] == rows[0, 3:5]).all())
            red_green, alpha_blue = int(rows[0, 3]), int(rows[0, 4])
            faded = not one and bool((rows[:, 4] >> 8 != 255).any())
            self.device._apply(state, bool(smooth[first]), int(bias[first]) / gpu_pass.BIAS_STEPS, alpha_blue >> 8 if one else 255, self.width, self.height, state is before)
            before = state
            triangles += self.device.raster.draw_polygons(
                rows, counts[first:last], not one, textured, two, faded, rgb(red_green >> 8, red_green & 255, alpha_blue & 255))
            words += (end - begin) * (1 + 3 + 2 * (not one) + 6 * textured + 4 * two)
        return triangles, len(table), words


def fixed_vertex_stage(fields, uniforms):
    """The vertex stage of a pipeline that has none of its own."""
    places = fields["position"]
    matrix = uniforms.get("transform")
    if matrix is None:
        matrix = np.eye(4)
    n = places.shape[1]
    out = {"position": places @ matrix[:, :n].T + (matrix[:, 3] if n < 4 else 0)}
    tint = uniforms.get("color")
    if "color" in fields:
        colours = fields["color"] if fields["color"].shape[1] == 4 else np.hstack([fields["color"], np.ones((len(places), 1))])
        out["color"] = colours if tint is None else colours * np.append(tint, 1)[:4]
    elif tint is not None:
        out["color"] = np.broadcast_to(np.append(tint, 1)[:4], (len(places), 4))
    for name in ("uv0", "uv1"):
        if name in fields:
            matrix = uniforms.get(name + "_transform")
            out[name] = fields[name] if matrix is None else fields[name][:, :2] @ matrix[:, :2].T + matrix[:, 2]
    return out


def fog_by_distance(amount, near):
    """For Pass.set_fog with perspective(..., near): `amount` as a function of the distance, not of the depth."""
    return lambda depth: amount(near / max(1 - depth, 1e-6))


# ---- the device --------------------------------------------------------------------
LINE_MS = 800 / 25000                        # of the screen: 525 of them are a refresh. FRAMES counts at the start of the vertical sync;
REFRESH_MS = 525 * LINE_MS                   # the picture's first line comes 35 lines later, and its middle 240 after that.
TOP_MS, MIDDLE_MS = 35 * LINE_MS, 275 * LINE_MS

Presented = collections.namedtuple("Presented", "sent drawn ended counters refresh")
Presented.__doc__ = """When all was sent, when it was drawn, and when present() returned (time.perf_counter); the FPGA's counters since the last time; and when the refresh
begins that has the picture (or began): TOP_MS later its first line is sent to the monitor, MIDDLE_MS later the middle one."""


class Device:
    """The rasteriser at the other end of `link`. Pictures of `width` x `height` pixels, `pages` of them in the memory from word `base` on, in turn; the textures
    are behind them. `strict`: see Missing. `raster` and `gfx` are the libraries below, for what is not here."""

    def __init__(self, link, width=320, height=240, pages=1, base=0, strict=False, fmt=None):
        self.link, self.width, self.height, self.base, self.pages, self.strict = link, width, height, base, pages, strict
        self.page = 1 % pages                 # (what is on the screen may be the first)
        self._before = -1                     # FRAMES when the last picture was shown
        self._edge = None                     # a value of FRAMES, and when it began
        self._seen = None                     # the last value of FRAMES that was read, and when
        self.gfx = Gfx(link, base, width, height)
        self.raster = raster.Raster(link, base, width, height, fmt)
        self.has = raster.capabilities(link).has
        self.textures = raster.Textures(self.raster, base + pages * width * height)
        self.wanted = collections.Counter()
        self.open_pass, self._applied, self._wants = None, {}, {}

    # -- what there is
    def answer(self, feature):
        """The Note for one of FEATURES, on this design. Raises Missing if the device is strict and it is not to be had."""
        found = FEATURES[feature]
        note = Note(feature, MISSING if found.needs and found.needs not in self.has else found.answer)
        if self.strict and note.answer in (APPROXIMATE, MISSING):
            raise Missing(f"{feature}: {found.text} ({found.spec} of docs/gpu-spec.md)")
        return note

    def _note(self, feature, primitives):
        self.answer(feature)
        self.wanted[feature] += primitives

    def _sampler_wants(self, sampler):
        if sampler.needs not in self._wants:
            self._wants[sampler.needs] = tuple(name for name in sampler.needs if self.answer(name).answer in (APPROXIMATE, MISSING))
        return self._wants[sampler.needs]

    def report(self):
        """Lines of text: what was asked for and not to be had, the most used first."""
        return [f"{count:9,} primitives  {name} ({FEATURES[name].spec}), {self.answer(name).answer}: {FEATURES[name].text}"
                for name, count in self.wanted.most_common()]

    # -- resources
    def _between_passes(self, what):
        if self.open_pass is not None:
            raise ValueError(f"{what} between passes, not in one: a pass draws when it ends")

    def create_texture(self, picture=None, size=None, format="auto", mipmaps=True, unit=0):
        """A texture from a picture, as with_alpha() takes it; or without one, of `size` (width, height), to be drawn into. `format`: one of
        raster.TEX_FORMATS; "auto": what the picture's alpha needs. `unit`: which one it is mostly for, 0 or 1."""
        one_of(format, ("auto", *raster.TEX_FORMATS), "a format")
        if picture is None:
            if format not in ("auto", "rgb565"):
                self._note("target.alpha", 0)
            if max(size) > 256 or any(side & (side - 1) for side in size):
                raise ValueError("a texture to be drawn into has sides that are powers of two up to 256")
            return Texture(self, self.textures.room(tuple(size), mipmaps, second=bool(unit)), tuple(size), None, ())
        grey = np.ndim(picture) == 2 or np.shape(picture)[2] <= 2
        picture = with_alpha(picture)
        needs = ["texture.grey"] if grey else []
        alpha = picture[..., 3]
        if format == "auto":
            format = "rgb565" if (alpha == 1).all() else "argb1555" if np.isin(alpha, (0, 1)).all() else "argb4444"
        needs.append({"rgb565": "texture.rgb", "argb1555": "texture.cutout", "argb4444": "texture.alpha"}[format])
        height, width = picture.shape[:2]
        native_size = size_for(width), size_for(height)
        if native_size != (width, height):
            needs.append("texture.large" if max(width, height) > 256 else "texture.size")
            picture = _resized(picture, native_size)
        notes = tuple(note.feature for note in map(self.answer, needs) if note.answer in (APPROXIMATE, MISSING))
        for name in notes:
            self._note(name, 0)
        texture = Texture(self, self.textures.room(native_size, mipmaps, format, second=bool(unit)), (width, height), picture.copy(), notes)
        texture._upload()
        return texture

    def create_buffer(self, data):
        """Vertices: a dictionary of arrays with a row for each vertex, or one array with named fields. "position", "color", "uv0" and "uv1" are what the
        fixed vertex stage knows. Or indices: a flat array of whole numbers. The data are copied."""
        return Buffer(data)

    def create_pipeline(self, **desc):
        """A Pipeline: the arguments are PipelineDesc's."""
        if isinstance(desc.get("attributes"), dict):
            desc["attributes"] = tuple(desc["attributes"].items())
        pipeline = Pipeline(PipelineDesc(**desc), self.answer)
        for name in pipeline.wants:
            self._note(name, 0)
        return pipeline

    # -- drawing
    def begin_pass(self, target=None, clear_color=None, clear_depth=None):
        """Begin to draw into the page that is not shown, or into a Texture. `clear_color` (red, green, blue), `clear_depth` (0 to 1): None leaves what is there. The clearing
        is sent at once: the FPGA does it while the PC works out the pass. There is one depth buffer for all."""
        self._between_passes("a pass begins")
        if target is None:
            base, width, height = self.base + self.page * self.width * self.height, self.width, self.height
            self.raster.target(base, width, height)
        else:
            base, (width, height) = target.native.base, raster.sides(target.native.size)
            self.raster.target(target.native)
        self.gfx.target(base, width, height)
        if clear_color is not None:
            self.gfx.clear(rgb(*(round(255 * part) for part in clear_color[:3])))
            if target is not None:
                self.raster.textures_changed()
        if clear_depth is not None:
            self.raster.clear_depth(round(65535 * clear_depth))
        if (clear_color is not None or clear_depth is not None) and hasattr(self.link, "flush"):
            self.link.flush()
        # (Somebody may have used `raster` since the last pass.)
        self._applied = {name: value for name, value in self._applied.items() if name == "fog"}
        self.open_pass = Pass(self, width, height)
        return self.open_pass

    def make_mipmaps(self, texture):
        """The smaller levels of a texture that was drawn into."""
        self._between_passes("mip levels are made")
        self.raster.make_levels(texture.native)

    def present(self, began=None):
        """Show the page that was drawn, and go on to the next one. Returns, with Presented, when that is off the screen.

        `began` (time.perf_counter): when the frame was begun. One that is done before the next refresh of the screen begins waits for it, and then the next one begins: the least lag. One
        during which a refresh began does not wait, or it would be seen for two or three whole refreshes; that is what a third page is for. (How long it took does not matter: a
        frame of 16 ms that began a millisecond after a refresh is too late for the next one.)"""
        self._between_passes("a picture is shown")
        self.gfx.show(self.base + self.page * self.width * self.height)
        self.link.flush()
        sent = time.perf_counter()
        # The answer to a read comes when everything before it is done.
        names = raster.COUNTERS
        frame, *counted = self.link.read_many([FRAMES] + [raster.RAST_COUNTERS + 4 * n for n in range(len(names))])
        drawn = time.perf_counter()
        # At each start of a refresh the picture shown last gets on the screen. The next page of three is the one from before the last two: it is off the
        # screen once there has been a refresh since the last but one was shown.
        # Whether a refresh began during the frame, FRAMES says; when it began is only known to a millisecond, too little for a frame that just made it or
        # just missed it. After a pause (a frame begun long after the last look at FRAMES) that has to do.
        if began is None or self._edge is None:
            quick = True
        elif began - self._seen[1] < 0.002:
            quick = frame == self._seen[0]
        else:
            quick = drawn < self._refresh_after(began)
        until = frame if quick or self.pages < 3 else self._before
        now, asked = frame, drawn
        while (now <= until and self.pages > 1) or self._edge is None:
            before, last, now = asked, now, self.link.read(FRAMES)
            asked = time.perf_counter()
            if now == last + 1:                                                 # it began between these two answers
                self._edge = now, (before + asked) / 2
        self._before, self._seen = frame, (now, asked)
        refresh = self._edge[1] + (frame + 1 - self._edge[0]) * (REFRESH_MS / 1000)
        self.page = (self.page + 1) % self.pages
        self.raster.clear_stats()
        return Presented(sent, drawn, time.perf_counter(), dict(zip(names, counted)), refresh)

    def _refresh_after(self, moment):
        """When the first refresh after `moment` begins."""
        period = REFRESH_MS / 1000
        return self._edge[1] + math.ceil((moment - self._edge[1]) / period) * period

    def _changed(self, name, value):
        if self._applied.get(name) == value:
            return False
        self._applied[name] = value
        return True

    def _apply(self, state, smooth, bias, alpha, width, height, again=False):
        """The FPGA's registers as a draw wants them. (The library sends only what changes.) `again`: more of the draw before, with the same textures."""
        r, pipeline, native = self.raster, state.pipeline, state.pipeline.native
        (first, second), (sampler, sampler2) = state.textures, state.samplers
        if first is not None:
            if not again:
                r.texture(first.native._replace(levels=first.native.levels and sampler.mip != "none"), filter=sampler.mag == "linear", clamp=sampler.clamps)
            r.trilinear(smooth)
            if second is not None and not again:
                r.texture2(second.native._replace(levels=second.native.levels and sampler2.mip != "none"), filter=sampler2.mag == "linear",
                           combine=native.texture_combine, clamp=sampler2.clamps, trilinear=sampler2.mip in ("linear", "auto"))
            if self._changed("bias", (sampler.lod_bias + bias, sampler2.lod_bias)):
                r.mip(True, bias=sampler.lod_bias + bias, bias2=sampler2.lod_bias)
        if self._changed("pipeline", pipeline):
            r.depth(native.depth_test, native.depth_write, native.depth_func, only=native.depth_only)
            r.alpha_test(*native.alpha_test)
            r.color_combine(native.color_combine, native.texture_alpha, native.vertex_alpha)
            r.dither(pipeline.desc.dither)
            if self._changed("perspective_color", pipeline.desc.perspective_color):
                r.perspective_color(pipeline.desc.perspective_color)
        alpha = 255 if pipeline.all_alpha else alpha
        if self._changed("blend", (native.blend, alpha)):
            r.blend(native.blend is not None, alpha=alpha, mode=native.blend or "over")
        if not self._changed("foggy", (native.fog, state.fog)):
            pass
        elif native.fog and state.fog is not None:
            color, amount = state.fog
            new = self._changed("fog", state.fog)
            r.fog(True, rgb(*(round(255 * part) for part in color)), (lambda depth: amount(depth / 65536)) if new else None)
        else:
            r.fog(False)
        if not self._changed("rectangle", (state.viewport, state.scissor)):
            return
        # What is drawn: inside the viewport and the scissor rectangle.
        x, y, w, h = state.viewport[:4]
        left, top, right, bottom = max(x, 0), max(y, 0), min(x + w, width), min(y + h, height)
        if state.scissor is not None:
            x, y, w, h = state.scissor
            left, top, right, bottom = max(x, left), max(y, top), min(x + w, right), min(y + h, bottom)
        r.scissor(round(left), round(top), round(max(right, left)), round(max(bottom, top)))


def feature_table():
    """FEATURES as the table in docs/graphics-api.md."""
    lines = ["| Feature | Answer | Item | What is done |", "| --- | --- | --- | --- |"]
    return lines + [f"| `{name}` | {found.answer} | {found.spec} | {found.text} |" for name, found in FEATURES.items()]
