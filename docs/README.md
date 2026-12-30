# Docs

| File | What it is |
| --- | --- |
| `plan.md` | Scope, roadmap and current next steps |
| `design.md` | Block diagrams: blocks, clock domains and crossings, the path from the PC to the SDRAM, a triangle's way from a draw call through setup, a pixel's way through the rasteriser, a pixel's alpha |
| `glossary.md` | The rasteriser's terms (vertex, vertex buffer, index, setup, gradient, LOD...) and the names they replaced on 2026-12-20 |
| `gpu-spec.md` | The graphics unit's specification as a checklist: limits, and every capability (target, depth, geometry, vertex attributes, texturing, fog, tests, blending, 2D, commands) marked done, planned, missing or not to be added, and known defects. Every item has a reference (`TEX-12`, `DEF-03`) to name it by elsewhere |
| `graphics-api.md` | The graphics interface on the PC (`sw/host/gpu.py`): resources, pipelines, passes; what the FPGA does of it, what the PC does, what is only near, and what is missing |
| `draw-calls.md` | Design and plan, built on 2026-12-30: triangle lists, strips and indexed meshes of any size in the graphics interface, cut into meshlets of 256 vertices that share them; 1/w as a value of the vertex; then the old triangle formats go and setup gets two stages. What is decided, what was measured for it, the order of the work |
| `hist/2026-12-30-one-triangle-format.md` | Step 2 of that: the old triangle formats are gone, 1/w is a float, an exact reference in the place of the PC's setup; and a test that took all of the memory and two sessions with it |
| `hist/2026-12-30-setup-in-two-stages.md` | Step 3 of that: the next triangle's vertices are assembled while one is in edge and attribute setup (SPD-14). Why two stages and not three, what each triangle keeps where, what it brought |
| `hist/2026-12-30-triangles-without-pixels.md` | How many of the triangles sent draw nothing, and what it gives to drop them on the PC. Why dropping culled ones sooner in the FPGA (SPD-12) wins nothing today. Postponed |
| `hist/2026-12-30-start-screen.md` | What the monitor shows before any program has drawn: the project's name, in the framebuffer from the first millisecond on (TGT-21). Why it is written and not stored, and how it keeps out of a program's way |
| `hist/2026-12-30-whole-sixteenths.md` | The place in a texture in perspective, right to a sixteenth of a texel (DEF-14): a surface that faces the viewer is the same picture at any distance. Why the first remedy, a constant, was not enough |
| `hist/2026-12-30-fog-in-two-products.md` | The fog's two sums in two clocks each, at no clock more: the last slow paths that kept placements from the clock |
| `hist/2026-12-30-late-frames.md` | Why 7% of the frames of the Quake ride miss a refresh, and what would help: the PC and the FPGA take turns (SPD-15) |
| `hist/2026-12-30-frames-side-by-side.md` | That built: the next frame begins while this one is drawn; 98% of the frames on time, and how the 4 ms to spare were found |
| `hist/2026-12-30-old-calls-removed.md` | The level and the demos draw with indexed faces, the old calls are gone, and the block diagrams show the design as it is |
| `hist/2026-12-30-shared-vertices.md` | Vertices are shared: one way from a draw call to batches, what it brought, and what looked like a fault and was none |
| `hist/2026-12-30-draw-calls-design.md` | How that design came about: vertices that were never shared, 1/w that depended on the neighbours, and three bottlenecks close to each other |
| `command-stream.md` | How the PC tells the FPGA what to draw, in one place: wire format, address map, the rasteriser's commands and formats, how it compares with other designs, known rough edges |
| `goal-10k-tris.md` | Proposal, nothing built: what it takes to draw 10,000 triangles a frame once the link is no limit; the budget, what changes stage by stage, what it costs, two open decisions |
| `diagrams/` | Mermaid sources of those diagrams and their rendered SVG (`make diagrams`) |
| `edge-setup.md` | Design, built and on the board: edge setup in the FPGA, which works a triangle's edge parameters out from its vertex positions; second of four steps towards sending triangles as vertices |
| `attribute-setup.md` | Design, built and on the board: attribute setup in the FPGA, which works the gradients of depth, colour and texture coordinates out from their per-vertex values; third of the four steps |
| `attribute-reciprocal.md` | Design, built and on the board (branch `attr-recip`): attribute setup with one reciprocal of the area a triangle in place of 21 divisions, as a pipeline of four multipliers; 64 clocks for seven attributes where there were 1,048; the arithmetic, the rule of precision as it is now, what was measured |
| `vertex-buffer.md` | Design, built and on the board: the FPGA has a vertex buffer, and indexed triangles are sent as lists, strips and fans of indices; last of the four steps |
| `two-textures.md` | Design, how it was built and what it measured on the board: a second texture on a pixel, for light maps and other mixes. One texture unit visited twice, the texture cache split between the two textures while both are on; registers, vertices, what changes in the hardware, the order of the work |
| `second-texture-mip-levels.md` | Design, not built: mip levels for the second texture (TEX-36), with a study of what they do for the picture and the texture cache |
| `triangle-lod.md` | Mip level selection entirely in the FPGA (GEO-18), its arithmetic, how many bits that needs, and the unit that does it |
| `alpha.md` | Reference, built and on the board: a pixel's alpha, the texel formats (RGB565, ARGB1555, ARGB4444), the alpha test and alpha blending; registers, arithmetic, how to use them from the library, how they are built, what they cost |
| `vertex-alpha.md` | An alpha at each vertex (ATT-06), how the texture is combined with the vertex colour (TEX-26), and two textures mixed by an alpha (TEX-37): the design, and what was built |
| `perspective-colour.md` | Colour and alpha through the per-pixel division (ATT-07): the design, and what it came to; on the board |
| `ft232h-link.md` | Instructions and plan, from the sibling project pvrfpga: a fast link over an Adafruit FT232H breakout (CMD-08); wiring, EEPROM, bus, timing. In the main design beside the serial line, 12.9 MB/s into the SDRAM |
| `hist/2026-12-29-quake-level-on-the-model.md` | A level of Quake 2 through a small OpenGL-like layer (`sw/host/walk.py`, `bsp.py`, and `gl.py`, which `gpu.py` has replaced): what a view of it takes |
| `hist/2026-12-29-quake-level-on-the-board.md` | The same live on the board: how fast, what the frame's time goes into, trilinear filtering only where it matters |
| `hist/2026-12-29-graphics-api.md` | How the graphics interface came about, what it cost and how it was checked |
| `hist/2026-12-29-walking-and-lag.md` | Walking through the Quake 2 level with collisions and doors; a route to measure on; the lag from key to light, and what did not shorten it |
| `hist/2026-12-29-where-the-time-goes.md` | Bottlenecks in the Quake 2 level, measured: the sky, the link that does not overlap the drawing, triangle setup, the late depth test; and what each change would bring |
| `hist/2026-12-29-sky-and-input-buffer.md` | The sky only where it shows, and 32 KB of input buffer: what they brought, and why the buffer needed a FIFO of its own to meet the clock |
| `hist/2026-12-29-depth-test-first.md` | The depth test comes before the texture (SPD-13): why the depth is still written at the end, what it brought, and what it makes harder |
| `hist/2026-12-29-setup-overlaps-drawing.md` | The next triangle is set up while one is drawn (SPD-09): how, what it brought on the board, and what is left between triangles |
| `hist/2026-12-29-the-level-comes-alive.md` | Lights that flicker, moving water, monsters and things to pick up in the Quake 2 level: how, and what they cost |
| `hist/2026-12-29-gamepad.md` | A gamepad instead of the mouse in the Quake 2 level, and why the level does not become a game |
| `hist/2026-12-29-oblique-walls.md` | Why oblique walls were blurred with a seam at the corner, and the LOD bias that makes them sharper; compared with 36 samples a pixel |
| `timing-notes.md` | Reference, all measured: how to find the path to fix, which RTL changes raised the clock, memories of many block RAMs and the placement hook for them, running place and route, measuring congestion, and what was tried and did not work |
| `speedup-loop.md` | Where the time of a change-check-place round goes, and the plan to shorten it |
| `worklog.md` | Append-only log, one line per completed step |
| `hist/` | One longer entry per change or decision: what was built, what was found on the way, and why it went the way it did. Raw material for write-ups. Named `YYYY-MM-DD-topic.md` |
| `board/` | ULX3S files from [emard/ulx3s](https://github.com/emard/ulx3s), licence in `board/LICENSE-ulx3s.md` |
| `vendor/` | Vendor PDFs, gitignored. Run `make docs` after a fresh clone |

## Reference documents

| Document | Use it for |
| --- | --- |
| `board/ulx3s-manual.md` | Board usage, programming, production batches and which SDRAM/flash each carries |
| `board/ulx3s-schematics-v308.pdf`, `-v317.pdf` | Schematics for the two common board revisions |
| `board/ECP5U85-pinout.csv` | Ball-by-ball pin functions of the 85F in CABGA381 |
| `../boards/ulx3s/ulx3s_v20.lpf` | Pin constraints used by the build; the authoritative list of port names |
| `vendor/ecp5-family-datasheet-FPGA-DS-02012.pdf` | Device resources, timing, electrical limits |
| `vendor/ecp5-sysclock-pll-FPGA-TN-02200.pdf` | `EHXPLLL` PLL (Phase 1) |
| `vendor/ecp5-high-speed-io-FPGA-TN-02035.pdf` | `ODDRX1F` and other DDR primitives (Phase 1) |
| `vendor/ecp5-sysio-FPGA-TN-02032.pdf` | I/O standards, including the `LVCMOS33D` pseudo-differential outputs used for GPDI |
| `vendor/ecp5-memory-FPGA-TN-02204.pdf` | Block RAM (`DP16KD`) modes and inference (Phase 3 on) |
| `vendor/ecp5-sysdsp-FPGA-TN-02205.pdf` | 18×18 multipliers (Phase 4 on) |
| `vendor/ecp5-sysconfig-FPGA-TN-02039.pdf` | Configuration and SPI flash boot |
| `vendor/ecp5-power-FPGA-TN-02210.pdf` | Power estimates |
| `vendor/dvi-1.0-spec.pdf` | TMDS encoding algorithm and video timing (Phase 1) |
| `vendor/sdram-micron-256mb-sdr-MT48LC16M16A2.pdf` | SDR SDRAM commands and timing (Phase 3) |
| `vendor/sdram-45S83200G-16160G.pdf` | ISSI IS42S16160G, the SDRAM on this board (Rev. F, Dec 2013). Not fetched by the script: ISSI blocks scripted downloads, so save it here by hand |
| `vendor/sdram-issi-IS42S16160J.pdf` | Successor revision of the same part, fetched by the script; its -7 timing column is identical to the G's |
| `vendor/flash-winbond-W25Q128JV.pdf` | Config flash |

Not downloadable by script: the ISSI IS42S16160G datasheet (the SDRAM on most boards) from
[issi.com](https://www.issi.com). The command set matches the Micron part; timing values differ slightly.

Primitive simulation models and port lists for the ECP5 cells are in
`.tools/oss-cad-suite/share/yosys/ecp5/` (`cells_sim.v`, `cells_bb.v`).

## Board quick facts

Taken from the LPF, the manual and the place-and-route report.

- **FPGA:** LFE5U-85F-6BG381C. 83,640 LUT4/FF pairs, 208 block RAMs of 18 kbit, 156 18×18 multipliers, 4 PLLs.
- **Clock:** one 25 MHz oscillator on `clk_25mhz`.
- **Video:** `gpdi_dp[3:0]` are blue, green, red, clock. The pins are `LVCMOS33D`; declare only
  `gpdi_dp` in the top level and the negative pins are driven automatically.
- **SDRAM:** 16 data, 13 address, 2 bank lines; 32 MB on most batches, 64 MB on some.
- **USB serial:** FT231X (USB ID `0403:6015`), also the JTAG programmer. Names are from the FTDI
  side: `ftdi_txd` is an FPGA input, `ftdi_rxd` an FPGA output.
- **Buttons:** `btn[0]` is the power button, active low; `btn[1]` (FIRE1) to `btn[6]` are active high.
- **Also on board:** 8 LEDs, 4 DIP switches, ESP32, SD slot, 128 Mbit SPI flash, ADC, audio jack,
  second USB port, 28 differential pairs (`gp`/`gn`) on the headers, 3.3 V only.
- **`wifi_gpio0`** must be driven high by every bitstream so the ESP32 boots normally.
