# Fpga3D

A 3D graphics card on an FPGA (working name `vgafpga`), of about the class of the first Voodoo cards: a triangle rasteriser with textures, depth, fog and blending, written in SystemVerilog for the
[ULX3S](https://radiona.org/ulx3s/) board (Lattice ECP5-85F) and built with open-source tools only. The PC transforms vertices and sends them over USB; the FPGA does the rest, from triangle
setup to the DVI signal. Every picture is defined bit for bit by a reference model in Python, and the hardware is tested against it.

| | |
| --- | --- |
| ![Solids over a tiled floor](docs/pictures/solids.png) | ![A corridor lit by light maps](docs/pictures/light-maps.png) |
| Mip-mapped floor in fog, glass, shadows, a lattice cut out by its alpha, a texture that the FPGA draws anew every frame | Two textures on every pixel: the walls, and a light map |
| ![A knot of 5,642 triangles](docs/pictures/knot.png) | ![Four hundred boxes](docs/pictures/boxes.png) |
| 5,642 small triangles, a colour at each vertex, dithered to 16 bits | 400 boxes, a draw call each |
| ![A courtyard in Quake 2](docs/pictures/quake-courtyard.png) | ![A guard in Quake 2](docs/pictures/quake-guard.png) |
| A level of Quake 2 at 60 frames a second: two textures on nearly every pixel | The same level: moving monsters, flickering lights, water |

All pictures here were read back from the board's framebuffer (320x240, shown at twice the size). The level, its textures and
models are id Software's, from the game's demo; none of its files are in this repository.

## What it can do

- **Triangles:** indexed lists, strips and fans from a vertex buffer in the FPGA; edges, gradients and mip level worked out there; exact edges with 4 bits below the pixel; back-face culling; scissor.
- **Textures:** up to 256x256 in three 16-bit formats, two of them with alpha; perspective correct for every pixel; nearest, bilinear and trilinear filtering; repeat or clamp; read from the SDRAM through a cache.
- **Two textures on a pixel:** multiplied, added, or mixed by an alpha, each with mip levels of its own.
- **Pixels:** 16-bit depth buffer with all eight compare functions, tested before the texture is fetched; alpha test; four blend modes; fog from a table; ordered dithering.
- **Render to texture**, page flipping without tearing, a 2D unit that fills and copies rectangles.
- **On the PC:** a graphics interface in Python in the style of today's (buffers, textures, pipelines, passes), which takes meshes of any size.

Not there: transform and lighting in the FPGA, stencil, anti-aliasing, a screen of more than 320x240 pixels. The [specification](docs/gpu-spec.md) is a checklist of what is there, what is planned and what is left out on purpose.

## How fast it is

System clock 83.3 MHz. The design takes 35% of the FPGA's LUTs, 84% of its block RAMs and 29% of its multipliers.

| | |
| --- | --- |
| Opaque pixels | 75 million a second |
| Blended pixels | 32 million a second |
| Small triangles, depth only | 143 clocks each; 470,000 a second from the PC |
| Small triangles, everything on | 196 clocks each; 351,000 a second from the PC |
| Link to the PC | 12.9 MB/s over an FT232H breakout, or 3 Mbaud over the board's own USB port |

Measured on the board: triangles on 2026-12-30, the link on 2026-12-28, pixels on 2026-12-20.

| Scene | Triangles a frame | FPGA busy | Whole frame |
| --- | ---: | ---: | ---: |
| Terrain, one mesh | 2,351 | 6.5 ms | 8.5 ms |
| Knot, strips | 5,488 | 12.8 ms | 14.4 ms |
| Boxes, many draw calls | 2,145 | 6.1 ms | 9.1 ms |
| Level of Quake 2, mean of 24 views | 1,069 | 6.7 ms | 7.9 ms |
| Level of Quake 2, heaviest view | 4,882 | 15.4 ms | 20.6 ms |

These scenes were measured on 2026-12-30 with `make replay`, which runs them on the design in simulation. "Whole frame" is from the first byte sent to the last pixel; before that the PC needs
3 to 8 ms to prepare it, in Python, and does so while the frame before is drawn where time is short. A ride through the Quake 2 level on the board runs at 59.6 frames a second, 98% of them on time for a
display of 59.5 Hz. What limits what, and how to measure:
[docs/performance.md](docs/performance.md).

## Try it

The host needs Linux, `curl`, `g++` and `make`. Everything else is downloaded into the repo.

```bash
make bootstrap   # OSS CAD Suite at a fixed version, uv and the Python packages, into .tools/ and .venv/ (2.5 GB)
make bit         # build/top_ulx3s.bit
make prog        # load it into the board, until it is switched off; `make flash` keeps it
make check       # lint, simulation, tests, proofs (what has not changed since it passed is left out)
make help        # everything else
```

After loading, the monitor shows the project's name, drawn into the framebuffer by the FPGA itself. Then, with `source scripts/env.sh`:

```bash
python sw/host/hostlink.py test     # is the link all right?
python sw/host/hostlink.py bist     # test all 32 MB of memory, 0.4 s a pass
python sw/host/raster.py demo --solids 3 --live --ball 2    # the first picture above, moving; --help lists what can be switched off
python sw/host/corridor.py --one-pass                       # the second one
python sw/host/raster.py check      # random triangles, compared with the reference model
python sw/host/walk.py PAK          # walk through a level of Quake 2, given the pak0.pak of the game or its demo
```

Each takes `--link ft245` before the command to use the [fast link](docs/ft232h-link.md). No board? `python sw/host/workloads.py knot --out knot.png` draws on the reference model.

A program:

```python
import sys; sys.path.insert(0, "sw/host")
import numpy as np
from gpu import Device
from hostlink import HostLink

with HostLink() as link:                          # HostLink(link="ft245"): over the fast link
    gpu = Device(link, 320, 240)
    triangle = gpu.create_buffer({
        "position": np.array([[-0.8, -0.7, 0.5], [0.8, -0.7, 0.5], [0.0, 0.8, 0.5]]),
        "color": np.array([[1.0, 0, 0, 1], [0, 1, 0, 1], [0, 0, 1, 1]])})
    pipeline = gpu.create_pipeline(depth_compare="less")

    frame = gpu.begin_pass(clear_color=(0.05, 0.05, 0.15), clear_depth=1.0)
    frame.set_pipeline(pipeline)
    frame.set_vertex_buffer(triangle)
    frame.draw(0, 3)
    frame.end()
    gpu.present()
```

## Where things are

| | |
| --- | --- |
| `rtl/` | the design, independent of the board; `rtl/rast/` is the rasteriser |
| `boards/ulx3s/` | top level, pins, PLL |
| `sw/host/` | the PC's side: link, drawing libraries, demos |
| `sim/` | tests in Python (cocotb), the reference models, programs around the simulated design |
| `formal/` | proofs (SymbiYosys) |
| `docs/` | [index](docs/README.md); start with [design.md](docs/design.md) for the block diagrams |

## Licence

MIT, see [LICENSE](LICENSE). The files in `docs/board/` and the pin constraints `boards/ulx3s/ulx3s_v20.lpf` come from [emard/ulx3s](https://github.com/emard/ulx3s) and keep their own licence,
`docs/board/LICENSE-ulx3s.md`.
