# Fpga3D

This is playground for a 3d video 'card' approximately of Voodoo 3D era in SystemVerilog with an open-source toolchain. 

## Quick start

Host needs `curl`, `g++` and `make`. Everything else is downloaded into the repo.

```bash
make bootstrap   # pinned OSS CAD Suite + uv + Python env into .tools/ and .venv/ (~2.5 GB)
make docs        # vendor PDFs into docs/vendor/
make check       # lint, Verilator sim, cocotb tests, formal proofs; tests and proofs that read nothing
                 #   changed since they passed are left out (make check FRESH=1 runs all)
make view        # live window with the simulated video output (needs libsdl2-dev)
make bit         # build/top_ulx3s.bit
make prog        # load it into the board (volatile); `make flash` writes the SPI flash
fpga-lease       # who is using the board, and until when: other projects share it (--help)
```

`make help` lists all targets. To call the tools directly, `source scripts/env.sh`.

With the bitstream loaded, the monitor shows the project's name on black, from the framebuffer in the SDRAM
(the button FIRE1 is a reset and brings it back, over whatever is in the first 76,800 words of the memory). And the PC can read and write the design's registers over the board's USB
serial port:

```bash
python sw/host/hostlink.py info      # show the system registers
python sw/host/hostlink.py test      # exercise the link
python sw/host/hostlink.py memtest   # test the SDRAM word by word from the PC
python sw/host/hostlink.py bist      # in-FPGA self-test of all 32 MB, 0.4 s a pass
python sw/host/hostlink.py fb pattern          # test picture in the 320x240 framebuffer
python sw/host/hostlink.py fb image cat.png    # any picture, scaled to fit
python sw/host/hostlink.py fb scroll           # roll the picture by moving its address
python sw/host/hostlink.py fb off              # the built-in test pattern, which needs no memory
python sw/host/hostlink.py --link ft245 test   # any of these over the FT232H breakout, if there is one (docs/ft232h-link.md)
python scripts/sdram_scan.py         # try a range of SDRAM pin timings on the board
```

Removing `.tools/`, `.venv/` and `build/` returns the checkout to a clean state.

## Layout

```text
rtl/              board-independent SystemVerilog
boards/ulx3s/     top-level wrapper and pin constraints for the ULX3S
sim/verilator/    C++ testbenches
sim/cocotb/       Python testbenches, run by pytest
sim/models/       simulation model of the SDRAM, reference models of the drawing units
formal/           SymbiYosys jobs
sw/host/          PC-side Python tools: host link, drawing libraries and demos
scripts/          bootstrap, docs fetch, worklog helper, SDRAM timing scan, block RAM placement
docs/             plan, design overview with block diagrams, worklog, board and vendor reference
```

## Drawing

The FPGA fills rectangles, draws outlines and copies rectangles between pictures in its memory
on its own; the PC only says where (`rtl/blit/`). It also fills triangles, in one colour or
shaded smoothly between a colour at each vertex, with a texture if wanted (filtered or not,
in perspective or not, from its mip levels where it is small on the screen, or with
trilinear filtering between two of them), in fog
if wanted, and with a depth buffer that decides pixel by pixel which triangle is
in front (`rtl/rast/`). Textures are in the SDRAM, each side a power of two up to 256 (they need
not be square), and the rasteriser fetches the parts it needs when it needs them. A texture can also be drawn by the rasteriser itself.
Both are described in `docs/design.md`.

