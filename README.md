# Fpga3D

This is playground for a 3d video 'card' approximately of Voodoo 3D era in SystemVerilog with an open-source toolchain. 

## Quick start

Host needs `curl`, `g++` and `make`. Everything else is downloaded into the repo.

```bash
make bootstrap   # pinned OSS CAD Suite + uv + Python env into .tools/ and .venv/ (~2.5 GB)
make docs        # vendor PDFs into docs/vendor/
make check       # lint, Verilator sim, cocotb tests, formal proofs
make view        # live window with the simulated video output (needs libsdl2-dev)
make bit         # build/top_ulx3s.bit
make prog        # load it into the board (volatile); `make flash` writes the SPI flash
```

`make help` lists all targets. To call the tools directly, `source scripts/env.sh`.

With the bitstream loaded, the PC can read and write the design's registers over the board's USB
serial port:

```bash
python sw/host/hostlink.py info      # show the system registers
python sw/host/hostlink.py test      # exercise the link
python sw/host/hostlink.py memtest   # test the SDRAM word by word from the PC
python sw/host/hostlink.py bist      # in-FPGA self-test of all 32 MB, 0.4 s a pass
python sw/host/hostlink.py fb pattern          # test picture in the 320x240 framebuffer
python sw/host/hostlink.py fb image cat.png    # any picture, scaled to fit
python sw/host/hostlink.py fb scroll           # roll the picture by moving its address
python sw/host/hostlink.py fb off              # back to the built-in test pattern
python scripts/sdram_scan.py         # try a range of SDRAM pin timings on the board
```

Removing `.tools/`, `.venv/` and `build/` returns the checkout to a clean state.

## Layout

```text
rtl/              board-independent SystemVerilog
boards/ulx3s/     top-level wrapper and pin constraints for the ULX3S
sim/verilator/    C++ testbenches
sim/cocotb/       Python testbenches, run by pytest
sim/models/       simulation models of external chips
formal/           SymbiYosys jobs
sw/host/          PC-side Python tools
scripts/          bootstrap, docs fetch, worklog helper, SDRAM timing scan
docs/             plan, design overview with block diagrams, worklog, board and vendor reference
```

## Licence

MIT, see [LICENSE](LICENSE). The files in `docs/board/` and the pin constraints
`boards/ulx3s/ulx3s_v20.lpf` come from [emard/ulx3s](https://github.com/emard/ulx3s) and keep
their own licence, `docs/board/LICENSE-ulx3s.md`.
