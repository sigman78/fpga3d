"""What the PC sends the rasteriser for some frames, kept in a file for sim/replay/replay.cpp. sim/replay/measure.py uses it.

The frames are those of the workloads (sw/host/workloads.py) and, with the game's file, of the Quake 2 level: evenly spread over a route
(sw/host/routes/demo1.txt), and the heaviest one on it. A frame is the register writes from the
clearing of the depth buffer to the last triangle, and before them the state as the frames before left it (the library
does not send again what has not changed): so each can be drawn by itself. Textures are not in it, as the replay makes
its own memory up.
The file, little-endian: for each frame the number of its writes in 32 bits, then for each write 8 bits of address,
8 bits that are 1 for a word of a block (2 bytes on the link, not 7) and 32 bits of value.
"""

import statistics
import struct
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "sw" / "host"))

import raster  # noqa: E402
from bsp import Level, Pak  # noqa: E402
from gpu import Device  # noqa: E402
from route import Route  # noqa: E402
from walk import GAMMA, H, PAGES, W, View  # noqa: E402
from workloads import STEPS, WORKLOADS  # noqa: E402

QUAKE_FRAMES, HEAVIEST = 24, 56.1            # how many along the route; and when on it the most triangles are in view, in seconds
QUAKE = ("quake", "quake heaviest")


# The registers that are state: all but those that do something (CTRL, the parameters, the vertices, the indices) and the fog table, which is not used.
STATE = {addr - raster.RAST for addr in (raster.RAST_DST_BASE, raster.RAST_DST_SIZE, raster.RAST_MODE, raster.RAST_COLOR, raster.RAST_TEX_BASE,
                                         raster.RAST_TEX_SIZE, raster.RAST_FOG_COLOR, raster.RAST_PRIM, raster.RAST_DEPTH, raster.RAST_BLEND,
                                         raster.RAST_ALPHA_TEST, raster.RAST_SCISSOR_MIN, raster.RAST_SCISSOR_MAX, raster.RAST_TEX2_BASE,
                                         raster.RAST_TEX2_SIZE, raster.RAST_TEX_LOD, raster.RAST_COMBINE)}


class Recorder:
    """A link with nothing behind it that keeps what goes to the rasteriser. It answers as the board does what the library asks for."""

    def __init__(self):
        sys.path.insert(0, str(ROOT / "sim" / "models"))
        import raster_model
        self.model = raster_model.RasterModel({})
        self.kept, self.state = [], {}

    def write(self, addr, value):
        self._keep(addr, [value], 0)

    def write_block(self, addr, values):
        self._keep(addr, np.asarray(values).reshape(-1), 1)

    def write_many(self, pairs):
        for addr, value in pairs:
            self.write(addr, value)

    def _keep(self, addr, values, block):
        if raster.RAST <= addr < raster.RAST + 0x100:
            out = np.zeros(len(values), dtype=[("addr", "u1"), ("block", "u1"), ("value", "<u4")])
            out["addr"], out["block"], out["value"] = addr - raster.RAST, block, np.asarray(values, dtype=np.int64) & 0xFFFFFFFF
            self.kept.append(out)
            if addr in (raster.RAST_MODE, raster.RAST_VTX_ADDR, raster.RAST_VTX_DATA):       # the model knows where the next vertex goes
                for value in out["value"].tolist():
                    self.model.write(addr - raster.RAST, value)
            if addr - raster.RAST in STATE:
                self.state[addr - raster.RAST] = out[-1:]

    def read(self, addr):
        return self.model.read(addr - raster.RAST) if raster.RAST <= addr < raster.RAST + 0x100 else 0

    def read_many(self, addrs):
        return [self.read(addr) for addr in addrs]

    def mem_write(self, addr, words):
        pass

    def flush(self):
        pass

    def take(self):
        out, self.kept = np.concatenate(self.kept), []
        return out


class Nowhere(Recorder):
    """The same, but it keeps nothing: for the time that the library itself takes."""

    def _keep(self, addr, values, block):
        pass


def frames(name, link, pak=None):
    """How many frames the scene has, and a function that draws number n of them and returns the pass's Stats."""
    device = Device(link, W, H, PAGES, fmt="indexed")
    if name not in QUAKE:
        return STEPS, WORKLOADS[name](device).draw
    route, view = Route.load(str(ROOT / "sw" / "host" / "routes" / "demo1.txt")), View(device, Level(Pak(pak), "demo1"), GAMMA)
    if name == "quake heaviest":
        return 1, lambda n: view.draw(*route.at(HEAVIEST))[0]
    return QUAKE_FRAMES, lambda n: view.draw(*route.at(route.seconds * (n + 0.5) / QUAKE_FRAMES))[0]


def capture(name, path, pak=None):
    """Write the scene's frames to a file. Returns for each (triangles, vertices, batches), as sent."""
    link = Recorder()
    count, draw = frames(name, link, pak)
    link.take()
    sent = []
    with open(path, "wb") as file:
        for n in range(count):
            before = list(link.state.values())
            before.append(np.array([(raster.RAST_VTX_ADDR - raster.RAST, 0, link.model.vtx_addr)], dtype=before[0].dtype))
            stats = draw(n)
            writes = np.concatenate(before + [link.take()])
            file.write(struct.pack("<I", len(writes)) + writes.tobytes())
            loads = writes["addr"] == raster.RAST_VTX_DATA - raster.RAST
            sent.append((stats.triangles, stats.vertices, int(loads[0]) + int((loads[1:] & ~loads[:-1]).sum())))
    return sent


def timed(name, pak=None, rounds=5):
    """How long the library takes for a frame, without a link, in ms: (to prepare, to send), the mean over the frames of the middle of some rounds."""
    count, draw = frames(name, Nowhere(), pak)
    draw(0)
    took = [[draw(n)[-2:] for _ in range(rounds)] for n in range(count)]
    return tuple(1000 * statistics.fmean(statistics.median(one[part] for one in rounds_) for rounds_ in took) for part in (0, 1))