```
python sw/host/gfx.py demo      # sprites bouncing over a background, Ctrl-C stops it
python sw/host/gfx.py check     # random drawing, compared with the reference model
python sw/host/raster.py demo   # lit, textured solids turning through each other over a tiled floor
                                # (--affine: no perspective, --no-mip: no mip levels of the textures,
                                #  --no-floor, --solids 1 to 3, --no-fog,
                                #  --no-trilinear: one mip level of the texture a pixel, lines across the floor,
                                #  --live: one solid shows a picture that the FPGA draws anew every frame,
                                #  --no-frieze: without the band at the back, a texture of 128 x 16,
                                #  --no-window: without the window at the upper left, which shows the scissor
                                #    rectangle and a texture clamped at its edges, four ways in turn,
                                #  --no-shadows: without the solids' shadows on the floor (multiplying blend),
                                #  --linear-color: the light at the vertices straight across the screen, not in perspective,
                                #  --slow: watch a frame being made, triangle by triangle,
                                #  --plain: no textures, --blocky: no filtering, --flat: one colour a triangle)
python sw/host/raster.py caps   # what the design on the board is and has: version, capabilities, sizes
python sw/host/raster.py check  # random triangles, compared with the reference model
                                # (--screen: drawn on the screen instead of off it, --slow: one at a time)
python sim/models/cache_study.py  # no board: how many texture fetches a frame costs, for several caches
```

```python
from hostlink import HostLink
from gfx import Gfx, rgb

with HostLink() as link:
    g = Gfx(link)                                  # the 320x240 framebuffer
    g.clear(rgb(0, 0, 64))
    g.fill(20, 30, 100, 50, rgb(255, 200, 0))
    g.box(18, 28, 104, 54, rgb(255, 255, 255))
    g.copy(20, 30, 100, 50, 150, 120)              # that rectangle again, further down
    g.show()
```

```python
from raster import Raster, Textures

    r = Raster(link)
    r.clear_depth()
    # vertices are (x, y, depth): x, y in pixels, depth 0 (near) to 65535 (far)
    r.triangle((160, 20, 100), (300, 200, 100), (20, 220, 100), rgb(255, 160, 0))
    r.dither()                                     # mix neighbouring 16-bit colours on slopes
    r.triangle((10, 10, 50), (90, 20, 50), (40, 90, 50),
               colors=[(255, 0, 0), (0, 255, 0), (0, 0, 255)])   # a colour per vertex
    textures = Textures(r, 0x40000)                # where textures go in the memory: one after the other
    crate = textures.add(picture, levels=False)    # rows of 16-bit colours, 64 x 64
    r.texture(crate, filter=True)                  # (the FPGA fetches the parts that the pixels need)
    r.triangle((200, 10, 50), (300, 10, 50), (200, 110, 50),
               uvs=[(0, 0), (64, 0), (0, 64)])     # texture coordinates per vertex
    r.triangle((10, 120, 50), (150, 120, 50), (60, 230, 30),
               uvs=[(0, 0), (64, 0), (32, 64)],
               ws=[9, 9, 3])                       # and its distance from the eye: perspective
    tiles = textures.add(picture)                  # the texture, then its mip levels
    r.texture(tiles, filter=True)                  # triangles are drawn from the mip level that fits
    r.trilinear()                                  #   or trilinear filtering of the two nearest: no line between levels

    banner = textures.add(wide_picture)            # 128 x 16: a texture need not be square (each side
    r.texture(banner, filter=True)                 #  a power of two); it takes 128 * 16 words, no more

    drawn = textures.room(64)                      # a texture that the FPGA draws: room for it,
    r.target(drawn)                                #   triangles go there,
    r.triangle((0, 0, 0), (64, 0, 0), (0, 64, 0), colors=[(255, 0, 0), (0, 255, 0), (0, 0, 255)])
    r.make_levels(drawn)                           #   its mip levels are drawn from it,
    r.target(0, 320, 240)                          #   and back to the screen
    r.texture(drawn, filter=True)

    r.fog(color=rgb(16, 24, 56),                   # what is deep fades into this colour:
          amounts=lambda depth: (depth - 50000) / 15000)   # not at all up to depth 50000, wholly at 65000

    print(r.stats())                               # what the FPGA has counted: pixels, fetches, clocks busy
```

## Licence

MIT, see [LICENSE](LICENSE). The files in `docs/board/` and the pin constraints
`boards/ulx3s/ulx3s_v20.lpf` come from [emard/ulx3s](https://github.com/emard/ulx3s) and keep
their own licence, `docs/board/LICENSE-ulx3s.md`.
