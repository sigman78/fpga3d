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
    "topology.triangles": Feature(NATIVE, "GEO-02", "lists and strips, with or without indices; quads and polygons: mesh.polygons makes triangles of them"),
    "topology.lines": Feature(PC, "GEO-06", "drawn as thin rectangles; of any width"),
    "topology.points": Feature(PC, "GEO-06", "drawn as squares, or as sprites"),
    "fill.lines": Feature(PC, "GEO-06", "the edges of the triangles, drawn as lines"),
    "index.any": Feature(PC, "GEO-09", "indices of any size: the PC cuts the mesh into parts of 256 vertices, which share them"),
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

TOPOLOGIES = ("triangle_list", "triangle_strip", "line_list", "line_strip", "point_list")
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
FACE_MOST = 240          # triangles of a face that is drawn as one: with its corners, and those that clipping adds, it fits a batch


class Buffer:
    """What Device.create_buffer returns: named columns, or indices. It is kept on the PC, which does the vertices' work; the interface does not say so, and the day the FPGA can use it
    there it can go to the board."""

    def __init__(self, data, faces=None):
        self.restart, self.faces, self._meshlets = None, None, {}
        if isinstance(data, Buffer):
            data = data.fields
        if not hasattr(data, "keys") and np.asarray(data).dtype.names is None:
            data = np.asarray(data)
            if data.ndim != 1 or data.dtype not in (np.uint16, np.uint32):
                raise ValueError("a buffer is a dictionary of arrays or an array with named fields, for vertices; or a flat array of whole numbers of 16 or 32 bits without sign, for indices")
            self.fields, self.indices, self.count = None, data.astype(np.int64), len(data)
            self.restart = np.iinfo(data.dtype).max
            if faces is not None:
                self.face_sizes = np.asarray(faces, int).reshape(-1)
                self.faces = self._faces()
            return
        if faces is not None:
            raise ValueError("faces are of an index buffer")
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

    def _faces(self):
        """For each triangle, how many its face has and which of them it is."""
        sizes = self.face_sizes
        if len(sizes) and sizes.min() < 1 or 3 * sizes.sum() != self.count:
            raise ValueError("the faces have more or fewer triangles than the index buffer")
        within = np.arange(int(sizes.sum())) - np.repeat(np.cumsum(sizes) - sizes, sizes)
        triangles, follows = self.indices.reshape(-1, 3), np.flatnonzero(within)
        if (triangles[follows, 0] != triangles[follows - 1, 0]).any() or (triangles[follows, 1] != triangles[follows - 1, 2]).any():
            raise ValueError("a face is a fan of triangles around its first corner")
        sizes = np.repeat(sizes, sizes)
        large = sizes > FACE_MOST                               # (more than a batch may take: they stay triangles)
        return np.where(large, 1, sizes), np.where(large, 0, within)

    def meshlets(self, topology):
        """The Meshlets of these indices: cut when a range of them is first drawn, and kept until they are written."""
        if topology not in self._meshlets:
            self._meshlets[topology] = gpu_pass.Meshlets(self.indices, topology, self.restart, self.faces)
        return self._meshlets[topology]

    def write(self, data, first=0):
        """Other values from element `first` on. Between passes, as Texture.write. Faces stay as they were given."""
        new = Buffer(data)
        if first < 0 or first + new.count > self.count:
            raise ValueError("beyond the buffer's end")
        if self.indices is not None:
            self.indices[first:first + new.count] = new.indices
            self._meshlets = {}
            if self.faces is not None:
                self.faces = self._faces()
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
Draw = collections.namedtuple("Draw", "state firsts counts bases indexed groups")

Geometry = collections.namedtuple("Geometry", "table row_draw at counts draw_of groups sheets sheet_of place")
Geometry.__doc__ = """What draws are made of. `table`: vertices after the vertex stage, in clip space (gpu_pass.COLUMNS); `row_draw`: whose each is. Then for the polygons `at`, the row of each corner; `counts`, how
many each has; `draw_of`; `groups`: which surface it is of. `sheets`: how many rows each meshlet has, the first rows; `sheet_of`: a polygon's meshlet, or -1 if it has vertices of
its own; `place`: see gpu_pass.Shape."""

