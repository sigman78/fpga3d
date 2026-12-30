# Plan

A Voodoo-class 3D rasteriser for the ULX3S (ECP5-85F), built step by step as a way to learn
SystemVerilog, simulation and formal verification. This file is the working plan; it grew out of
an earlier outline and replaces it. Progress is logged in `worklog.md`.

## Scope

- **Voodoo-class, not a Voodoo clone.** Same feature set as a 1996 SST-1 (Gouraud, perspective-correct
  texturing, bilinear filtering, Z-buffer, alpha blend, fog, RGB565 output) behind our own register
  interface. Register compatibility with real Glide software is a possible later project, not a goal.
- **Triangle setup in the FPGA** since 2026-12-20: the PC transforms, clips and lights, and sends
  vertices. (The plan began with setup on the host, as on the Voodoo 1. Until 2026-12-30 the PC could still do it.)
- **Output:** 640×480 @ 60 Hz DVI over the GPDI connector. Rendering starts at 320×240, pixel-doubled.
- **Portable core, thin board wrapper.** Everything in `rtl/` is board-independent;
  `boards/ulx3s/` holds pads, PLLs and constraints, so a later custom board only replaces that directory.

## Tooling

| Job | Tool |
| --- | --- |
| Synthesis | yosys with the `slang` SystemVerilog frontend, `synth_ecp5` |
| Place and route, bitstream | nextpnr-ecp5, ecppack |
| Lint and fast simulation | Verilator, C++ harness (SDL2 window from Phase 1) |
| Unit tests | cocotb on Verilator, run by pytest |
| Formal | SymbiYosys with yices, same `slang` frontend |
| Programming | openFPGALoader |

All of it is pinned and repo-local (`.tools/`, `.venv/`); see the top-level `README.md`.

## Roadmap

Each phase ends with something visible on the board and a set of tests that stay green afterwards.

| # | Phase | Done when |
| - | ----- | --------- |
| 0 | Toolchain | `make check` passes, bitstream builds and runs on the board |
| 1 | Video output | 640×480 test pattern in the Verilator SDL window and on a monitor; `video_timing` formally proven |
| 2 | Host link and formal basics | PC reads and writes FPGA registers over UART; FIFO and UART proven with SymbiYosys |
| 3 | SDRAM and framebuffer | Image uploaded from the PC is stored in SDRAM and scanned out tear-free; SDRAM timing rules proven |
| 4 | 2D accelerator | The FPGA fills, outlines and copies rectangles on command; sprites move over a background at 60 frames a second; RTL makes the same memory accesses as the reference model |
| 5 | First triangles | Turning flat-shaded, depth-buffered solids at 320×240; RTL makes the same memory writes as the reference model |
| 6 | Voodoo-era features | Gouraud, perspective-correct textures, bilinear filter, mip levels, alpha blend, fog, dithering |
| 7 | Scale-up | 640×480 native, textures in SDRAM with a block-RAM cache, faster host link, more pixels per clock |

### Changes from the original outline

1. **Host link moved ahead of SDRAM** (phases 2 and 4 of the outline merged into Phase 2). A register
   peek/poke channel is the debug port for everything after it, and UART plus FIFO are the natural
   first formal targets anyway.
2. **Formal starts in Phase 1** on `video_timing`, which is a pair of counters and a good first proof,
   instead of waiting for a separate formal phase.
3. **Golden model before RTL** from Phase 4 on. Fixed-point formats, fill rule and rounding are written
   down and implemented in Python first; the RTL is then tested against it. Python rather than C++
   because it plugs straight into cocotb and has arbitrary-width integers.
4. **Layout:** board files live in `boards/ulx3s/` rather than `constraints/` plus `rtl/top_ulx3s.sv`.
5. **Tooling:** `uv` and its Python interpreter are repo-local too, so the host needs only `curl`,
   `g++`, `make` and (from Phase 1) `libsdl2-dev`.
6. **Dithering added** to Phase 6. It is cheap and a large part of the 16-bit Voodoo look.
7. **A 2D accelerator before the triangles** (Phase 4; the later phases moved up by one). Filling
   and copying rectangles needs the same things a rasteriser does, in a simpler setting: commands
   in registers, clipping, address arithmetic, runs of memory accesses, and a reference model
   that the hardware is compared with access by access.

8. **Mip levels added to Phase 6, and an order for what is left of the textures** (decided with
   perspective, 2026-12-19): perspective, then mip levels in the texture store as it is, then a
   faster serial line, then the cache that takes textures from the SDRAM on demand. The first two
   change what is drawn and the cache must not, so with the cache last it can be checked against a
   model that no longer moves; and a cache needs mip levels to work at all, since without them a
   texture seen small is read all over.

### Things to keep in mind

- **Memory bandwidth is the real limit, not logic.** One 16-bit SDRAM has to serve colour, depth and
  texture traffic, and block RAM totals 208 × 18 kbit, less than one 640×480×16 frame. The
  roadmap deals with this in stages: Z-buffer in block RAM at 320×240 (Phase 5), textures in block
  RAM (Phase 6), then SDRAM textures with a cache and band rendering (Phase 7).
- **UART is enough until Phase 7.** (Since 2026-12-28 there is the FT232H link too, 14.8 MB/s: `ft232h-link.md`.) At 3 Mbaud a 320×240 frame upload takes about half a second and
  roughly 3000 triangles per second fit down the link.
