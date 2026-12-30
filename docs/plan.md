# Plan

What the project holds to and what is open; what is built is in [design.md](design.md) and [gpu-spec.md](gpu-spec.md).

## Scope

A 3D rasteriser of the 3dfx Voodoo 1's class for the ULX3S (ECP5-85F), with a Python library on the PC, built step by step as a way to learn SystemVerilog, simulation and formal verification.

- **Voodoo-class, not a Voodoo clone:** its kind of features behind our own register interface.
- **The PC** transforms, lights and clips; **the FPGA** takes vertices in screen space and indices, does triangle setup and draws.
- **Output:** DVI, 640x480 at 60 Hz; drawing at 320x240, pixel-doubled.
- **The Quake 2 level** ([graphics-api.md](graphics-api.md)) shows what the renderer can do. It does not become a game (decided on 2026-12-29 by the user); a game to be played would be written in C or C++.

Out of scope:

| What | Why |
|---|---|
| Transform and lighting, viewport, clipping to the view in the FPGA (GEO-19 to GEO-21) | Decided against by the user: this is a setup-class unit, not a T&L one |
| Register compatibility with Glide (CMD-09) | A possible later project; it would shape the interface around old software |
| Sorting translucent triangles (BLD-14) | The program knows its scene; the FPGA sees one triangle at a time |
| Tuning hardware or interface for Quake | Hardware and interface stay general; a change is justified and measured on more than Quake frames |

## Principles

- **The model comes first.** `sim/models/raster_model.py` and `sim/models/blit_model.py` say what is drawn; the hardware is tested against them down to the memory writes, so a picture can be checked without trusting the hardware.
- **The model is checked too,** against `sim/models/exact_setup.py` in exact fractions, since model and hardware can agree and both be wrong.
- **Edges are exact, interpolated attributes are within 1 in the last bit** of the exact ones. So which pixels a triangle has never depends on rounding, and setup may use a reciprocal.
- **One way to send a triangle:** vertices and indices. A second format is a second path to keep right.
- **Rules between modules are checked** (`rtl/common/promise.sv`: assumed in the proof, asserted in simulation), or a proof says nothing about the whole.
- **Memory bandwidth and wires limit the design, not logic.** One 16-bit SDRAM serves colour, textures and the display, and the depth buffer and texture cache take most of the block RAM.
- **Portable core, thin board wrapper:** `rtl/` is board-independent, `boards/ulx3s/` holds pads, PLLs and constraints, so another board replaces one directory.
- **Relax a target before optimising for it.** The system clock is 83.33 MHz and not 100 so that effort goes to what is missing; it is raised when something needs the speed.
- **Every capability change updates [gpu-spec.md](gpu-spec.md)** and `RAST_CAPS` where a program can tell ([command-stream.md](command-stream.md)): features come from that list.
- **The fast tools are a choice** (`FAST=1`), never the default, so that a build does not depend on patched tools ([timing-notes.md](timing-notes.md)).

## Open work

Items with a reference are in [gpu-spec.md](gpu-spec.md). None is scheduled.

### Triangles a second (SPD-08: 10,000 a frame)

Open: whether the goal is 60 or 30 frames a second (139 or 278 clocks a triangle). Small triangles in a row take 143 clocks each with depth only and 196 with everything on (2026-12-30, [performance.md](performance.md)).

| Item | State |
|---|---|
| Culled and empty triangles taken out earlier (SPD-12) | **Postponed** (2026-12-30, by the user). The library culls on the PC, so no culled triangle reaches the board. Open is who drops the 6 to 49% of sent triangles that cover no pixel, PC or FPGA or each a part |
| A faster host bridge | It takes a word in about seven clocks. Proposed (one module), not decided |
| Edge setup | One serial divider does its divisions in turn |
| Vertex buffer and assembly | The buffer is read 16 bits at a time |
| A third setup stage (edge, attribute apart) | About half as much again in a scratch version; needs four banks in place of two halves |
| No wait for the pipeline to empty after a triangle | Depth is read before texturing and written at the end, so it needs a list of the pixels under way, or triangles that do not overlap |
| A row's preparation | Four clocks beside its pixels |
| Pixels left and right of the target (DEF-11) | A clock each. The library clips to the view; in the FPGA the interpolants would have to jump |
| Counters that split busy time between setup and pixels | Wanted before choosing among the above |

A box test on the PC would gain 1 to 4% on general meshes, 18% on the heaviest Quake view; the mip filter would then have to be chosen first.
The library keeps 1/w at 20 bits.

