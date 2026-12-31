# Design

What this graphics card is meant to be, how it goes about it, and where it stops. It is the place to start; the parts are described in documents of their own, listed at the end.

## Goals

- **A 3D graphics card of about the 3dfx Voodoo 1's class** on a small FPGA board, the ULX3S (Lattice ECP5-85F), built with open-source tools only. Voodoo-class, not a Voodoo clone: its kind of features behind an interface
  of our own.
- **Built from nothing, to learn by it:** SystemVerilog, simulation and formal verification. So the parts are our own, from the SDRAM controller to the DVI signal, and it is written down why each is as it is.
- **General.** It draws what a program sends. The Quake 2 level is a showcase and one workload among several: nothing is tuned for it, and it does not become a game.
- **Correct before fast.** Every picture is defined to the last bit, and the hardware is held to that.

## Approach

**The work is split where the arithmetic changes.** The PC does what is done for each vertex of a scene and is easy in software: transform, lighting, clipping, culling. The FPGA does what is done for each triangle and each
pixel: setup, depth, textures, fog, blending. What goes between them is small: vertices in screen space, and indices.

**Fixed function.** There are no shaders. A pixel goes through one pipeline, and registers switch its steps on and off.

**The model comes first.** A reference model in Python says what is drawn. A feature is written there, then in SystemVerilog, and the tests compare the two down to every word written to memory. So a picture can be checked without
trusting the hardware, and a program can run without a board. The model's own arithmetic is checked against exact fractions, since a model and a design can agree and both be wrong.

**Exact where it shows.** Which pixels a triangle covers is exact: no gaps and no pixel drawn twice between neighbours. The values in between, colour, depth and texture coordinates, have a small, stated tolerance.

**Memory is the scarce thing, not logic.** One 16-bit SDRAM serves the picture, the textures and the display. That is why the depth buffer is inside the FPGA, why textures go through a cache, and why hidden pixels are thrown out
before they fetch anything.

**The design does not know its board.** Pins, clocks and the DVI output stage are in a thin wrapper, `boards/ulx3s/`; all the rest, `rtl/`, is independent of it.

**A target is relaxed before anything is optimised for it.** The system clock is 83 MHz and not 100, so that the effort goes to what is missing.

## Building blocks

![The building blocks](diagrams/overview.svg)

Blue is inside the FPGA.