- **Formal in the open-source flow** is built around immediate `assert`/`assume`/`cover` in clocked
  blocks with `$past`. Treat SVA sequence and property syntax as something to try, not rely on.
- **SDRAM part depends on the board batch** (table at the end of `board/ulx3s-manual.md`): most
  boards carry a 32 MB IS42S16160G-7, some a 64 MB AS4C32M16SB. This board has the IS42S16160G; the
  controller's timing figures are the worst case over both, so only the address width would differ.

## Immediate steps

Phase 0 is closed: a first bitstream runs on the board (ULX3S 85K v3.0.8).

Phase 1:

1. Done: `rtl/video/video_timing.sv`, 640x480 @ 60 Hz counters (800x525 total), with a formal proof
   of sync width and blanking and a cocotb test that measures one frame.
2. Done: `rtl/video/test_pattern.sv` and the monitor-like simulator `sim/verilator/main_sdl.cpp`
   (`make view` for the SDL2 window, headless frame dump in `make sim`).
3. Done: PLL from `ecppll` (25 MHz in, 125 MHz serialiser and 25 MHz pixel clocks out; since
   replaced by the hand-written `boards/ulx3s/pll_sys.sv`), reset synchronisers per clock domain.
4. Done: `rtl/video/tmds_encoder.sv` with a formal round-trip and DC-balance proof and a cocotb
   test against a Python reference; `tmds_serializer.sv` and `dvi_out.sv` tested against a Python
   DVI receiver at several clock phases.
5. Done: `boards/ulx3s/gpdi_out.sv` with ECP5 `ODDRX1F` cells. Timing passes (125 MHz domain at
   221 MHz, 25 MHz domain at 64 MHz). Test pattern confirmed on a real monitor; Phase 1 closed.

Phase 2:

1. Done: `rtl/uart/uart_tx.sv` and `uart_rx.sv` (8N1, 1 Mbaud on the 25 MHz clock), cocotb tests
   against Python UART models, a bounded formal check of the pair in loopback, and an echo on the
   board (99 kB/s; bursts up to 4 kB intact; the echo has since been replaced by the host port).
2. Done: `rtl/common/fifo_sync.sv`, block-RAM FIFO with valid/ready on both sides, proven by
   induction (order, data integrity, output handshake rule) and tested against a Python queue.
   In the echo it replaces the one-byte buffer; a 1 MB unbroken burst comes back intact.
3. Done: `rtl/host/host_bridge.sv` (command bytes to register bus, proven by induction),
   `host_uart.sv` (receiver, FIFO, bridge, transmitter), `sys_regs.sv` (ID, scratch, LEDs,
   buttons, frame counter, overflow flag) and `sw/host/hostlink.py` (library and command line).
   On the board: 1 ms per round trip, 14 k writes/s, 23 k reads/s, self-test passes. Phase 2
   closed.

Phase 3:

1. Done: `rtl/mem/sdram_ctrl.sv`, one word per request, timing worked out from datasheet
   nanoseconds and the clock frequency. Every datasheet rule and the refresh interval are proven
   by induction at two clock speeds; `sim/models/sdram_model.sv` checks the same rules in
   simulated time. `rtl/mem/mem_regs.sv` gives the PC word access; `hostlink.py memtest` passes on
   the board's IS42S16160G at 25 MHz (data and address lines, 32 k-word block, 60 s retention).
2. Done: system side at 100 MHz. `boards/ulx3s/pll_sys.sv` makes 100 MHz (system), 125 and
   25 MHz (video) and a delayed 100 MHz for the SDRAM clock pin; the host port, registers and
   SDRAM controller moved into `rtl/vgafpga_core.sv` on the 100 MHz clock, with synchronisers for
   what comes from the pixel clock. `boards/ulx3s/sdram_pads.sv` registers every SDRAM pin in its
   I/O cell; the controller got a `READ_DELAY` parameter for the extra clocks. `rtl/mem/mem_bist.sv`
   tests all 32 MB in 2.7 s a pass (`hostlink.py bist`). `scripts/sdram_scan.py` measured the
   working range of the SDRAM clock phase on the board: 54 to 342 degrees, default 198. Timing
   closes at 105 to 115 MHz over eight place-and-route seeds.
3. Done: block commands on the host link. `'w'` and `'r'` in `rtl/host/host_bridge.sv` repeat an
   access to one register 1 to 65536 times with 16 bits per value, 2 bytes per value on the wire
   instead of 7. Proven by induction (address, count, every value, exactly the announced number
   of accesses). On the board: 50 k memory words/s each way, the limit of 1 Mbaud (150 k since
   the line went to 3 Mbaud, Phase 6 item 5).
4. Done: a 320x240 RGB565 framebuffer in SDRAM, shown pixel-doubled, filled from the PC
   (`hostlink.py fb pattern`, `fb image <file>`, `fb scroll`). `rtl/video/fb_scanout.sv` fetches
   each line into a two-line buffer two display lines ahead; `rtl/mem/mem_arbiter.sv` (proven)
   shares the controller between display, self-test and PC. Single-word reads turned out to be
   enough: a line takes 2600 of the 6400 clocks available. On the board a picture loads in 1.5 s,
   and a full self-test or PC traffic while it is shown makes no line late.