Batch = collections.namedtuple("Batch", "state shaded faded colour smooth bias strips first_row first_index")
Batch.__doc__ = """One load of the vertex buffer and what is drawn of it. `shaded`: with the vertices' colours, `faded`: and their alpha; `colour`: else the one of all, red, green, blue, alpha."""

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
        self.surfaces = 0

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
        """Vertices `base_vertex` + index, for `count` indices from `first` on. A vertex that several triangles use is worked out and sent once. The highest number that the indices'
        type has starts a strip anew."""
        self.multi_draw_indexed([first], [count], base_vertex)

    def multi_draw(self, firsts, counts, groups=None):
        """Many draws in one, each `counts` vertices from `firsts` on.
        With Sampler mip="auto" or `anisotropy` the library chooses the filtering between mip levels and the sharpness once for each draw, not for each triangle. `groups`: a number for each, the same for
        those that are parts of one flat surface with one texture, so that no seam shows between them."""
        self._add(firsts, counts, 0, False, groups)

    def multi_draw_indexed(self, firsts, counts, base_vertices=0, groups=None):
        """Many draws by index in one, each `counts` indices from `firsts` on; `base_vertices`: one for all, or a number for each. `groups`: as for multi_draw."""
        indices = self.state.indices
        if indices is None or indices.indices is None:
            raise ValueError("draw_indexed() without an index buffer")
        self._add(firsts, counts, base_vertices, True, groups)

    def _add(self, firsts, counts, bases, indexed, groups):
        if not self.open:
            raise ValueError("the pass has ended")
        state, firsts, counts = self.state, np.asarray(firsts, int), np.asarray(counts, int)
        if state.pipeline is None or state.vertices is None or state.vertices.fields is None:
            raise ValueError("a draw needs a pipeline and a vertex buffer")
        if not len(firsts):
            return
        if firsts.min() < 0 or counts.min() < 0 or (firsts + counts).max() > (state.indices if indexed else state.vertices).count:
            raise ValueError(f"beyond the {'index' if indexed else 'vertex'} buffer's end")
        self.draws.append(Draw(state, firsts, counts, np.broadcast_to(np.asarray(bases, int), firsts.shape), indexed, groups))

    def end(self):
        """Work out and send everything. Returns the Stats."""
        self.open, self.device.open_pass = False, None
        started = time.perf_counter()
        work = self._prepare([draw for draw in self.draws])
        prepared = time.perf_counter()
        self.device._first_word = self.device._first_word or prepared
        triangles, vertices, words = self._send(*work[1:]) if work[1] is not None else (0, 0, 0)
        return Stats(len(self.draws), *work[0], triangles, vertices, words, prepared - started, time.perf_counter() - prepared)

    # -- from draw calls to words
    def _geometry(self, draws, number):
        """The Geometry of draws with one pipeline and the same buffers; the first of them is draw `number`."""
        state, desc = draws[0].state, draws[0].state.pipeline.desc
        firsts, counts, bases = (np.concatenate([getattr(draw, name) for draw in draws]) for name in ("firsts", "counts", "bases"))
        draw_of = np.repeat(np.arange(number, number + len(draws)), [len(draw.firsts) for draw in draws])
        # A surface has a number: that of its group, or below 0 one of its own.
        groups = np.concatenate([np.full(len(draw.firsts), -1) if draw.groups is None else np.asarray(draw.groups, int) for draw in draws])
        groups = np.where(groups < 0, -1 - self.surfaces - np.arange(len(groups)), groups)
        self.surfaces += len(groups)
        lines, indexed = desc.topology.startswith("line") or desc.fill == "lines", draws[0].indexed
        # Vertices are shared where the indices say so, or a strip does; but not if a vertex has something of its own in each triangle.
        shared = desc.topology in ("triangle_list", "triangle_strip") and (indexed or desc.topology == "triangle_strip") and not lines and desc.shade == "smooth" and not desc.depth_bias_slope
        if shared:
            if indexed:
                shape = state.indices.meshlets(desc.topology).shape(firsts, counts)
            else:
                shape = self.device.strips.shape(0 * firsts, counts)
                bases = firsts
            row_run = np.repeat(shape.sheet_runs, shape.sheets)
            rows, at, sizes, run, sheets, sheet_of, place = shape.vertices, shape.at, shape.counts, shape.run_of, shape.sheets, shape.sheet_of, shape.place
        else:
            runs = np.arange(len(firsts))
            if indexed and desc.topology.endswith("strip"):
                firsts, counts, runs = gpu_pass.without_restarts(state.indices.indices, state.indices.restart, firsts, counts)
            rows, sizes, run = gpu_pass.assemble(desc.topology, firsts, counts)
            run = runs[run]
            if indexed:
                rows = state.indices.indices[rows]
            row_run = np.repeat(run, sizes)
        if indexed or shared:
            rows = rows + bases[row_run]
            if len(rows) and (rows.min() < 0 or rows.max() >= state.vertices.count):
                raise ValueError("an index is beyond the vertex buffer's end")
        row_draw = draw_of[row_run]
        table = self._vertex_stage(draws, rows, row_draw - number)
        if shared:
            return Geometry(table, row_draw, at, sizes, draw_of[run], groups[run], sheets, sheet_of, place)
        if desc.shade == "flat":
            starts = np.cumsum(sizes) - sizes
            table[:, COLOR:] = np.repeat(table[starts, COLOR:], sizes, axis=0)
        if lines or desc.topology == "point_list":
            views = np.array([draw.state.viewport[2:4] for draw in draws], float)[draw_of[run] - number]
            if desc.topology == "point_list":
                table, left = gpu_pass.points_as_polygons(table, views, desc.point_size, self.no_uv0)
            else:
                of = np.arange(len(sizes))
                if not desc.topology.startswith("line"):
                    ends, of = gpu_pass.edges(sizes)
                    table = table[ends]
                table, left = gpu_pass.lines_as_polygons(table, views[of], desc.line_width)
                left = of[left]
            run, sizes = run[left], np.full(len(left), 4)
        nothing = np.zeros(0, int)
        return Geometry(table, np.repeat(draw_of[run], sizes), np.arange(len(table)), sizes, draw_of[run], groups[run], nothing, np.full(len(run), -1), np.full(len(run), -1))

    def _vertex_stage(self, draws, rows, row_draw):
        """These rows of the vertex buffer after the vertex stage. `row_draw`: which of the draws each is for; those of one draw are together."""
        state, desc = draws[0].state, draws[0].state.pipeline.desc
        table = np.zeros((len(rows), COLUMNS))
        table[:, COLOR:] = 1
        columns = {name: column[rows] for name, column in state.vertices.fields.items()}
        columns.update({name: columns[column] for name, column in desc.attributes})
        # Once for each run of draws with the same uniforms.
        begins = [n for n in range(len(draws)) if not n or draws[n].state.uniforms is not draws[n - 1].state.uniforms]
        starts = np.append(np.searchsorted(row_draw, begins), len(rows)).tolist()
        self.no_uv0 = True
        for n, first, last in zip(begins, starts, starts[1:]):
            if first == last:
                continue
            fields = columns if last - first == len(rows) else {name: column[first:last] for name, column in columns.items()}
            out, part = (desc.vertex or fixed_vertex_stage)(fields, draws[n].state.uniforms), table[first:last]
            part[:, :4] = out["position"]
            for name, at in (("uv0", UV0), ("uv1", UV1)):
                if name in out:
                    part[:, at:at + 2] = out[name][:, :2]
            if "color" in out:
                part[:, COLOR:COLOR + out["color"].shape[1]] = out["color"]
            self.no_uv0 &= "uv0" not in out
        if state.pipeline.native.white:
            table[:, COLOR:COLOR + 3] = 1
        return table

    def _prepare(self, draws):
        """Everything up to the words: (polygons, drawn, clipped, culled), and what _send() takes."""
        parts, at = [], 0
        while at < len(draws):
            first, last = draws[at], at + 1
            same = lambda a, b: (a.state.pipeline is b.state.pipeline and a.state.vertices is b.state.vertices and a.state.indices is b.state.indices  # noqa: E731
                                 and a.indexed == b.indexed)
            while last < len(draws) and same(first, draws[last]):
                last += 1
            pipeline = first.state.pipeline
            part = self._geometry(draws[at:last], at)
            for name in pipeline.wants:
                self.device._note(name, len(part.counts))
            for draw, polygons in zip(draws[at:last], np.bincount(part.draw_of - at, minlength=last - at).tolist()):
                names = [(*texture.notes, *self.device._sampler_wants(sampler)) for texture, sampler in zip(draw.state.textures, draw.state.samplers) if texture is not None]
                for name in {name for some in names for name in some} if any(names) else ():
                    self.device._note(name, polygons)
            parts.append((part, pipeline.native.skip))
            at = last
        polygons = sum(len(part.counts) for part, _skip in parts)
        parts = [part for part, skip in parts if not skip and len(part.counts)]
        if not parts:
            return (polygons, 0, 0, 0), None
        table, row_draw, at, counts, draw_of, groups, sheets, sheet_of, place = self._joined(parts)
        states = [draw.state for draw in draws]
        shades = self._one_colour(table, row_draw, len(draws))

        many = len(table)
        table, at, counts, which, cut, clipped = gpu_pass.in_view(table, at, counts, self._planes())
        draw_of, groups, sheet_of, place = draw_of[which], groups[which], np.where(cut, -1, sheet_of[which]), np.where(cut, -1, place[which])
        if len(table) > many:
            row_draw = np.append(row_draw, np.repeat(draw_of[cut], counts[cut]))
        if not len(counts):
            return (polygons, 0, clipped, 0), None
        w = np.where(table[:, 3] > 0, table[:, 3], 1)          # (what is not before the eye is not drawn any more, but still there)
        points = self._on_screen(table, w, states, row_draw)
        kept = self._not_culled(points, at, counts, states, draw_of)
        culled = len(counts) - int(kept.sum())
        if culled:
            at, counts, draw_of, groups, sheet_of, place = at[np.repeat(kept, counts)], counts[kept], draw_of[kept], groups[kept], sheet_of[kept], place[kept]
        if not len(counts):
            return (polygons, 0, clipped, culled), None
        self._bias(points, at, counts, states, draw_of, row_draw)

        # Texels. (No texture: 0. Whatever the coordinates are then, they are not sent.)
        sizes = np.array([[side for texture in state.textures for side in (raster.sides(texture.native.size) if texture else (0, 0))] for state in states], float)
        clamps = np.array([[clamped for texture, sampler in zip(state.textures, state.samplers) for clamped in (sampler.clamps if texture else (True, True))] for state in states])
        periods = np.where(clamps, np.inf, np.maximum(sizes, 1))       # what u and v can be moved by
        texels = table[:, UV0:COLOR] * sizes[row_draw]
        colours = table[:, COLOR:] * 255
        if len(sheets) and np.abs(texels[:int(sheets.sum())]).max() > raster.MAX_UV_PERSP:
            # Some meshlets have to be moved near 0, each as a whole. Those that then still reach too far are drawn from vertices of each polygon's own.
            shared = int(sheets.sum())
            begins = np.cumsum(sheets) - sheets
            low, high = np.minimum.reduceat(texels[:shared], begins), np.maximum.reduceat(texels[:shared], begins)
            moves = np.where((np.maximum(-low, high) > raster.MAX_UV_PERSP).any(axis=1)[:, None], self._to_zero(low, high, periods[row_draw[begins]]), 0)
            texels[:shared] -= np.repeat(moves, sheets, axis=0)
            far = np.append((np.maximum(moves - low, high - moves) > raster.MAX_UV_PERSP).any(axis=1), False)[sheet_of]
            if far.any():
                corners = np.repeat(far, counts)
                rows = np.append(np.arange(len(table)), at[corners])
                at = at.copy()
                at[corners] = len(table) + np.arange(len(rows) - len(table))
                points, w, texels, colours, row_draw = points[rows], w[rows], texels[rows], colours[rows], row_draw[rows]
                sheet_of, place = np.where(far, -1, sheet_of), np.where(far, -1, place)
        alone = sheet_of < 0
        if alone.any():
            corners = at[np.repeat(alone, counts)]
            begins = np.cumsum(counts[alone]) - counts[alone]
            low, high = np.minimum.reduceat(texels[corners], begins), np.maximum.reduceat(texels[corners], begins)
            texels[corners] -= np.repeat(self._to_zero(low, high, periods[draw_of[alone]]), counts[alone], axis=0)

        smooth, bias = self._filters(states, draw_of, groups, points, w, texels, at, counts)
        # Within a draw, those with trilinear filtering last, and those with the same LOD bias together: each is changed as seldom as can be. Only
        # where the order does not matter.
        natives = [state.pipeline.native for state in states]
        free = np.array([n.depth_test and n.depth_write and n.depth_func == "less" and n.blend is None for n in natives])
        alike = self._alike(states, shades)
        key = 1024 * alike[draw_of] + np.where(free[draw_of], 512 * smooth - bias, 0)
        if (np.diff(key) < 0).any():
            order = np.argsort(key, kind="stable")
            at, counts = gpu_pass.reordered(at, counts, order)
            draw_of, smooth, bias, sheet_of, place = draw_of[order], smooth[order], bias[order], sheet_of[order], place[order]

        runs = np.append(0, np.flatnonzero((np.diff(alike[draw_of]) != 0) | (np.diff(smooth) != 0) | (np.diff(bias) != 0)) + 1)
        rows, vertex_starts, polygon_starts, numbers = gpu_pass.pack(at, counts, runs)
        words = raster.vertex_table(points[rows], w[rows], texels[rows, :2], texels[rows, 2:], colours[rows])
        strips = np.array([state.pipeline.desc.topology == "triangle_strip" for state in states])[draw_of[polygon_starts]]
        batch_of = np.repeat(np.arange(len(polygon_starts)), np.diff(np.append(polygon_starts, len(counts))))
        indices, index_counts = gpu_pass.index_words(numbers, counts, batch_of, strips, sheet_of, place)
        of = draw_of[polygon_starts].tolist()
        batches = [Batch(states[draw], *shades[draw], *rest) for draw, *rest in zip(
            of, smooth[polygon_starts].tolist(), bias[polygon_starts].tolist(), strips.tolist(), vertex_starts.tolist(), (np.cumsum(index_counts) - index_counts).tolist())]
        return (polygons, len(counts), clipped, culled), batches, words, indices

    @staticmethod
    def _joined(parts):
        """The Geometry of several as one. The rows that meshlets share come first."""
        order = sorted(range(len(parts)), key=lambda n: not len(parts[n].sheets))
        first_row, first_sheet, rows, sheets = [0] * len(parts), [0] * len(parts), 0, 0
        for n in order:
            first_row[n], first_sheet[n] = rows, sheets
            rows, sheets = rows + len(parts[n].table), sheets + len(parts[n].sheets)
        joined = lambda name, which: np.concatenate([getattr(parts[n], name) for n in which])  # noqa: E731
        each = range(len(parts))
        return Geometry(joined("table", order), joined("row_draw", order), np.concatenate([parts[n].at + first_row[n] for n in each]), joined("counts", each), joined("draw_of", each),
                        joined("groups", each), joined("sheets", order), np.concatenate([np.where(parts[n].sheet_of < 0, -1, parts[n].sheet_of + first_sheet[n]) for n in each]),
                        joined("place", each))

    @staticmethod
    def _to_zero(low, high, periods):
        """By how much to move coordinates between `low` and `high`, in whole periods, so that their middle is near 0."""
        periods, fixed = np.where(np.isinf(periods), 1, periods), np.isinf(periods)
        return np.where(fixed, 0, periods * np.floor((low + high) / 2 / periods + 0.5))

    @staticmethod
    def _one_colour(table, row_draw, draws):
        """For each draw whether its vertices differ in colour or alpha, whether one of them has an alpha below 1, and the first one's colour and alpha. It goes by all vertices of the draw, seen
        or not, so that it does not change with the view. One colour for all goes into registers."""
        shades = [(False, False, (255,) * 4)] * draws
        colours = np.rint(np.clip(table[:, COLOR:] * 255, 0, 255)).astype(int)
        if (np.diff(row_draw) < 0).any():
            order = np.argsort(row_draw, kind="stable")
            colours, row_draw = colours[order], row_draw[order]
        starts = np.append(0, np.flatnonzero(np.diff(row_draw)) + 1)
        low, high = np.minimum.reduceat(colours, starts), np.maximum.reduceat(colours, starts)
        differ = (low != high).any(axis=1)
        for draw, many, faded, colour in zip(row_draw[starts].tolist(), differ.tolist(), (differ & (low[:, 3] != 255)).tolist(), low.tolist()):
            shades[draw] = many, faded, tuple(colour) if not many else (255,) * 4
        return shades

    @staticmethod
    def _alike(states, shades):
        """A number for each draw, the same for those in a row that are one state to the FPGA."""
        numbers, before = [0], states[0]
        for n in range(1, len(states)):
            state = states[n]
            same = (state is before or state.pipeline is before.pipeline and state.textures == before.textures and state.samplers == before.samplers
                    and state.viewport == before.viewport and state.scissor == before.scissor and state.fog == before.fog) and shades[n] == shades[n - 1]
            numbers.append(numbers[-1] + (not same))
            before = state
        return np.array(numbers)

    def _planes(self):
        # A little more than the view, so that what is cut off ends outside the picture.
        across, up = 1 + 8 / self.width, 1 + 8 / self.height
        return np.array([[0, 0, 1, 1], [1, 0, 0, across], [-1, 0, 0, across], [0, 1, 0, up], [0, -1, 0, up], [0, 0, -1, 1]], float)

    @staticmethod
    def _on_screen(table, w, states, row_draw):
        """Pixels from the left and from the top, and the depth in steps."""
        views = np.array([state.viewport for state in states], float)
        x, y, width, height, near, far = views[0] if (views == views[0]).all() else views[row_draw].T
        depth = near + (table[:, 2] / w + 1) / 2 * (far - near)
        return np.stack([x + (table[:, 0] / w + 1) * width / 2, y + (1 - table[:, 1] / w) * height / 2, np.clip(depth, 0, 1) * 65535], axis=1)

    @staticmethod
    def _not_culled(points, at, counts, states, draw_of):
        # 1: those that turn clockwise on the screen go; -1: the others.
        turns = np.array([0 if desc.cull == "none" or desc.fill == "lines" or desc.topology.startswith(("line", "point"))
                          else 1 if (desc.cull == "back") == (desc.front_face == "ccw") else -1 for desc in (state.pipeline.desc for state in states)])[draw_of]
        if not turns.any():
            return np.ones(len(counts), bool)
        after, starts = gpu_pass.nexts(counts)
        return gpu_pass.areas(points[at, :2], after, starts) * turns <= 0

    @staticmethod
    def _bias(points, at, counts, states, draw_of, row_draw):
        """The depth bias, into `points`. (Polygons with one that goes by their slope have vertices of their own.)"""
        biases = np.array([(state.pipeline.desc.depth_bias, state.pipeline.desc.depth_bias_slope) for state in states], float)
        if biases.any():
            points[:, 2] += biases[row_draw, 0]
            sloped = biases[draw_of, 1] != 0
            if sloped.any():
                rows, many = at[np.repeat(sloped, counts)], counts[sloped]
                points[rows, 2] += np.repeat(biases[draw_of[sloped], 1] * gpu_pass.depth_slopes(points[rows], many), many)
            points[:, 2] = np.clip(points[:, 2], 0, 65535)

    @staticmethod
    def _filters(states, draw_of, groups, points, w, texels, at, counts):
        """For each polygon, whether it is drawn with trilinear filtering, and how much is added to the LOD because it is seen obliquely, in
        parts of a level (gpu_pass.BIAS_STEPS). All polygons of a surface get the same, or there would be a seam."""
        wants = [state.samplers[0].mip if state.textures[0] is not None and state.textures[0].native.levels else "none" for state in states]
        smooth = np.array([mip in ("linear", "auto") for mip in wants])[draw_of]
        asks = np.array([mip == "auto" for mip in wants])[draw_of]
        most = np.log2([state.samplers[0].anisotropy if mip != "none" else 1 for state, mip in zip(states, wants)])[draw_of]
        bias = np.zeros(len(counts), int)
        some = asks | (most > 0)
        if not some.any():
            return smooth, bias
        if not some.all():
            part = lambda column: column[some]  # noqa: E731
            smooth[some], bias[some] = Pass._filters(states, part(draw_of), part(groups), points, w, texels, at[np.repeat(some, counts)], part(counts))
            return smooth, bias
        points, w, texels = points[at], w[at], texels[at, :2]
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
    def _send(self, batches, table, indices):
        triangles = words = 0
        before = None
        ends = [(batch.first_row, batch.first_index) for batch in batches[1:]] + [(len(table), len(indices))]
        for batch, (last_row, last_index) in zip(batches, ends):
            state, (red, green, blue, alpha) = batch.state, batch.colour
            textured, two = state.textures[0] is not None, state.textures[1] is not None
            if two and not textured:
                raise ValueError("texture 1 without texture 0")
            self.device._apply(state, batch.smooth, batch.bias / gpu_pass.BIAS_STEPS, alpha, self.width, self.height, state is before)
            before = state
            triangles += self.device.raster.send_batch(table[batch.first_row:last_row], indices[batch.first_index:last_index], "strip" if batch.strips else "fan",
                                                       batch.shaded, textured, two, batch.faded, rgb(red, green, blue))
            in_perspective = textured or batch.shaded and self.device.raster._persp_color
            words += (last_row - batch.first_row) * (3 + 2 * batch.shaded + 4 * textured + 2 * in_perspective + 4 * two)
        return triangles, len(table), words + len(indices)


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

