# Plan

A Voodoo-class 3D rasteriser for the ULX3S (ECP5-85F), built step by step as a way to learn
SystemVerilog, simulation and formal verification. `handoff.md` is the original vision; this file
is the working plan and replaces it where the two differ. Progress is logged in `worklog.md`.

## Scope

- **Voodoo-class, not a Voodoo clone.** Same feature set as a 1996 SST-1 (Gouraud, perspective-correct
  texturing, bilinear filtering, Z-buffer, alpha blend, fog, RGB565 output) behind our own register
  interface. Register compatibility with real Glide software is a possible later project, not a goal.
- **Triangle setup on the host**, as on the Voodoo 1: the PC transforms, clips and computes
  per-triangle start values and gradients; the FPGA rasterises.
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
| 0 | Toolchain and blinky | `make check` passes, bitstream builds, LEDs count on the board |
| 1 | Video output | 640×480 test pattern in the Verilator SDL window and on a monitor; `video_timing` formally proven |
| 2 | Host link and formal basics | PC reads and writes FPGA registers over UART; FIFO and UART proven with SymbiYosys |
| 3 | SDRAM and framebuffer | Image uploaded from the PC is stored in SDRAM and scanned out tear-free; SDRAM timing rules proven |
| 4 | First triangles | Spinning flat-shaded, Z-buffered cube at 320×240; RTL output matches the golden model bit for bit |
| 5 | Voodoo-era features | Gouraud, perspective-correct textures, bilinear filter, alpha blend, fog, dithering |
| 6 | Scale-up | 640×480 native, textures in SDRAM with a block-RAM cache, faster host link, more pixels per clock |

### Changes from `handoff.md`

1. **Host link moved ahead of SDRAM** (handoff phases 2 and 4 merged into Phase 2). A register
   peek/poke channel is the debug port for everything after it, and UART plus FIFO are the natural
   first formal targets anyway.
2. **Formal starts in Phase 1** on `video_timing`, which is a pair of counters and a good first proof,
   instead of waiting for a separate formal phase.
3. **Golden model before RTL** in Phase 4. Fixed-point formats, fill rule and rounding are written
   down and implemented in Python first; the RTL is then tested against it. Python rather than C++
   because it plugs straight into cocotb and has arbitrary-width integers.
4. **Layout:** board files live in `boards/ulx3s/` rather than `constraints/` plus `rtl/top_ulx3s.sv`.
5. **Tooling:** `uv` and its Python interpreter are repo-local too, so the host needs only `curl`,
   `g++`, `make` and (from Phase 1) `libsdl2-dev`.
6. **Dithering added** to Phase 5. It is cheap and a large part of the 16-bit Voodoo look.

### Things to keep in mind

- **Memory bandwidth is the real limit, not logic.** One 16-bit SDRAM has to serve colour, depth and
  texture traffic, and block RAM totals 208 × 18 kbit, less than one 640×480×16 frame. The
  roadmap deals with this in stages: Z-buffer in block RAM at 320×240 (Phase 4), textures in block
  RAM (Phase 5), then SDRAM textures with a cache and band rendering (Phase 6).
- **UART is enough until Phase 6.** At 3 Mbaud a 320×240 frame upload takes about half a second and
  roughly 3000 triangles per second fit down the link.
- **Formal in the open-source flow** is built around immediate `assert`/`assume`/`cover` in clocked
  blocks with `$past`. Treat SVA sequence and property syntax as something to try, not rely on.
- **SDRAM part depends on the board batch** (table at the end of `board/ulx3s-manual.md`): most
  boards carry a 32 MB IS42S16160G-7, some a 64 MB AS4C32M16SB. Check the chip marking before Phase 3.

## Immediate steps

One-time setup that needs sudo or the board:

1. `sudo apt install libsdl2-dev` for the Phase 1 simulation window.
2. Install the udev rule so the board can be programmed without sudo, then replug it:
   ```bash
   echo 'ATTRS{idVendor}=="0403", ATTRS{idProduct}=="6015", MODE="0666"' | \
     sudo tee /etc/udev/rules.d/80-ulx3s.rules
   sudo udevadm control --reload-rules && sudo udevadm trigger
   ```
3. `make prog` and confirm the LEDs count and FIRE1 holds them at zero. This closes Phase 0.
4. Note the board revision (silkscreen) and SDRAM marking in the worklog.

Phase 1, in order:

1. `rtl/video/video_timing.sv`: 640×480 @ 60 Hz counters (800×525 total), with a formal proof of
   sync widths and blanking and a cocotb test that measures one frame.
2. `sim/verilator/main_sdl.cpp`: draw the RGB output into an SDL2 window; add a test pattern generator.
3. `boards/ulx3s`: PLL from `ecppll` (25 MHz in, 25 MHz pixel and 125 MHz serialiser clocks out).
4. `rtl/video/tmds_encoder.sv` from the DVI 1.0 spec, tested against a Python reference encoder.
5. `gpdi_out` with ECP5 `ODDRX1F` primitives; test pattern on a real monitor.
