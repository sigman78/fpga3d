# Docs

What is so now:

| Document | What is in it |
| --- | --- |
| [design.md](design.md) | **Start here.** Goals, approach, building blocks, the immediate-mode rasteriser, the API, and the design's limits |
| [gpu-spec.md](gpu-spec.md) | The specification as a checklist: limits, every capability with its state, known defects. Each item has a name (`TEX-12`, `DEF-03`) that code and documents use |
| [command-stream.md](command-stream.md) | What goes over the link: wire format, address map, registers and commands |
| [gateware.md](gateware.md) | How the FPGA's design is put together: blocks, clocks and crossings, who uses the SDRAM, the 2D unit, tests and proofs, with diagrams |
| [rasteriser.md](rasteriser.md) | Which pixels a triangle has, and the pipeline that they go through |
| [triangle-setup.md](triangle-setup.md) | From three vertices to edges and gradients: vertex buffer, culling, precision, the mip level of a triangle |
| [texturing.md](texturing.md) | Formats, filtering, mip levels, perspective, the texture cache, two textures on a pixel |
| [colour-and-alpha.md](colour-and-alpha.md) | Colour and alpha from the vertex to the memory: combining, alpha test, fog, blending, dithering |
| [graphics-api.md](graphics-api.md) | The graphics interface on the PC, and how a draw call becomes batches of shared vertices |
| [performance.md](performance.md) | Clocks, frames, limits, and how to measure them |
| [ft232h-link.md](ft232h-link.md) | The fast link: wiring, setting it up, timing |
| [timing-notes.md](timing-notes.md) | Meeting the clock: finding slow paths, what helped and what did not, running place and route |
| [plan.md](plan.md) | What is open |
| [glossary.md](glossary.md) | The terms, and which word was chosen over which |

How it came about:

| Place | What is in it |
| --- | --- |
| [hist/](hist/README.md) | An entry for each change or decision, by subject, and the phases in short |
| [archive/](archive/README.md) | The designs and plans of what is built, as they were written, and what old names mean |
| [worklog.md](worklog.md) | One line for each step, in order |

`diagrams/` has the diagrams' sources (Mermaid) and the pictures made of them (`make diagrams`), `pictures/` the pictures of the main README. `python scripts/check_refs.py` lists references to files
that do not exist.

## Reference documents

| Document | Use it for |
| --- | --- |
| `board/ulx3s-manual.md` | Board usage, programming, production batches and which SDRAM/flash each carries |
| `board/ulx3s-schematics-v308.pdf`, `-v317.pdf` | Schematics for the two common board revisions |
| `board/ECP5U85-pinout.csv` | Ball-by-ball pin functions of the 85F in CABGA381 |
| `../boards/ulx3s/ulx3s_v20.lpf` | Pin constraints used by the build; the authoritative list of port names |
| `vendor/ecp5-family-datasheet-FPGA-DS-02012.pdf` | Device resources, timing, electrical limits |
| `vendor/ecp5-sysclock-pll-FPGA-TN-02200.pdf` | `EHXPLLL` PLL |
| `vendor/ecp5-high-speed-io-FPGA-TN-02035.pdf` | `ODDRX1F` and other DDR primitives |
| `vendor/ecp5-sysio-FPGA-TN-02032.pdf` | I/O standards, including the `LVCMOS33D` pseudo-differential outputs used for GPDI |
| `vendor/ecp5-memory-FPGA-TN-02204.pdf` | Block RAM (`DP16KD`) modes and inference |
| `vendor/ecp5-sysdsp-FPGA-TN-02205.pdf` | 18×18 multipliers |
| `vendor/ecp5-sysconfig-FPGA-TN-02039.pdf` | Configuration and SPI flash boot |
| `vendor/ecp5-power-FPGA-TN-02210.pdf` | Power estimates |
| `vendor/dvi-1.0-spec.pdf` | TMDS encoding algorithm and video timing |
| `vendor/sdram-micron-256mb-sdr-MT48LC16M16A2.pdf` | SDR SDRAM commands and timing |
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