### Pixels and picture size (phase 7)

| Item | State |
|---|---|
| A 640x480 target with its depth buffer (TGT-04, DEP-07) | The depth buffer is 75 block RAMs; four times that does not fit, so it moves to the SDRAM or drawing goes in bands. On a larger target nothing is drawn beyond the buffer while the depth test is on, silently (DEF-09) |
| More than a pixel a clock (SPD-10) | Nothing designed |
| A second sampler, for trilinear at a pixel a clock | Would read through the cache's second ports. Needs two places for a block, or a fall-back to two visits |
| A 2-way texture cache | Bought little with one visit (model, `sim/models/cache_study.py`). To be measured again with trilinear |
| Walking a triangle block by block | Fewer fetches for large textures. Count them on the model (`CachedRasterModel`) before any hardware |

### Missing features

In the order proposed there:

| Reference | What |
|---|---|
| BLD-11 | Configurable blend factors, only if something needs a combination that no blend mode gives |
| DEP-08, DEP-12 | Depth bias, constant and by slope; the choices are written down there. `sw/host/gpu.py` does it on the PC |
| TEX-17 | Separate filters for enlarging and reducing |
| SHD-03, SHD-04, GEO-08 | Flat colour from the first vertex; a stated vertex format (parked); drawing without indices |
| TGT-09, TGT-18 | Drawing into a texture with alpha; a stipple pattern |
| CMD-06, CMD-07 | Several state items in a command; packets and a command FIFO |

The "No?" items there wait for the user's answer. Also asked about and not built: **the model as a stand-in for the board** (a `--sim` switch in the programs, with a window, stopping after a triangle, showing overdraw).

### Defects

| Reference | What |
|---|---|
| DEF-01, DEF-05, DEF-07 | Serial line only: a long memory block behind a very long drawing overflows the FIFO; many long copies outlast the reply's time limit; flow control is by replies |
| DEF-02 | Two `Raster` or `Gfx` objects on a link, or a reset under one: the PC's copy of the registers goes stale |
| DEF-03, DEF-04, DEF-13 | No packet layer: a lost, broken or left-over byte can turn into false writes, and nothing flags a bad stop bit |
| DEF-08 | A filtered pixel at a clamped edge may fetch a cache block for nothing |

### Checks and tools

- Every run of the rasteriser's tests uses the same random seeds; a seed offset and shrinking of a failing list of draws are not there.
- `rast_cache` and the engine's pixel count have no proof.
- Deliberate faults are made by hand and not kept; no mutation runner.
- `raster.py check` on the board compares memory words, not the counters of `stats()`.
- The rasteriser's memory stand-in is Python in every clock (slow).
- Small and cheap: `Raster.stats()` in one round trip; `make_levels` with one triangle a level; flushing an address range of the texture cache and not all of it.

## Done

| Phase | What | When (2026-12) |
|---|---|---|
| 0 | Toolchain, first bitstream on the board | 18 |
| 1 | DVI output, test pattern | 18 |
| 2 | Serial host link and register bus, first proofs | 18 |
| 3 | SDRAM controller, self-test, framebuffer | 19 |
| 4 | 2D accelerator | 19 |
| 5 | Triangles with a depth buffer | 19 |
| 6 | Shading, textures, perspective, mip levels, trilinear, fog, texture cache, alpha blending | 19, 20 |
| 7, in part | SDRAM textures behind a cache; the FT232H link | 19, 28 |
| | Triangle setup and the vertex buffer in the FPGA | 20, 21 |
| | Depth state, blend modes, scissor, clamp, capability register | 20, 21 |
| | Two textures, vertex alpha, colour combine, colour in perspective | 22 |
| | Graphics interface, the Quake 2 level, depth test before texturing | 29 |
| | Shared vertices, one triangle format, setup in two stages, start screen | 30 |

## Where it came from

- [archive/plan.md](archive/plan.md): the roadmap.
- [archive/goal-10k-tris.md](archive/goal-10k-tris.md): the 10,000 budget.
- [archive/review-2026-12-19.md](archive/review-2026-12-19.md), [archive/speedup-loop.md](archive/speedup-loop.md), [archive/draw-calls.md](archive/draw-calls.md): review, faster loop, host bridge.
- [hist/2026-12-30-triangles-without-pixels.md](hist/2026-12-30-triangles-without-pixels.md): SPD-12.