SURE_MS = 1.0                                # how far the time of a refresh, as Device knows it, may be off
# A frame that begins early is meant to be drawn so long before its refresh: frames are not all alike. With 2 ms the Quake ride had 3.5% of its frames late, for one in ten
# takes 3 ms longer than the one before it; and with more than 5 the lag grows; up to SURE_MS of it may not be there (docs/hist/2026-12-30-frames-side-by-side.md).
SPARE_MS = 4.0
EDGE_LASTS_S = 5.0                           # for so long a refresh that was seen says when the others are: the two clocks differ by up to 0.1 ms a second
# From the first word of a frame's drawing until it is drawn takes as long as the rasteriser is busy, and so much more: for each frame, and for each kilobyte.
# (The FT232H link; 3,900 frames of the Quake 2 level, 98% of them within 0.6 ms.)
IDLE_MS, IDLE_MS_KB = 0.9, 0.03


class Presented:
    """What present() returns: when all was `sent`, when it was `drawn`, and when present() returned, `ended` (time.perf_counter); `held`, for how many seconds
    it held the picture back before it was sent; the FPGA's `counters` since the last time; and when the `refresh` begins that has the picture (or
    began): TOP_MS later its first line is sent to the monitor, MIDDLE_MS later the middle one.

    `waited`: whether present() waited for the drawing. If not, `drawn`, `counters` and `refresh` are None until the next present(), or Device.finish()."""

    def __init__(self):
        self.sent = self.drawn = self.ended = self.counters = self.refresh = None
        self.held, self.waited = 0.0, True