| Block | What it does | More |
| --- | --- | --- |
| Library on the PC | takes meshes and draw calls, prepares vertices, sends batches | [graphics-api.md](graphics-api.md) |
| Link and registers | USB serial, or a faster FT232H breakout. The FPGA is a set of registers; commands are writes to them | [command-stream.md](command-stream.md), [ft232h-link.md](ft232h-link.md) |
| Rasteriser | triangles to pixels: setup, depth, textures, fog, blending | below, and [rasteriser.md](rasteriser.md) |
| 2D unit | fills and copies rectangles, for clearing a picture and for images | [gateware.md](gateware.md#the-2d-accelerator) |
| SDRAM, 32 MB | pictures and textures. An arbiter shares it, the display first | [gateware.md](gateware.md#who-uses-the-sdram) |
| Display | reads one picture 60 times a second and sends it as DVI | [gateware.md](gateware.md#blocks-and-clocks) |

A frame goes through them like this:

1. The program begins a pass and gives draw calls: this mesh, with this state, these textures, this transform.
2. The library transforms and clips the vertices of the whole pass, drops the triangles that face away, and cuts the rest into batches of up to 256 vertices.
3. A batch goes over the link: the state that has changed, the vertices, each once, then indices that make triangles of them.
4. The rasteriser draws each triangle as it completes, into a picture that is not on the screen.
5. When all is drawn, the display goes on to that picture at the start of its next refresh, so nothing tears.

## The triangle rasteriser

It is an **immediate-mode** renderer: a triangle is drawn when it arrives, in the order sent, and then forgotten. Nothing of the scene is kept in the FPGA. The depth buffer decides what is in front. The other way is to
collect the scene first and draw it tile by tile, as the sibling project [pvrfpga](https://github.com/sigman78/pvrfpga) does on the same board.

What follows from that:

- **A scene may have any number of triangles.** They cost time and no memory.
- **Order is free for opaque things and matters for the rest.** The program draws translucent triangles last, from far to near.
- **Pixels that are covered later were drawn for nothing.** Drawing from near to far helps: a hidden pixel is found out before its texture is read, and costs one clock.
- **The depth buffer must be there for the whole picture,** at any time. It takes 75 of the FPGA's 208 block RAMs, and it is what sets the size of the picture.
- **A change of state waits** until the triangles before it are drawn. Draw calls with the same state are best made one after another: they then share batches.

A triangle goes through these steps. All of them work at once, on different triangles and pixels:

| Step | What happens | More |
| --- | --- | --- |
| Primitive assembly | takes three vertices from the vertex buffer, by index: list, strip or fan | [triangle-setup.md](triangle-setup.md) |
| Triangle setup | the exact edges, and how each attribute changes per row and per pixel | [triangle-setup.md](triangle-setup.md) |
| Rows and pixels | walks the pixels inside the edges, one a clock | [rasteriser.md](rasteriser.md) |
| Depth test | drops what is hidden | [rasteriser.md](rasteriser.md) |
| Texture | divides for perspective, picks the mip level, filters; a second time for trilinear or a second texture | [texturing.md](texturing.md) |
| Colour | combines textures with the vertices' colour, fog, alpha test | [colour-and-alpha.md](colour-and-alpha.md) |
| Output | blends with what is there, dithers to 16 bits, writes | [colour-and-alpha.md](colour-and-alpha.md) |

There is one way to send a triangle, vertices and indices. A second format would be a second path to keep right.

## The API

Three levels, each built on the one below:

| Level | What a program sees | For |
| --- | --- | --- |
| `gpu.py` | devices, buffers, textures, pipelines, passes and draw calls, in the style of today's graphics interfaces. Meshes of any size | programs |
| `raster.py`, `gfx.py` | the units' state and commands: `blend()`, `texture()`, `draw_batch()`; `fill()`, `copy()` | tests, demos, trying out hardware |
| registers | addresses and bits | the reference for both |

The API is not immediate mode in the sense of old OpenGL: there is no call for each vertex. A pass collects its draw calls and is worked out at once, which is what makes Python fast enough.

A program asks for what it wants. What the FPGA cannot do, the library does on the PC, does nearly, or reports as missing: it does not leave it out in silence. ([graphics-api.md](graphics-api.md#who-does-what))

## Limits of the design

| Limit | Why | Reference |
| --- | --- | --- |
| Pictures of 320x240, shown at twice the size | the depth buffer has 76,800 words, and there is no block RAM for four times that | LIM-02, TGT-04 |
| 16 bits a pixel, RGB565, and 16 bits of depth | a memory word is a pixel | TGT-01, DEP-01 |
| Textures up to 256x256, sides that are powers of two | the division for each pixel gives 8 bits of texel. The library resizes others | LIM-09 |
| One pixel a clock at most; less with trilinear filtering or two textures | one texture unit, which a pixel visits up to four times | LIM-11, SPD-10 |
| 256 vertices a batch | enough: larger ones would hardly save anything on the meshes measured. The library cuts meshes up | LIM-08 |
| Small triangles cost 143 to 196 clocks each | edge setup has one divider, which does its divisions in turn | SPD-04 |
| Nothing is kept on the card but textures | vertices are in screen space, so they are sent again for every frame, and the link and the PC count | CMD-07 |
| No stencil, no anti-aliasing, no alpha in the picture | memory: each needs bits for every pixel | TGT-15, TGT-19, TGT-20 |

Decided against, not only missing:

| What | Why |
| --- | --- |
| Transform, lighting, viewport and clipping to the view in the FPGA (GEO-19 to GEO-21) | this is a unit with triangle setup, not one with transform and lighting |
| The registers of Glide, the Voodoo's interface (CMD-09) | a possible later project; it would shape the interface around old software |
| Sorting translucent triangles (BLD-14) | the program knows its scene; the FPGA sees one triangle at a time |
| Tuning for one game | a change is justified and measured on more than Quake frames |

What is there and what is not, item by item, is in [gpu-spec.md](gpu-spec.md); what is open, in [plan.md](plan.md).

## How it is kept right

- **Tests** (cocotb, Verilator) give the same register writes to the model and to the design and compare every memory access. The whole system is simulated as well, with the test in the place of the PC and the monitor.
- **Proofs** (SymbiYosys) for the parts where a rare case hides: the SDRAM's timing, FIFOs, edges, divisions.
- **Rules between modules** are written as checks that a proof assumes and every simulation tests.
- **On the board** a program draws random triangles, reads the memory back and compares it with the model.

[gateware.md](gateware.md#the-model-the-tests-and-the-rules-between-modules) has more of it.

## Read on

| To know | Read |
| --- | --- |
| how the FPGA is put together: clocks, memory, register bus, 2D unit, tests | [gateware.md](gateware.md) |
| how the rasteriser works inside | [rasteriser.md](rasteriser.md), [triangle-setup.md](triangle-setup.md), [texturing.md](texturing.md), [colour-and-alpha.md](colour-and-alpha.md) |
| how to write a program for it | [graphics-api.md](graphics-api.md), [command-stream.md](command-stream.md) |
| what it can do, exactly | [gpu-spec.md](gpu-spec.md) |
| how fast it is, and why | [performance.md](performance.md) |
| what a word means here | [glossary.md](glossary.md) |