5. Done: the SDRAM controller keeps a row open and issues one READ or WRITE per clock while
   requests stay in that row (512 words), instead of one access per 8 clocks; the chip stays in
   burst-length-1 mode, so runs can be any length and mix reads and writes. Proven as before,
   plus "the data pins are free before a write". `pipe_reg` with `REGISTER_READY` became a
   two-word buffer that passes a word per clock; the arbiter passes a request per clock. On the
   board the self-test covers 32 MB in 0.36 s (was 2.7 s). The phase scan repeated with a read
   in every clock shows the real window, 126 to 342 degrees at a read delay of 6 (the earlier
   54 to 342 was an effect of single reads); the default moved from 198 to 234 degrees.

Phase 4:
1. Done: the 2D accelerator, `rtl/blit/` (registers at 0x04xx, fourth user of the memory).
   FILL, BOX and COPY with an optional key colour, between surfaces anywhere in the SDRAM, with
   clipping to the destination surface; a copy may overlap its source. `sim/models/blit_model.py`
   defines the commands; the hardware makes the same memory accesses in the same order
   (`sim/cocotb/test_blitter.py`), and the clipping is proven pixel by pixel
   (`formal/blit_clip_check.sv`). `sw/host/gfx.py` is the PC-side library, with a sprite demo and
   an on-board check against the model. On the board: clear 0.8 ms, 60 frames a second with a
   full-screen background copy and 12 sprites per frame on two pages.
   Timing is the thing to watch: 100 MHz is met on four of eight place-and-route seeds
   (95 to 106 MHz; `make bit SEED=n`). Getting there took a register stage on the register bus,
   three clocks for the clipping, and a register after the line buffer; the path that is left is
   in the SDRAM controller, from the row comparison to its outputs.
2. Done: the system clock lowered from 100 to 83.3 MHz (`SYS_DIV` in the Makefile and
   `boards/ulx3s/pll_sys.sv`; 5 gives 100 MHz back). The goal is relaxed on purpose, to be
   tightened when something needs the speed. All eight seeds now meet timing, at 93 to 104 MHz.
   The SDRAM clock phase was measured again: read delay 6 works from 180 to 330 degrees, the
   default is 255. On the board: self-test 0.42 s a pass (80 M words/s), drawing check and demo
   as before. To return to 100 MHz the controller's row comparison should move a stage earlier
   first (`docs/hist/2026-12-19-2d-accelerator.md`, "An idea not built").

Phase 5:
1. Done: the rasteriser, `rtl/rast/` (registers at 0x05xx, fifth user of the memory). The PC
   cuts a triangle into at most two trapezoids and works out 19 parameter words for each
   (`sw/host/raster.py`); the FPGA walks the rows and pixels with additions only. Edges step
   exactly (a whole pixel plus a remainder, `rtl/rast/rast_edge.sv`, proven), so the pixels drawn
   are exactly those whose centres are inside, and triangles that share an edge share no pixel.
   The depth buffer is 76,800 x 16 bits in 75 block RAMs and clears in 1024 clocks.
   `sim/models/raster_model.py` defines what is drawn; `sim/cocotb/test_raster_model.py` checks
   model and setup against the edge equations in exact arithmetic, `test_rasteriser.py` checks
   that the hardware makes the same memory writes as the model. The two drawing units take
   turns, so rectangles and triangles come out in the order sent. About 1.1 clocks per pixel.
   On the board: `raster.py check` (random triangles and rectangles against the models) passes,
   and the demo turns a cube and an octahedron through each other at 60 frames a second. All
   eight place-and-route seeds meet 83.3 MHz (91 to 106 MHz).
   The serial line is now the limit: 43 bytes per trapezoid, about 19 triangles per frame.

Phase 6:
1. Done: whole triangles and smooth shading. The hardware's unit is now a triangle (a long edge
   and two short ones, walked from the long edge to the right or to the left) and no longer a
   trapezoid, so every attribute that is interpolated across a triangle is sent once: start,
   gradient per row, gradient per pixel. With that, a colour per vertex (`rtl/rast/rast_attr.sv`
   interpolates depth, red, green and blue), and dithering from a 4x4 pattern on the way from 8
   bits a part to the memory's 5, 6 and 5. A triangle is 55 bytes in one colour and 91 shaded (two
   trapezoids with depth only were 86). Same speed, 1.1 clocks per pixel; all eight seeds meet 83.3
   MHz (88 to 105 MHz). On the board the demo's solids are lit by a lamp, the light worked out per
   vertex.
