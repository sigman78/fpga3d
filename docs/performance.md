# Speed

What the design does in numbers, and how to measure it. "RTL" is the design simulated cycle by cycle (Verilator); "board" is the ULX3S. A number keeps the date it was taken: those not from
2026-12-30 have not been measured again, and the design has changed since.

## Clock and size

| 2026-12-30 | |
| --- | --- |
| System clock | 83.33 MHz (500 MHz / `SYS_DIV` 6); a refresh of the screen (59.52 Hz, 16.8 ms) is 1.4 million clocks |
| Timing | the default seed, 15, allows 93.0 MHz with the standard tools ([timing-notes.md](timing-notes.md)) |
| LUT4 | 29,631 of 83,640 as placed (35%): 19,347 of logic, the rest carry chains and small memories |
| Flip-flops | 19,463 |
| Block RAMs | 175 of 208 |
| Multipliers | 45 of 156 |

## Clocks a pixel

The rules that the RTL test `speed` (`sim/cocotb/test_rasteriser.py`) holds the design to, with a memory that keeps up:

| Kind of drawing | Clocks a pixel |
| --- | --- |
| One colour, smooth colour, dithered; a filtered texture; perspective, colour in perspective too; any colour or texture combine | 1 |
| Trilinear filtering | 1 more |
| A second texture | 1 more |
| Trilinear filtering of the second texture | 1 more |
| A pixel hidden by the depth test | 1 at most: no visit to a texture, no texels fetched |

On top come 4 clocks of preparation a row (less where the pixels before them are still busy), the wait for texels, and setup. Clearing depth takes 1,024 clocks. A visible pixel with all four
texture visits takes 4.8 clocks with everything around it, a hidden one 1.1 to 1.2 (RTL, 2026-12-29). A texture cache miss fetches a block of 64 words in 92 clocks (board; `make replay` is set
to this).

With the SDRAM in the way, full screens, **board** (before the depth test moved in front of the texture):

| Drawing | Clocks a pixel | Million pixels a second | Date |
| --- | --- | --- | --- |
| Opaque | 1.11 | 75 | 2026-12-20 |
| Blended (over or additive) | 2.59 | 32 | 2026-12-20 |
| Textured, opaque (RGB565) | 1.12 | | 2026-12-21 |
| Cut-out (ARGB1555) with alpha test | 1.06 | | 2026-12-21 |
| Blended by the texture's alpha with alpha test "greater than 0" | 1.67 | | 2026-12-21 |

A blended pixel is a read and a write of the SDRAM, in batches of 56 pixels (`BLEND_FIFO` 64). A blended triangle's pixels are in the memory before the next one starts, so small blended
triangles pay about 50 clocks each.

## Clocks a triangle

Setup is two stages that work on two triangles: primitive assembly, then edge and attribute setup. A triangle is set up while the one before it is drawn, so small triangles in a row cost what
the slower stage takes. **RTL, 2026-12-30**, clocks for each further small triangle:

| Depth only | With colours | With everything | Three of four culled, depth only | The same with everything |
| --- | --- | --- | --- | --- |
| 143 | 167 | 196 | 60 | 155 |

The second stage is the slower one unless most triangles are culled; edge setup takes 111 to 150 clocks of it, mostly in its divisions. A triangle by itself goes through both stages in turn. A change of render state waits for all triangles on their way.

**Board, 2026-12-30**, `scripts/bench_grid.py`, 450 small triangles again and again for half a second, with the display on, thousands of triangles a second (and how much of the time the FPGA is busy):

| | FT232H, list | FT232H, strips | Serial line, list | Serial line, strips |
| --- | --- | --- | --- | --- |
| Depth only | 471 (96%) | 471 (96%) | 28 (11%) | 50 (19%) |
| With colours | 407 (94%) | 408 (94%) | 24 (10%) | 37 (15%) |
| With colours and a texture | 372 (89%) | 372 (89%) | 17 (8%) | 22 (10%) |
| That in perspective, with mip levels | 351 (87%) | 352 (87%) | 15 (8%) | 19 (10%) |

Over the FT232H the FPGA is the limit, so a list is as fast as strips; over the serial line the bytes are. With the display off (`--no-display`) it is 2 to 5% more. FT232H rates in older entries of `hist/`
were taken over a few milliseconds, and the link answers in steps of 1 ms: they can be too low by about a tenth.

The demo (`raster.py demo`, 103 triangles and 109,900 pixels a frame) keeps it busy for 2.76 ms a frame.

The library culls on the PC, but many triangles that are sent cover no pixel's centre. Counted with the reference model's edge setup, 2026-12-30, mean of a frame:

