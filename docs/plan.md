# What is open

What could come next, by subject. What the project is for, how it goes about it and what is out of scope is in [design.md](design.md); what is built, item by item, in [gpu-spec.md](gpu-spec.md).
Items with a reference are in the latter. None is scheduled.

## Triangles a second (SPD-08: 10,000 a frame)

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

## Pixels and picture size

| Item | State |
|---|---|
| A 640x480 target with its depth buffer (TGT-04, DEP-07) | The depth buffer is 75 block RAMs; four times that does not fit, so it moves to the SDRAM or drawing goes in bands. On a larger target nothing is drawn beyond the buffer while the depth test is on, silently (DEF-09) |
| More than a pixel a clock (SPD-10) | Nothing designed |
| A second sampler, for trilinear at a pixel a clock | Would read through the cache's second ports. Needs two places for a block, or a fall-back to two visits |
| A 2-way texture cache | Bought little with one visit (model, `sim/models/cache_study.py`). To be measured again with trilinear |
| Walking a triangle block by block | Fewer fetches for large textures. Count them on the model (`CachedRasterModel`) before any hardware |

## Missing features

In the order proposed:

| Reference | What |
|---|---|
| BLD-11 | Configurable blend factors, only if something needs a combination that no blend mode gives |
| DEP-08, DEP-12 | Depth bias, constant and by slope; the choices are written down in [gpu-spec.md](gpu-spec.md). `sw/host/gpu.py` does it on the PC |
| TEX-17 | Separate filters for enlarging and reducing |
| SHD-03, SHD-04, GEO-08 | Flat colour from the first vertex; a stated vertex format (parked); drawing without indices |
| TGT-09, TGT-18 | Drawing into a texture with alpha; a stipple pattern |
| CMD-06, CMD-07 | Several state items in a command; packets and a command FIFO |

The "No?" items in [gpu-spec.md](gpu-spec.md) wait for the user's answer. Also asked about and not built: **the model as a stand-in for the board** (a `--sim` switch in the programs, with a window, stopping after a triangle, showing overdraw).

## Defects

| Reference | What |
|---|---|
| DEF-01, DEF-05, DEF-07 | Serial line only: a long memory block behind a very long drawing overflows the FIFO; many long copies outlast the reply's time limit; flow control is by replies |
| DEF-02 | Two `Raster` or `Gfx` objects on a link, or a reset under one: the PC's copy of the registers goes stale |
| DEF-03, DEF-04, DEF-13 | No packet layer: a lost, broken or left-over byte can turn into false writes, and nothing flags a bad stop bit |
| DEF-08 | A filtered pixel at a clamped edge may fetch a cache block for nothing |

## Checks and tools

- Every run of the rasteriser's tests uses the same random seeds; a seed offset and shrinking of a failing list of draws are not there.
- `rast_cache` and the engine's pixel count have no proof.
- Deliberate faults are made by hand and not kept; no mutation runner.
- `raster.py check` on the board compares memory words, not the counters of `stats()`.
- The rasteriser's memory stand-in is Python in every clock (slow).
- Small and cheap: `Raster.stats()` in one round trip; `make_levels` with one triangle a level; flushing an address range of the texture cache and not all of it.

## Where it came from

- [archive/plan.md](archive/plan.md): the roadmap.
- [archive/goal-10k-tris.md](archive/goal-10k-tris.md): the 10,000 budget.
- [archive/review-2026-12-19.md](archive/review-2026-12-19.md), [archive/speedup-loop.md](archive/speedup-loop.md), [archive/draw-calls.md](archive/draw-calls.md): review, faster loop, host bridge.
- [hist/2026-12-30-triangles-without-pixels.md](hist/2026-12-30-triangles-without-pixels.md): SPD-12.