2. Done: textures. u and v are two more attributes interpolated across the triangle. Textures are
   pictures anywhere in the SDRAM; the one in use is copied on command into a texture store of
   64 block RAMs (`rtl/rast/rast_texload.sv`, `rast_tex.sv`), up to 256x256, repeating. Nearest
   texel or bilinear filter (the store is four memories by even/odd u and v, so the four texels
   that bilinear filtering needs come out in one clock), and the result times the triangle's
   colour. The pixel pipeline is 12 stages now, still one pixel a clock. A parameter word now waits
   in a register before it goes into the list (the write's enable was the slowest path). 7 of 8
   seeds meet 83.3 MHz (88 to 92 MHz; the eighth misses by 0.3 MHz on a path in the 2D accelerator,
   with 68% of the block RAM in use). On the board: textured, lit, filtered solids at 60 frames a
   second; a shaded textured triangle is 115 bytes.

3. Done: perspective. With a distance from the eye at each vertex (`ws=` in `raster.py`), the
   PC sends S = u/w, T = v/w and Q = 1/w, the FPGA interpolates them like every other attribute,
   and each pixel gets u = S / Q, v = T / Q (`rtl/rast/rast_persp.sv`): Q is shifted left until its
   top bit is 1, 2^31 is divided by its upper 16 bits (`rtl/rast/rast_recip.sv`, one digit per
   clock, proven: result times divisor plus a remainder below the divisor is 2^31), and S and T are
   multiplied by the result. Without perspective the hardware sets Q to 2^28, which makes the
   division one by 1 and exact, so there is one path and every earlier texture test goes through
   the divider. The pixel pipeline is 31 stages now (the FIFO behind it 64 pixels), still a pixel a
   clock: 1.15 clocks per pixel. Six more parameter words, 127 bytes for a shaded textured
   triangle. All eight seeds meet 83.3 MHz (89 to 97 MHz); 11,400 flip-flops (8,000 before), 8
   multiplier blocks, block RAM unchanged. On the board: `raster.py check` passes with perspective
   in the mix, and the demo has a tiled floor running into the distance (`--affine` shows it
   without perspective). With the floor the serial line is full: two solids and the floor make
   about 50 frames a second, one solid and the floor 60.

4. Done: mip levels. A texture can be loaded with its mip levels (half the size, a
   quarter, ... one texel; `with_levels` in `raster.py` makes them, `TEX_LOAD` bit 4 loads
   them), and with mode bit 7 each pixel is drawn from the level whose texels are about a pixel
   large: LOD = (the triangle LOD, a number per triangle from the PC, one more parameter word) + 2 x
   (Q's leading zeros) - (the 5 bits below Q's first 1), in sixteenths of a level, worked out in
   `rast_persp` next to the division. The store has a place for each mip level, with addresses that
   are wiring (`rtl/rast/rast_tex.sv`): 88 block RAMs, 24 more. The pipeline is 33 stages, 1.15
   clocks per pixel as before; a shaded textured triangle is 129 bytes. On the board `raster.py
   check` passes with levels in the mix; the demo's floor slides now, and its far end is calm
   (`--no-mip` shows it sparkle; in the model the far rows change by 1.9 of 255 a frame with levels
   and 6.0 without). The two bytes more per triangle cost frames on the full serial line: two
   solids and the floor are at 45 frames a second, from 49. Timing has lost its margin: the build's
   seed is at 90.5 MHz, but of eight seeds six meet 83.3 MHz (80 to 93 MHz; 89 to 97 before), on
   paths in the display fetch, the memory arbiter and the SDRAM controller that this step did not
   touch. Block RAM is at 166 of 208.

5. Done: a faster serial line (`docs/hist/2026-12-19-serial-3-mbaud.md`). 3 Mbaud, the most the
   board's USB chip does, by a parameter that was there from the first step: the FPGA counts 28
   clocks of 83.33 MHz a bit, which is 2.976 Mbaud, 0.8% slow; its receiver, simulated at
   exactly this ratio, takes a sender from 6% slow to 4% fast. The input FIFO is 4096 bytes,
   from 1024 (one more block RAM, 167 of 208): at three times the bytes it takes longer to
   fill, in clocks, than the old one did, so the libraries' rule for when to stop and ask
   (`SYNC_CLOCKS`) holds as it stands. On the board every check passes; memory words go at
   150 k a second each way, from 50 k; the demo with two solids and the floor is at 59.5 frames
   a second with every frame on time (of 900: 104 took two refreshes at 1 Mbaud), and with
   three solids, 2900 bytes a frame at most, the same. The line now carries about 38 of the
   longest triangles a frame, and the PC's Python needs about a third of a millisecond for
   each: the two limits are close together, at twice what the demo draws. Timing: 89.3 MHz on
   the build's seed, seven of eight seeds meet 83.3. The whole-system simulation runs at
   3 Mbaud too. With it, for debugging: `raster.py demo --slow`
   draws into the page on the screen, with a pause after each triangle (`Raster.slow`).

6. Done: the texture cache (`docs/hist/2026-12-19-texture-cache.md`). Textures are in the
   SDRAM only, at any multiple of 64 words, in Morton order (u's and v's bits in turn, so that
   64 words in a row are an 8x8 square of texels; `texture_words` in `raster.py`), each
   followed by its mip levels. `rtl/rast/rast_cache.sv` keeps 512 blocks of 64 words in 36
   block RAMs, direct-mapped, in four memories by the address's lowest two bits (which are the
   parities of u and v, so the four texels of a filtered pixel come from the four), and
   fetches a block when a pixel needs one that is not there: 64 reads in one go, about 77
   clocks. `TEX_LOAD` is gone (`TEX_SIZE` is a plain register); `CTRL` bit 1 flushes the cache, to
   be written after texture words have changed; `TEX_FETCHES` counts fetches. Pixels wait for a
   fetch in a queue between the division and the cache (`rtl/rast/rast_queue.sv`, proven) that
   gives a pixel out again when the cache did not have its texels, so pixels stay in order and no
   reorder buffer is needed; the walk and the division go on meanwhile. The pipeline is 37 stages,
   1.155 clocks a pixel; a block's first use costs 49 to 74 clocks in simulation, and nothing after
   that. The PC no longer estimates drawing times to keep the input FIFO from overflowing: the link
   counts bytes sent since the last reply and asks for one before 4000 (`sw/host/hostlink.py`). On
   the board every check passes, and the demo is at 59.5 frames a second with every frame on time
   as before; in 900 frames it fetches 244 blocks (two solids and the floor: nearly each block of
   the three textures once). Block RAM: 118 of 208, from 167. Timing: 97.5 MHz on the build's seed,
   and all eight seeds meet 83.3 (85.4 to 97.5; seven of eight before).