| | terrain | knot | boxes | quake | quake heaviest |
| --- | --- | --- | --- | --- | --- |
| Triangles sent | 2,351 | 5,488 | 2,145 | 1,069 | 4,882 |
| Rejected early in edge setup (no row, or no area) | 101 | 92 | 57 | 134 | 1,230 |
| Set up in full, then no pixel | 203 | 405 | 63 | 207 | 1,169 |
| Together | 13% | 9% | 6% | 32% | 49% |

## The link

| FT232H, board, 2026-12-28 | |
| --- | --- |
| Into the FPGA, at its pins | 14.8 MB/s |
| Into the SDRAM | 12.9 MB/s (`make replay` takes 6.5 clocks a byte) |
| Back | 6.5 MB/s |

The serial port at 3 Mbaud carries 0.3 MB/s at most. Behind the FT232H are 32 KB of FIFO and 2 KB in the link itself. A vertex is 6 to 30 bytes, an index 2; a register write is 7 bytes, a word
of a block write 2. The host bridge takes a word in about 7 clocks (2026-12-30), faster than the link brings one. See [ft232h-link.md](ft232h-link.md).

## Workloads

`sw/host/workloads.py`, so that no choice rests on one program. Each is drawn at 320x240 from 8 views. The Quake 2 level (`sim/replay/capture.py`) adds 24 frames along a route and the
heaviest one on it.

| Workload | Triangles before culling | What it stands for |
| --- | --- | --- |
| `terrain` | 18,432 | a large mesh in one draw, near and far at once, a texture that repeats beyond the range of a vertex's u and v |
| `shuffled` | 18,432 | the same in random order: the worst case for a vertex buffer |
| `optimized` | 18,432 | that after `mesh.optimize`, as a program would load it |
| `knot` | 12,000 | a smooth closed mesh of 6,000 vertices, colours and no texture; half faces away |
| `strips` | 12,000 | the same as triangle strips |
| `boxes` | 4,800 | 400 small objects with sharp edges: a draw call, a transform and one of four textures each |
| `quake` | | a game level: many small draws, two textures a pixel, few shared vertices |

**`make replay`, RTL, 2026-12-30**, link 6.5 clocks a byte, means over a workload's frames. "Frame" is from the first byte to the last pixel; "busy" is how long of that the rasteriser works.
"Prepare" and "send" are the library's time on the PC without a link.

| Workload | Triangles | Vertices a triangle | Batches | Bytes a triangle | Prepare, ms | Send, ms | Frame, ms | Busy, ms |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| terrain | 2,351 | 1.14 | 11 | 31.0 | 4.8 | 1.2 | 8.47 | 6.49 |
| shuffled | 2,351 | 2.91 | 27 | 70.0 | 11.9 | 2.7 | 13.02 | 6.55 |
| optimized | 2,351 | 0.93 | 9 | 26.4 | 2.9 | 1.0 | 8.16 | 6.49 |
| knot | 5,488 | 0.66 | 14 | 15.3 | 2.8 | 1.3 | 14.44 | 12.81 |
| strips | 5,488 | 0.66 | 14 | 11.6 | 3.1 | 1.1 | 14.43 | 12.80 |
| boxes | 2,145 | 2.03 | 20 | 50.7 | 6.1 | 1.7 | 9.11 | 6.05 |
| quake, 24 frames | 1,069 | 1.45 | 80 | 41.7 | 2.9 | 1.7 | 7.89 | 6.72 |
| quake heaviest | 4,882 | 1.44 | 251 | 40.3 | 7.8 | 5.9 | 20.56 | 15.40 |

**The same frames on the board, 2026-12-30**, seed 1: from the first draw call until the FPGA has drawn the frame, nothing overlapping. (`shuffled` was measured while the PC was also running tests.)

| ms | terrain | shuffled | optimized | knot | strips | boxes | quake, 24 frames | quake heaviest |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Frame | 14.9 | 28.7 | 12.7 | 19.4 | 20.0 | 23.5 | 14.5 | 33.4 |
| FPGA busy | 6.3 | 6.4 | 6.3 | 13.1 | 13.1 | 6.1 | 6.7 | 15.2 |

**How far meshes share vertices**, vertices a triangle before culling and clipping, 2026-12-30 (counted on the PC):

| Mesh | At best | Cut at 256, order as given | 256, after `optimize` | 512, after `optimize` |
| --- | --- | --- | --- | --- |
| Terrain of 64 x 64 cells, row by row | 0.52 | 0.68 | 0.58 | 0.58 |
| The same in random order | 0.52 | 2.92 | 0.59 | 0.56 |
| 400 boxes with sharp edges | 2.00 | 2.00 | | |
| All models of the Quake 2 demo | 0.84 | 0.89 | 0.85 | |