class Device:
    """The rasteriser at the other end of `link`. Pictures of `width` x `height` pixels, `pages` of them in the memory from word `base` on, in turn; the textures
    are behind them. `strict`: see Missing. `raster` and `gfx` are the libraries below, for what is not here."""

    def __init__(self, link, width=320, height=240, pages=1, base=0, strict=False):
        self.link, self.width, self.height, self.base, self.pages, self.strict = link, width, height, base, pages, strict
        self.page = 1 % pages                 # (what is on the screen may be the first)
        self._before = -1                     # FRAMES when the last picture was shown
        self._edge = None                     # a value of FRAMES, and when it began
        self._seen = None                     # the last value of FRAMES that was read, and when
        self._on_its_way = None               # a frame that is being drawn: its Presented, and what gives FRAMES and the counters
        self._first_word = None               # when the drawing of this frame began to be sent
        self._bytes = 0                       # link.sent when the last picture was shown
        self._free = 0.0                      # when the FPGA had drawn all but this frame
        self._took = collections.deque(maxlen=2)     # how long the last frames took from there, in seconds
        self.gfx = Gfx(link, base, width, height)
        self.raster = raster.Raster(link, base, width, height)
        self.has = raster.capabilities(link).has
        self.textures = raster.Textures(self.raster, base + pages * width * height)
        self.wanted = collections.Counter()
        self.open_pass, self._applied, self._wants = None, {}, {}
        self.strips = gpu_pass.Meshlets(None, "triangle_strip")          # of vertices in a row, counted from the first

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

    def create_buffer(self, data, faces=None):
        """Vertices: a dictionary of arrays with a row for each vertex, or one array with named fields. "position", "color", "uv0" and "uv1" are what the
        fixed vertex stage knows. Or indices: a flat array of whole numbers of 16 or 32 bits without sign. The data are copied.

        `faces`, for the indices of a triangle list: how many triangles in a row make each flat convex face, a fan around its first corner, as mesh.polygons gives them. It is a hint: a
        face is culled and clipped once and takes fewer indices. The program answers for its being flat, after the vertex stage too."""
        return Buffer(data, faces)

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
        """Show the page that was drawn, and go on to the next one. Returns, with Presented, when the next frame can begin.

        `began` (time.perf_counter): when this frame was begun. If it is drawn before the next refresh of the screen begins, this waits for that refresh, and then the next
        frame begins: the least lag. One during which a refresh began does not wait, or it would be seen for two or three whole refreshes; that is what a third
        page is for. (How long it took does not matter: a frame of 16 ms that began a millisecond after a refresh is too late for the next one.)

        Frames that take longer than a refresh begin while the one before is still drawn (over a link that has ask(), with three pages, and with `began`): so early that they are drawn
        SPARE_MS before the refresh after its, if they take as long as this one did, and at the earliest when this one is sent. Such a picture is on the
        screen for one refresh at least: the next one is held back for that."""
        self._between_passes("a picture is shown")
        done, entered = Presented(), time.perf_counter()
        before = self.finish()
        if before is not None and before.refresh is not None:
            # The page for the frame after this one is free when the picture before this one is on the screen; and shown sooner, this one would take its place.
            self._sleep_until(before.refresh + SURE_MS / 1000)
        done.held = time.perf_counter() - entered
        self.gfx.show(self.base + self.page * self.width * self.height)
        self.link.flush()
        done.sent = time.perf_counter()
        first_word, self._first_word = self._first_word or done.sent, None
        kilobytes, self._bytes = (getattr(self.link, "sent", 0) - self._bytes) / 1000, getattr(self.link, "sent", 0)
        self.page = (self.page + 1) % self.pages
        # The answer to a read comes when everything before it is done.
        addrs = [FRAMES] + [raster.RAST_COUNTERS + 4 * n for n in range(len(raster.COUNTERS))]
        begin = self._early(began, first_word) if self.pages >= 3 and hasattr(self.link, "ask") else None
        look = begin is not None and done.sent - self._edge[1] > EDGE_LASTS_S     # this one waits, to see a refresh begin
        if begin is not None and not look:
            self._on_its_way = done, self.link.ask(addrs), first_word, kilobytes
            self.raster.clear_stats()
            self.link.flush()
            self._sleep_until(begin)
            done.waited, done.ended = False, time.perf_counter()
            return done
        frame, *counted = self.link.read_many(addrs)
        drawn = time.perf_counter()
        # At each start of a refresh the picture shown last gets on the screen. The next page of three is the one from before the last two: it is off the
        # screen once there has been a refresh since the last but one was shown.
        # Whether a refresh began during the frame, FRAMES says; when it began is only known to a millisecond, too little for a frame that just made it or
        # just missed it. After a pause (a frame begun long after the last look at FRAMES) that has to do.
        if began is None or self._edge is None:
            quick = True
        elif self._seen is not None and began - self._seen[1] < 0.002:
            quick = frame == self._seen[0]
        else:
            quick = drawn < self._refresh_after(began)
        until = frame if quick or self.pages < 3 else self._before
        now, asked = frame, drawn
        if look:
            self._edge = None
        while (now <= until and self.pages > 1) or self._edge is None:
            before, last, now = asked, now, self.link.read(FRAMES)
            asked = time.perf_counter()
            if now == last + 1:                                                 # it began between these two looks at it, and each was on its way back for half of
                self._edge = now, before                                        # the time from answer to answer or for nearly all of it
        self._seen = now, asked
        self._note_drawn(done, frame, counted, drawn, first_word, kilobytes)
        self.raster.clear_stats()
        done.ended = time.perf_counter()
        return done

    def finish(self):
        """Wait until a picture that is still being drawn is there, and complete its Presented, which is returned; None if there is none."""
        if self._on_its_way is None:
            return None
        (done, answer, first_word, kilobytes), self._on_its_way = self._on_its_way, None
        frame, *counted = answer()
        # It was drawn before this answer was fetched; how long before, only the counters say.
        self._note_drawn(done, frame, counted, None, first_word, kilobytes)
        return done

    def _note_drawn(self, done, frame, counted, drawn, first_word, kilobytes):
        done.counters = dict(zip(raster.COUNTERS, counted))
        done.refresh = self._edge[1] + (frame + 1 - self._edge[0]) * (REFRESH_MS / 1000)
        begun = max(first_word, self._free)
        takes = max(done.counters["clocks"] / raster.CLOCK_HZ + (IDLE_MS + IDLE_MS_KB * kilobytes) / 1000, done.sent - begun)
        done.drawn = min(begun + takes, time.perf_counter()) if drawn is None else drawn
        self._took.append(takes)
        self._before, self._free = frame, done.drawn

    def _early(self, began, first_word):
        """When the next frame has to begin, if that is before the refresh with this one; else None. `first_word`: when this one's drawing began to be sent.
        It is taken to be like this one, which is taken to be drawn in the time of the last, or of the one before that: a single slow frame says nothing about the next."""
        if began is None or self._edge is None or len(self._took) < 2:
            return None
        period = REFRESH_MS / 1000
        prepare = first_word - began
        takes = min(self._took)
        whole = prepare + takes
        if whole + SPARE_MS / 1000 <= period:
            return None
        drawn = max(first_word, self._free) + takes
        if max(takes, time.perf_counter() - began) > period:              # one of the two cannot do it in a refresh: then none is to stand still,
            return drawn - prepare                                              # and the first word comes when the FPGA has drawn this one
        # (If it is not clear which refresh will have this one, the sooner: too early is mended by holding back the next, too late is not.)
        return self._refresh_after(drawn - SURE_MS / 1000) + period - SPARE_MS / 1000 - whole

    @staticmethod
    def _sleep_until(moment):
        left = moment - time.perf_counter()
        if left > 0:
            time.sleep(left)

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
