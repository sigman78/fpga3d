# Worklog

Append-only, one line per completed step, newest last. Add entries with `scripts/log.sh "message"`.

- 2026-12-18 21:50 — Initialised git repo (branch main), added docs/worklog.md and scripts/log.sh
- 2026-12-18 21:51 — Wrote scripts/bootstrap.sh; installed pinned toolchain into .tools/ (OSS CAD Suite 2026-12-18: yosys 0.72, nextpnr-ecp5 0.11.1, verilator 5.055, sby 0.71; uv 0.14.0) and .venv (CPython 3.12.16, cocotb 2.1.0)
- 2026-12-18 21:53 — Added scripts/fetch_docs.sh; pulled ULX3S board docs (manual, schematics v3.0.8/v3.1.7, BOM, pinout, LPF) and vendor PDFs (ECP5 datasheet + 7 tech notes, DVI 1.0, SDRAM, flash)
- 2026-12-18 21:56 — Added blinky boilerplate (rtl/blinky.sv, boards/ulx3s/top_ulx3s.sv), Makefile, Verilator + cocotb + SymbiYosys smoke tests; lint/sim/test/formal pass and detect injected bugs
- 2026-12-18 21:58 — Built first bitstream build/top_ulx3s.bit (30 FF, Fmax 284 MHz vs 25 MHz target); not yet loaded on the board (no ULX3S attached, udev rule pending)
- 2026-12-18 21:58 — Wrote docs/plan.md (scope, roadmap, changes from handoff.md, immediate steps), docs/README.md (doc index, board quick facts), README.md; initial commit
- 2026-12-18 22:02 — udev rule installed by user; make prog loaded build/top_ulx3s.bit into the ULX3S over JTAG (SRAM, volatile) without errors
- 2026-12-18 22:02 — Board identified over USB/JTAG: ULX3S 85K v3.0.8, LFE5U-85 (idcode 0x41113043); SDRAM marking still to be read off the chip (v3.0.8 production batch lists IS42S16160G-7TL, 32 MB)
- 2026-12-18 22:04 — Phase 0 closed: user confirmed LEDs counting on the board. Working mode agreed: Claude writes the RTL and walks the user through it
- 2026-12-18 22:09 — Phase 1 step 1: added rtl/video/video_timing.sv (640x480@60) with formal proof (induction at real parameters, bmc + cover on a tiny frame) and a cocotb frame-measurement test; make lint/formal now cover every module
- 2026-12-18 22:15 — Phase 1 step 2: added rtl/video/test_pattern.sv (bars, ramps, border) with cocotb reference test, sim/verilator/top_sim.sv and monitor-like simulator main_sdl.cpp; headless frame dump verified, SDL window verified against unpacked headers (libsdl2-dev itself still not installed on the host)
- 2026-12-18 22:26 — Phase 1 steps 3-5: added tmds_encoder (formal round-trip + DC balance proof), tmds_serializer (mid-pixel load across the clock domains), dvi_out, reset_sync, board PLL and ODDRX1F pads; cocotb tests against a Python TMDS model and DVI receiver at six clock phases
- 2026-12-18 22:26 — Built video bitstream (135 FF, 719 LUT; 125 MHz domain Fmax 221 MHz, 25 MHz domain 64 MHz) and loaded it into the ULX3S; picture on the monitor awaiting user confirmation. libsdl2-dev now installed, make view builds
- 2026-12-18 22:31 — Phase 1 closed: user confirmed the test pattern on a real monitor over GPDI (bars, ramps, white border on all edges)
- 2026-12-18 22:42 — Phase 2 step 1: added rtl/uart/uart_tx.sv and uart_rx.sv with cocotb tests (Python UART models, +-3% baud error, noise pulse, bad stop bit) and a bounded formal loopback check (formal/uart_loopback.sv); tests caught a one-clock gap between frames, fixed
- 2026-12-18 22:42 — UART echo on the board at 1 Mbaud verified with sw/host/uart_echo.py: 99 kB/s, bursts up to 4 kB intact; longer unbroken bursts lose about 1 byte in 7000 from oscillator drift (one-byte buffer), 115200 baud drifts faster (FT231X cannot hit it exactly)
- 2026-12-18 22:59 — Phase 2 step 2: added rtl/common/fifo_sync.sv (block-RAM FIFO, valid/ready both sides) with induction proof (order, data integrity, output handshake) and cocotb test against a Python queue; proof needed a self-reloading register in place of anyconst (not supported by the slang frontend) and ungated state invariants
- 2026-12-18 22:59 — Echo now buffers through a 1024-byte FIFO (1 block RAM); on the board a 1 MB unbroken burst at 1 Mbaud comes back intact at 100 kB/s
- 2026-12-18 23:15 — Phase 2 step 3: added rtl/host/host_bridge.sv (W/R command bytes to a 16-bit address, 32-bit data register bus; 100 ms timeout abandons half commands) with induction proof and cocotb test; host_uart.sv (uart_rx, FIFO, bridge, uart_tx); sys_regs.sv (ID, scratch, LED, buttons, frame counter, overflow flag); serial-level cocotb test of the whole path
- 2026-12-18 23:15 — Host port on the board replaces the echo; sw/host/hostlink.py (library + info/read/write/test) replaces uart_echo.py; self-test passes: 1.0 ms per round trip, 14 k writes/s, 23 k reads/s, frame counter 59.47 Hz, deliberate FIFO overflow flagged and recovered. Phase 2 closed