A larger vertex buffer than 256 would bring next to nothing on these.

## Where a frame's time goes

Three things take time: the PC (prepare and send), the link, and the rasteriser. The link and the rasteriser work at once. From the table above, the link's share being triangles x bytes a
triangle x 6.5 clocks (derived, not measured):

| ms | PC | Link | Rasteriser | Largest |
| --- | --- | --- | --- | --- |
| terrain | 6.0 | 5.7 | 6.5 | all three close |
| shuffled | 14.6 | 12.8 | 6.6 | PC, then link |
| optimized | 3.9 | 4.8 | 6.5 | rasteriser |
| knot, strips | 4.1, 4.2 | 6.6, 5.0 | 12.8 | rasteriser |
| boxes | 7.8 | 8.5 | 6.1 | link |
| quake, 24 frames | 4.6 | 3.5 | 6.7 | rasteriser |
| quake heaviest | 13.7 | 15.4 | 15.4 | link and rasteriser |

`Device.present` lets the PC prepare a frame while the FPGA draws the one before, where a frame would else be late ([graphics-api.md](graphics-api.md)). **The Quake ride on the board,
2026-12-30:** 59.6 frames a second, 98.4% on time; the rasteriser busy 6.0 ms of a frame at the median, 15.5 ms in the worst.

The limits, in order, for what is measured here:

1. **The PC.** In 5% of the ride's frames it alone needs longer than a refresh to prepare and send (board, 2026-12-30). Meshes in a bad order cost it most: `mesh.optimize` at loading.
2. **Bytes on the link.** Sharing vertices is what keeps them down: `shuffled` against `optimized`.
3. **Triangle setup**, for meshes of small triangles: 143 to 196 clocks each, edge setup first.
4. **Texture visits**, for large textured triangles: a clock each, two to four a pixel with two textures. Then cache misses (92 clocks a block) and rows (4 clocks each).

Not limits (board, Quake level, 2026-12-29): writing colours to the SDRAM (switched off: 0.1 ms less), register writes and state (2% of the bytes).

## How to measure

**Without a board: `make replay`.** It captures the workloads' register writes and draws them on the RTL behind the real host bridge.

```bash
make replay                                        # the six workloads
make replay PAK=path/to/quake2/baseq2/pak0.pak     # and the Quake 2 level
make replay REPLAY="terrain knot --link 0"         # some of them; 0: nothing to wait for on the link
```

It also prints a digest of the pixels written: the same digest for two designs means the same pixels in the same order. Simpler than the board: each frame starts with an empty texture cache,
the textures' words are made up, and the memory answers every read after the same time.

**On the board**, the rasteriser counts (`Raster.stats()`, `clear_stats()`; `Presented.counters`; registers in [command-stream.md](command-stream.md)):

| Counter | |
| --- | --- |
| `triangles` | started |
| `pixels` | walked inside the surface |
| `written` | of those, the ones that went to the memory |
| `fetched` | blocks of 64 texture words |
| `clocks` | clocks in which the rasteriser was busy: not the time it waits for the link or the PC. 32 bits: round after 51 s of busy time |
| `cache_clocks` | of those, waiting for texture words |

```bash
python scripts/bench_grid.py --link ft245                           # triangles a second, four kinds of drawing, list and strips
python sw/host/raster.py --link ft245 demo --frames 600             # busy ms a frame, clocks a pixel all told, cache waits
python sw/host/walk.py PAK --link ft245 --route sw/host/routes/demo1.txt   # the ride: frames a second, on time, busy, input latency
python sw/host/walk.py PAK --link ft245 --bench 60                  # frame times at 60 places, with each filter
```

Over the serial port, leave `--link ft245` out.

## Where it came from

- [archive/goal-10k-tris.md](archive/goal-10k-tris.md): the budget for 10,000 triangles a frame.
- [archive/draw-calls.md](archive/draw-calls.md): the workloads, shared vertices.
- [hist/2026-12-30-setup-in-two-stages.md](hist/2026-12-30-setup-in-two-stages.md): clocks a triangle and the board's triangle rates.
- [hist/2026-12-29-where-the-time-goes.md](hist/2026-12-29-where-the-time-goes.md), [hist/2026-12-29-depth-test-first.md](hist/2026-12-29-depth-test-first.md): a frame taken apart; hidden pixels.
- [hist/2026-12-30-late-frames.md](hist/2026-12-30-late-frames.md), [hist/2026-12-30-frames-side-by-side.md](hist/2026-12-30-frames-side-by-side.md): late frames and the cure.
- [hist/2026-12-30-triangles-without-pixels.md](hist/2026-12-30-triangles-without-pixels.md): triangles that draw nothing.