7. Done: where textures go, textures that are drawn, and counters
   (`docs/hist/2026-12-19-texture-placement-and-drawn-textures.md`). The cache keeps 1024
   blocks (68 block RAMs). `Textures` in `raster.py` puts textures one right after the other,
   so that up to 1024 blocks of them never share a place in the cache, and writes and
   announces them in one call. `sim/models/cache_study.py` counts a frame's fetches for caches
   of several sizes and kinds on the model: size and placement decide, a 2-way cache of the
   same size does not help. Mode bit 8 puts the surface in Morton order, so that the
   rasteriser can draw a texture (`Raster.target(texture)`; one choice at the pipeline's first
   stage); `Raster.make_levels` draws its mip levels from it, each as a filtered square of
   half the size; the library flushes the cache by itself when the drawing leaves such a
   surface. Six counters (triangles, pixels, pixels written, blocks fetched, clocks busy,
   clocks waiting for the cache; `Raster.stats()`), exact against the model. Measured with
   them on the board: a fetch is 87 to 89 clocks, a pixel 1.12 clocks, and the demo keeps the
   rasteriser busy for 0.82 ms a frame, 5% of the time. `raster.py demo --live` shows a
   texture drawn anew every frame. Block RAM: 150 of 208. **Timing got harder and was not
   chased:** four of eight seeds meet 83.3 MHz (76.9 to 90.2); the build uses seed 8. The
   paths are old ones (SDRAM controller, host FIFO to bridge, the cache's miss), longer now
   that the design is more spread out; they belong to the simplification round below.
8. Done: fog (`docs/hist/2026-12-19-fog.md`). Mode bit 9: each pixel's colour is moved towards
   `FOG_COLOR` by an amount that goes by its depth, from a table of 64 amounts that the PC
   writes (`FOG_TABLE`), with the amount going evenly from one entry to the next
   (`rtl/rast/rast_fog.sv`, four clocks; tested for every depth). No bytes per triangle. Two
   more pipeline stages, 39 in all; four more multipliers. `Raster.fog(on, color, amounts)`,
   where the amounts can be a function of the depth; the demo's floor fades into the sky
   (`--no-fog` for the hard edge). The table is spread by depth, so with depths from
   1/distance most of it covers what is near: the demo's fog has five entries.
9. Done: trilinear filtering, as an option (`docs/hist/2026-12-19-trilinear.md`; asked for by
   the user while the alpha blend was being built). Mode bit 10, with mip levels: a pixel is the
   weighted mean of two levels of the texture, its own level and the next, by the sixteenths of a
   level that the LOD leaves over. Such a pixel goes through the pipeline twice (the cache gives
   four texels a clock), and a new stage keeps the first visit's colour and mixes the second with
   it: 40 stages, two clocks a pixel. `Raster.trilinear()`; on in the demo (`--no-trilinear` shows
   the lines across the floor).
10. Done: textures that are not square (`docs/hist/2026-12-19-non-square-textures.md`). Asked
    for by the user with the trilinear filtering and ahead of anything more for alpha. `TEX_SIZE` has a width and a height, each a
    power of two up to 256 (and the bit for the mip levels has moved to bit 8). u and v take
    turns for as many bits as the shorter side has, and the longer side's other bits follow: a
    texture of w × h is w × h words, and a block of 64 words is 8×8, 16×4, 32×2 or 64×1 texels by
    itself. The user had proposed smaller blocks (8×4 or 4×4) against padding in thin textures;
    with this order there is no padding inside a texture, so the block stayed at 64 words. The mip
    levels stop at 1 on the shorter side while the longer goes on. A surface in Morton order can be
    any two powers of two, so such textures can be drawn and their mip levels made. The demo has a
    128×16 band at the back (`--no-frieze`).
11. Done: a review of the whole design, asked for by the user, and six fixes from it
    (`docs/hist/2026-12-19-design-review.md`; every finding in `docs/review-2026-12-19.md`).
    Six reviewers that only read. No fault in the main paths. Fixed: a surface in Morton order with
    a side that is no power of two (two pixels at one address; the shorter side's logarithm is now
    rounded up); dithering that speckled colours the memory holds exactly (now on the memory's
    scale); a read interrupted by Ctrl-C that left its reply on the line; a new `Raster` that did
    not restart the parameter list; the SDRAM controller proven and simulated at the board's 83.33
    MHz; the rasteriser simulated at the board's sizes, and 256 × 256 textures in the board's
    check.
12. Done: the rules between modules are checked in simulation (item 7 of the review;
    `docs/hist/2026-12-19-promises.md`). A rule for a module's user is one line
    (`rtl/common/promise.sv`): assumed in the module's proof, checked in every simulation,
    nothing in the hardware. Twelve such rules in five modules, and three plain assertions
    (two of the engine's own claims, one on the SDRAM controller); the design keeps them all. No change to the logic: the same cells
    word for word before mapping.
13. Done: the simplification round's timing cuts (`docs/hist/2026-12-19-timing-cuts.md`).
    Rule set beforehand: 7 of 8 seeds at 83.33 MHz, five cuts, then stop. Six made: the
    surface's logarithm in two clocks; `refresh_due` as a flip-flop; the cache's fetch from
    the registered miss (a clock more per fetch); the display fetch's request as a flip-flop;
    the arbiter's note written for every request; the controller's address and data pins
    loaded in every clock of an open row. 4 of 8 seeds (82.1 to 87.1 MHz) before, 8 of 8
    (88.9 to 91.4) after. What limits now, on 5 of 8 seeds: the trilinear mix at stage 33 (family C
    of the review, not cut). `make seeds` prints the table.
14. Done: the simplification round's flip-flops that only carried values
    (`docs/hist/2026-12-19-fewer-flip-flops.md`). The attribute interpolators add in two of a row's
    four clocks and keep no sums (400); a pixel's depth, address and colour wait for the division
    in a small memory, `rtl/common/delay_line.sv`, with a proof of its own (1,430 in the review's
    count). 12,486 flip-flops to 10,727, no block RAM more, the same pixels; 8 of 8 seeds (84.9 to
    91.7 MHz). Open from the review's list: the same 65 bits after the queue, the block RAMs' own
    output registers, the reciprocal, the small ones.
15. Done: two more timing cuts (`docs/hist/2026-12-19-two-more-cuts.md`). The trilinear mix split
    over the pixel's two visits (the first keeps its share already multiplied); and "same row as
    the request before" worked out where requests enter the stage in front of the controller
    (`rtl/mem/mem_same_row.sv`), a promise to the controller. 8 of 8 seeds, 88.8 to 96.4 MHz; the
    controller is the slowest path on none. With this every timing cut of the review's list is made
    (A1, A2, A3, B, C, the display fetch).

Next (see "Changes from the original outline", 8):

1. **Alpha blend: built and parked on 2026-12-19, brought back on 2026-12-20**
   (`docs/hist/2026-12-19-alpha-blend-parked.md`, `docs/hist/2026-12-20-alpha-blend-back.md`).
   A unit after the pixel FIFO that reads what is in the framebuffer, mixes and writes, in
   runs, and shares the memory port's reads with the texture cache. It was parked with three
   of eight seeds meeting 83.3 MHz; the paths that failed were old ones, and the timing cuts
   since then (the review's, and the display fetch's answer register) made room. Its state is
   in `RAST_BLEND`, not in mode bits. Alpha was one value per triangle then. Since 2026-12-21
   (`docs/hist/2026-12-21-pixel-alpha.md`) every pixel has an alpha, the constant times the
   texture's (texel formats ARGB1555 and ARGB4444), which blending weights by and the alpha test
   (`RAST_ALPHA_TEST`) compares. Not built: alpha per vertex, postponed by the user until the
   triangle setup work.
2. Asked about by the user on 2026-12-19, not yet asked for: **the model as a stand-in for the
   board**, for trying out demos and for debugging without it. The model already draws what
   the FPGA draws, and the library already runs on it in the tests; missing are a `--sim`
   switch (a link with the board's registers and memory), a window or picture files to look
   at, and what only software can show: stop after any triangle, which triangle wrote a pixel,
   overdraw, the cache's fetches. One demo frame takes the model 0.44 s. (For something nearer
   real time: the Verilator build of the RTL behind a window.)

Later, not now (the user's note of 2026-12-19): **a simplification round.** Review the design
as a whole for what could be done better or more simply, and drop what is in the way or costs
resources that something else needs: the 2D accelerator, for one, if it turns out to be that.
**The review of 2026-12-19 has made its list** (`docs/review-2026-12-19.md`: timing,
simplifications, optimisations, gaps in what is checked; the reviewers' derivations, not
built). Its order for the round: the timing cuts first, since the parked alpha blend waits for
them (`refresh_due` as a flip-flop; the cache's fetch started from the registered miss; "same
row as before" worked out where requests enter the pipe), eight seeds after each, with a rule
set beforehand for what counts as met; then the flip-flops that only carry values (1,430 past the division, 400 of
constants in `rast_attr`). Its word on the 2D accelerator: keep it (6.5% of the logic, on no
slow path, and the clear of every frame). And ahead of anything for fill rate, the serial line (a faster one is done since
2026-12-28, the FT232H link, `docs/ft232h-link.md`):
triangle setup in Python with whole numbers, then edge setup in the FPGA. Collected for it before
the review: the three timing paths of Phase 6 item 7 (a register stage each); flushing only an
address range of the texture cache and not all of it (a texture drawn every frame costs 311 fetches
a frame as it is); `TEX_FETCHES` and the `fetched` counter count the same thing with different
resets; `Raster.target()` keeps the last size when none is given, which is a trap after drawing
into a texture.

Asked for by the user on 2026-12-20, as a first step towards sending triangles as vertices ("x, y,
z, colour, u, v, w" each, triangle setup in the FPGA; then strips): **a study of the setup's
arithmetic without exact fractions** (`sim/models/setup_study.py`, deleted on 2026-12-30, still in commit `7cab9b1`;
`docs/hist/2026-12-20-setup-without-fractions.md`). Done: 64-bit floating point gives the exact
words (0 of 100,000 triangles around the screen differ; 7.7 times faster in Python); fixed point on
per-vertex attributes of 16.16, with a 64 by 32 bit division or a 32-bit reciprocal of the area and
32 × 32 multiplications, changes 2 or 3 pixels of 76,800 by one step of a colour; 24 bits (32-bit
floating point) are not enough. **The library's setup in floating point**: done the same day
(`docs/hist/2026-12-20-float-setup.md`), 17.7 against 156.6 microseconds a triangle; the fractions
dropped from the library, a test compares its words with the study's whole-number arithmetic. **A
rule for precision** (user, the same day): edge parameters exact, interpolated attributes within 1
in the last bit of the exact ones, nothing promised for triangles thinner than a pixel; in
`docs/design.md`, held by a test (`docs/hist/2026-12-20-precision-rule.md`). The start value's one
division, taken from the C++ player, makes the library exact on all 200,000 triangles tried. **The
attributes stay interpolated by gradients** (user, the same day; not weights for each pixel:
`docs/hist/2026-12-20-edges-in-fpga-plan.md`). **Next: edge setup in the FPGA**, designed in
`docs/edge-setup.md` and not built: the PC sends the vertices' x and y in place of nineteen words,
five steps of work from the model to the board. Step 1 of the five is done (model and library,
`docs/hist/2026-12-20-corners-in-the-model.md`), and step 2 (the serial divider with its proof,
`docs/hist/2026-12-20-serial-divider.md`), step 3 (the edge setup module, the model's words in
simulation, `docs/hist/2026-12-20-setup-module.md`), and step 4 (wired into the register block,
mode bit 11, the rasteriser's and the system's tests in the `positions` format (dropped 2026-12-22),
`docs/hist/2026-12-20-corners-wired-in.md`), and step 5 (timing, the board, measurements,
`docs/hist/2026-12-20-corners-on-the-board.md`): edge setup is in the FPGA. Next: attribute setup,
designed in `docs/attribute-setup.md` (2026-12-20; its four decisions taken by the user as
recommended). Its step 1 of 4 is done: the list of per-vertex attributes in the model and the
library, no hardware (`docs/hist/2026-12-20-values-in-the-model.md`). Step 2 is done: the module
`rast_attr_setup`, the model's words in simulation, not wired in
(`docs/hist/2026-12-20-values-module.md`). Step 3 is done: wired into the register block behind
mode bit 12, the rasteriser's tests in a third format, 7 of 8 seeds at 83.33 MHz
(`docs/hist/2026-12-20-values-wired-in.md`); not on the board yet. And the last of the four stages
is designed (`docs/vertex-buffer.md`: the FPGA has a vertex buffer of 256 vertices, and triangles
are sent as lists, strips and fans of indices) and is in the model and the library
(`docs/hist/2026-12-20-corners-kept-in-the-model.md`), has its module
(`docs/hist/2026-12-20-gather-module.md`) and is wired in: the rasteriser's tests in a fourth
format, 7 of 8 seeds at 83.33 MHz (`docs/hist/2026-12-20-corners-kept-wired-in.md`). Both stages
are on the board (`docs/hist/2026-12-20-corners-kept-on-the-board.md`): its check passes in all
four formats, and a grid of small triangles with everything on is 3,858 triangles a second as
vertices with their attributes and 14,481 as indexed strips. The four steps towards sending
triangles as vertices are done. The line is still what is slow for lists; for strips with colours
or a texture neither the line nor the FPGA is full, and what holds them back is most likely the
link's wait for a reply every 4,096 bytes (not measured by itself). Left out: strips found in a
mesh, the triangle LOD in the FPGA, clipping.

Not built, noted on 2026-12-19 when the user asked whether an alpha test or mask could stand
in for blending: **a stipple mask** ("screen door"). A pixel is thrown away when the alpha is
below the dithering pattern's number at its place, so that a share of the pixels shows what
is behind. No reads, a comparison in the pipeline; it looks like a mesh and not like glass,
and two such things over each other need different patterns. A cheap stand-in while the
blending is parked, and a companion to it afterwards.

Not built, asked about by the user on 2026-12-19 (*"can it be rectified say with secondary
sampler unit or its a bandwidth/bus limitation?"*): **a second sampler, for trilinear at one
clock a pixel.** The two clocks are not the memory's doing (texels come from the cache) but
the cache's: four memories, each read once a clock. Each has a second port that is used only
to fill it after a miss, when nothing is looked up anyway. A second sampler would read through
that port, with a second tag lookup, address sum and bilinear filter beside the first
(estimated, not built: 600 to 900 flip-flops and LUTs; the review of 2026-12-19 puts it
nearer 2,000, since the second read port needs its own 1,024 output registers), and a miss of
either would give both again. Worth it when the fill rate is what limits a frame; today the rasteriser is busy a
tenth of the time, and timing margin is scarcer than clocks.

Not built, to be noted at the user's word of 2026-12-19 (*"Add note about 2-way cache and
second sampler"*): **a 2-way texture cache**, two places for each block and not one. What is
known: measured on the model before the 1024-block cache was built
(`sim/models/cache_study.py`, `docs/hist/2026-12-19-texture-placement-and-drawn-textures.md`),
two places at the same total size bought almost nothing (1006 fetches a frame against 1097,
529 against 583, and 562 against 545 at 1024 blocks): size and placement decided, and the
library's `Textures` places textures so that up to 1024 blocks never share a place. What has
changed since: with trilinear a pixel needs blocks of two mip levels of its texture at once. Placed
back to back they do not share a place either, until a texture with its mip levels is more than
1024 blocks (a 256 x 256 one is 1366) or textures are placed by hand. Then the two visits can
throw each other's block out, pixel after pixel (the review of 2026-12-19 worked the case out
on the model: a 256 x 256 texture's level 1 starts exactly 1024 blocks after level 0, and 64
trilinear pixels in that corner fetch 134 blocks, 8 with two places); and with a second sampler, whose two lookups
must both be answered in the same clock, that would not be slow but stuck. So: **a second
sampler wants two places per block, or a rule that such a pixel falls back to two visits.**
The cost: two tags to compare per lookup and a choice between two words after the memories,
on the path that is already one of the three slow ones (the cache's miss); a bit per place
for which of the two goes next; the same block RAMs, split in two halves. First step when it
comes up: the cache study again, with trilinear on (the model has both, `ways=2`).

Not built, to be noted at the user's word of 2026-12-19 (asked: *"What texture addressing modes
we do support? Is there tiling mode?"*; then *"Not yet - just add those to plans"*): **texture
addressing modes other than repeating.** As it is, u and v wrap around at the texture's width
and height, also for the filter's neighbours, so a texture tiles without a seam; a picture
that is not meant to tile (a decal, a sprite) gets a little of its opposite edge at its
borders when filtered. Wanted some day:

- **Clamp to the edge**: built 2026-12-21 (`hist/2026-12-21-scissor-and-clamp.md`), nearly as
  this note has it; the neighbour is not stopped at the edge but given a weight of 0. The note
  as it was: per direction (two mode bits: a texture can repeat along u and stop
  along v). Not a mode bit alone: after the division the hardware keeps 8 whole bits of u and
  v, enough to wrap and not enough to know that a texture coordinate is outside a texture 256 wide.
  It needs a few more bits kept from the multiplier's product (which has them), a comparison with
  the mip level's size in stage 20, and the neighbour to the right and below stopped at the edge
  and not wrapped (stage 25). The model first, as always; the library's moving of u and v by whole
  textures towards 0 (for perspective) must then be off for a clamped direction.
- **Mirror** (every other repeat turned round): about as much again, one bit more of u and v
  and a subtraction.
- A border colour: not planned.

To try (the user's note of 2026-12-19, with the texture cache): **walking a triangle block by
block instead of row by row**, so that pixels that follow each other are near each other in
both directions and their texels with them. Row by row, a block of texels is used along one
row, left, and needed again on the next; that costs nothing while the block stays in the
cache (the demo: 244 fetches in 900 frames), and a fetch each time once textures are larger
than the cache or several are in use. Blocks of 8x8 pixels, or the screen in Morton order as
the textures are. What it touches: which pixels are drawn stays, but their order is part of
what the model defines and the tests compare, and the edges would be tested per pixel or per
block rather than stepped per row. Before any hardware: the tests' model that predicts fetches
(`CachedRasterModel` in `sim/models/raster_model.py`) can replay a scene's pixels in another order
and count the fetches for each cache size, which says what there is to gain.

Done, designed on 2026-12-21 and on the board on 2026-12-22: **two textures on a pixel**, for light maps, glows and detail (TEX-02, TEX-34;
`docs/two-textures.md`). A pixel visits the one texture unit twice, and while two textures are on each
has half of the texture cache. The first step needs no hardware: a reference picture in two passes
with the multiplying blend mode.

In work since 2026-12-22 (`docs/vertex-alpha.md`): **vertex alpha** (ATT-06, BLD-09), and **the colour combine mode** (TEX-26), and
**two textures mixed by an alpha** (TEX-37), all on the board that day; and perspective-correct colour and alpha (ATT-07,
`docs/perspective-colour.md`), the same.

In work since 2026-12-29 (`docs/hist/2026-12-29-quake-level-on-the-model.md`): **a walk through a level of Quake 2**, live over the FT232H link, to measure
speed and lag and to find what a game misses. Steps: 1. still views on the reference model (done); 2. flying through it on the board, with timings (done the
same day, `docs/hist/2026-12-29-quake-level-on-the-board.md`: 58 frames a second on average);
between 2 and 3, the same day, a graphics interface like today's, which can also ask for what the FPGA has not (`docs/graphics-api.md`);
3. walking with collisions, and a route to measure on (done the same day, `docs/hist/2026-12-29-walking-and-lag.md`: 57 frames a second, 36 ms of input latency);
4. flickering lights, moving water, monsters that stand and move in place (done the same day, `docs/hist/2026-12-29-the-level-comes-alive.md`: 56 frames a second);
5. a gamepad instead of the mouse (done the same day, `docs/hist/2026-12-29-gamepad.md`).
**The game ends here** (decided 2026-12-29): the level shows what the renderer can do, and is not on its way to a game. Monsters that walk and fight are not planned; a game to be played would be written in C or C++, not in Python.

Built on 2026-12-30 (`docs/draw-calls.md`): **draw calls and vertex submission**, in three steps. 1. An explicit interface with triangle lists, strips and indexed
meshes of any size, whose vertices are shared, on the PC only; 2. the formats `pc_setup` and `unindexed` leave the FPGA, and 1/w becomes a float;
3. triangle setup in two stages. It is measured on general workloads and not on the Quake level alone.
