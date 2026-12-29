# Top-level build. Every tool comes from .tools/ and .venv/ (`make bootstrap`).
SHELL := bash
.DEFAULT_GOAL := help

ROOT  := $(CURDIR)
TOOLS := $(ROOT)/.tools

# .venv/bin goes first: oss-cad-suite ships its own python3, which would
# otherwise shadow the venv and break cocotb. Keep in sync with scripts/env.sh.
export PATH := $(ROOT)/.venv/bin:$(TOOLS)/bin:$(TOOLS)/oss-cad-suite/bin:$(PATH)
export UV_CACHE_DIR := $(TOOLS)/cache/uv
export UV_PYTHON_INSTALL_DIR := $(TOOLS)/python
export UV_PYTHON_PREFERENCE := only-managed

# FAST=1: yosys and nextpnr of ecp5-fast-tools (https://github.com/sigman78/ecp5-fast-tools), in one folder for all projects of this PC.
# The number is their version. Everything else still comes from .tools/.
ECP5_FAST := $(HOME)/.local/share/ecp5-fast/1
ifdef FAST
  ifeq ($(wildcard $(ECP5_FAST)/bin/nextpnr-ecp5),)
    $(error FAST=1 needs the tools in $(ECP5_FAST): https://github.com/sigman78/ecp5-fast-tools)
  endif
  export PATH := $(ROOT)/.venv/bin:$(ECP5_FAST)/bin:$(PATH)
  PNR_FAST := --router fast --parallel-refine
endif

BUILD     := build
TOP       := top_ulx3s
LPF       := boards/ulx3s/ulx3s_v20.lpf
FT_LPF    := boards/ulx3s/ft245.lpf
# The pins of the FT232H link (docs/ft232h-link.md), and its test design (`make loop`), a top of its own.
LOOP_TOP  := top_ft245_loop
LOOP_RTL  := boards/ulx3s/$(LOOP_TOP).sv boards/ulx3s/ft245_pads.sv boards/ulx3s/pll_sys.sv
BOARD_RTL := $(filter-out boards/ulx3s/$(LOOP_TOP).sv,$(sort $(wildcard boards/ulx3s/*.sv)))
RTL       := $(shell find rtl -name '*.sv' | sort)

# Port declarations of the ECP5 primitives (PLL, DDR cells), for lint only.
ECP5_CELLS := $(TOOLS)/oss-cad-suite/share/yosys/ecp5/cells_bb.v

# ULX3S 85F: LFE5U-85F-6BG381C
NEXTPNR_DEVICE := --85k --package CABGA381 --speed 6
# Where the block RAMs of the depth buffer and the texture cache go: the
# design does not meet the clock without it (scripts/ram_floorplan.py).
FLOORPLAN := scripts/ram_floorplan.py

# Baud rate of the USB serial link: 3 Mbaud is the most the board's USB chip does. To try
# another: make -B bit UART_BAUD=1000000, and --baud 1000000 for the programs in sw/host.
UART_BAUD ?= 3000000
# System clock: 500 MHz / SYS_DIV. 6 is 83.3 MHz, 5 is 100 MHz (boards/ulx3s/pll_sys.sv).
# The SDRAM pin timing below belongs to this choice and has to be measured again for another.
SYS_DIV ?= 6
# SDRAM pin timing, see boards/ulx3s/sdram_pads.sv and scripts/sdram_scan.py.
SDRAM_PHASE_DEG  ?= 255
SDRAM_READ_DELAY ?= 6
# Place and route starts from a random arrangement, and the clock frequency it
# reaches varies by several percent with the seed of that randomness. If a
# build misses the clock frequency by a little, another seed may well meet it:
#   make bit SEED=1
SEED ?= 1

# Delay on the FT232H link's inputs, in steps of about 25 ps, 0 to 127 (boards/ulx3s/ft245_pads.sv).
# On the board 0 to 96 work and 127 does not.
FT_DELAY ?= 32

# The FPGA takes a byte from the FT232H every so many clocks of 60 MHz (rtl/host/ft245_bus.sv; a power of two).
# 4: 14.8 MB/s. With 2 bytes are lost, with 1 the FT232H hangs, on this breakout and these wires.
FT_READ_CLOCKS ?= 4

# The FT232H link in the main design: 1 with it, 0 without (its pins then do nothing).
#   make -B bit FT_LINK=0
FT_LINK ?= 1

# How many lint runs, test files and formal jobs to run side by side.
JOBS ?= $(shell nproc)

.PHONY: help bootstrap docs diagrams lint synth pnr seeds bit prog flash loop loop-prog sim view test formal check clean

# A recipe that fails leaves no target behind. Without this, place and route
# that misses the clock frequency still writes its result, and the next
# `make bit` would pack that into a bitstream without a word.
.DELETE_ON_ERROR:

help:
	@echo "setup:   bootstrap  docs  diagrams (render docs/diagrams/*.mmd, see scripts/bootstrap_diagrams.sh)"
	@echo "checks:  lint  sim  test  formal  check (= all four); run side by side, JOBS=N to limit"
	@echo "         test and formal pass over what has not changed since it passed; FRESH=1 runs all"
	@echo "replay:  frames of the Quake 2 level on the rasteriser's RTL: clocks, and a digest of the pixels (PAK=...)"
	@echo "view:    live window showing the simulated video output (needs libsdl2-dev)"
	@echo "build:   synth  pnr  bit;  seeds (place with 8 seeds, print each one's worst path)"
	@echo "         FAST=1 with any of them: patched yosys and nextpnr, less time (see ECP5_FAST in the Makefile)"
	@echo "board:   prog (load into SRAM, lost at power-off)  flash (write SPI flash)"
	@echo "FT232H:  loop (the link's test design, 4 seeds, pin cells checked)  loop-prog (load it)"
	@echo "other:   clean"

bootstrap:
	./scripts/bootstrap.sh

docs:
	./scripts/fetch_docs.sh

# Block diagrams: Mermaid sources rendered to SVG. The SVG files are committed;
# the renderer is only needed to change one (scripts/bootstrap_diagrams.sh).
MMDC     := $(TOOLS)/mermaid/node_modules/.bin/mmdc
DIAGRAMS := $(patsubst %.mmd,%.svg,$(sort $(wildcard docs/diagrams/*.mmd)))

diagrams: $(DIAGRAMS)

docs/diagrams/%.svg: docs/diagrams/%.mmd docs/diagrams/mermaid.json
	@test -x $(MMDC) || { echo "Mermaid renderer not installed: run scripts/bootstrap_diagrams.sh"; exit 1; }
	PATH="$(TOOLS)/node/bin:$$PATH" PUPPETEER_CACHE_DIR=$(TOOLS)/cache/puppeteer \
	    $(MMDC) -q -c docs/diagrams/mermaid.json -b white -i $< -o $@
	@# Labels are plain SVG text (htmlLabels off in mermaid.json), one element
	@# per word with the space in front. Viewers other than browsers drop that
	@# space unless the file asks for white space to be kept.
	sed -i '0,/<svg /s//<svg xml:space="preserve" /' $@

# --- host-side checks ---------------------------------------------------------

# Lints the board top and the FT232H link's test design, then every rtl/ module on its own, with and without the
# formal properties (JOBS at a time). Relies on one module per file, named
# after the file. Vendor files are waived in boards/ulx3s/lint.vlt.
lint:
	verilator --lint-only -Wall --top-module $(TOP) boards/ulx3s/lint.vlt \
	    $(BOARD_RTL) $(RTL) -v $(ECP5_CELLS)
	verilator --lint-only -Wall --top-module $(LOOP_TOP) boards/ulx3s/lint.vlt \
	    $(LOOP_RTL) $(RTL) -v $(ECP5_CELLS)
	@for f in $(RTL); do echo "$$f"; echo "$$f -DFORMAL"; done | xargs -P $(JOBS) -L 1 bash -c \
	    'verilator --lint-only -Wall $$1 --top-module $$(basename $$0 .sv) $(RTL) || { echo "lint failed: $$0 $$1"; exit 1; }'
	@echo "lint: $(words $(RTL)) modules, each with and without FORMAL"
	verilator --lint-only -Wall --top-module top_sim sim/verilator/top_sim.sv $(RTL)

# The video simulator is built twice from the same sources: headless for
# `make sim`, and with the SDL2 window for `make view`.
SIM_VIDEO_SRC  := sim/verilator/top_sim.sv $(RTL) sim/verilator/main_sdl.cpp
VERILATE_VIDEO := verilator --cc --exe --build -j 0 -Wall -O3 --top-module top_sim -o sim_video

sim:
	@mkdir -p $(BUILD)/sim/video
	$(VERILATE_VIDEO) -Mdir $(BUILD)/sim/video -CFLAGS "-O2" $(SIM_VIDEO_SRC)
	$(BUILD)/sim/video/sim_video --headless --frames 2 --dump $(BUILD)/sim/video/frame.ppm

view:
	@pkg-config --exists sdl2 || \
	    { echo "SDL2 development files not found: sudo apt install libsdl2-dev"; exit 1; }
	@mkdir -p $(BUILD)/sim/view
	$(VERILATE_VIDEO) -Mdir $(BUILD)/sim/view \
	    -CFLAGS "-O2 -DHAVE_SDL $$(pkg-config --cflags sdl2)" \
	    -LDFLAGS "$$(pkg-config --libs sdl2)" $(SIM_VIDEO_SRC)
	$(BUILD)/sim/view/sim_video

# Frames of the Quake 2 level drawn on the rasteriser's RTL at the board's sizes, with the clocks that each takes and a
# digest of the pixels written: for comparing two designs, with no placing and no board. PAK is the game's (sw/host/walk.py).
#   make replay PAK=~/games/quake2-demo/baseq2/pak0.pak            (REPLAY="--csv" for each frame's numbers)
PAK    ?=
REPLAY ?= --link 6.5
REPLAY_RTL := $(sort $(wildcard rtl/rast/*.sv rtl/common/*.sv))

.PHONY: replay
replay: $(BUILD)/replay/frames.bin
	@verilator --cc --exe --build -j 0 -O3 -Wall --assert --top-module rasteriser -GDEPTH_WORDS=76800 \
	    -Mdir $(BUILD)/replay/sim -CFLAGS -O2 -o replay $(REPLAY_RTL) sim/replay/replay.cpp > $(BUILD)/replay/build.log 2>&1 \
	    || { cat $(BUILD)/replay/build.log; exit 1; }
	@$(BUILD)/replay/sim/replay $< $(REPLAY)

$(BUILD)/replay/frames.bin: sim/replay/capture.py $(wildcard sw/host/*.py) sw/host/routes/demo1.txt
	@test -n "$(PAK)" || { echo "make replay PAK=.../pak0.pak: the level's file"; exit 1; }
	python sim/replay/capture.py $(PAK) $@ > /dev/null

# Each test file builds in its own directory, so they can run side by side.
# A test file is passed over while nothing it reads has changed since it last
# passed (sim/cocotb/conftest.py keeps the list); FRESH=1 runs them all.
FRESH ?=

test:
	pytest -n $(JOBS) $(if $(FRESH),--fresh)

# One proof job per .sby file, JOBS at a time; sby runs the tasks inside a file
# side by side too. It is started without make's MAKEFLAGS: with them it takes
# itself for a part of this make's job pool, which a plain recipe line has no
# way into, and runs its tasks one after another. A job that passes leaves build/formal/<name>.ok behind and is
# passed over until its .sby file, a file in its [files] section or the
# toolchain changes. A job that fails makes the target fail once all have
# finished.
#   make formal SBY=formal/pipe_reg.sby      one file only
#   make formal FRESH=1                      all of them, changed or not
SBY ?= $(sort $(wildcard formal/*.sby))
FORMAL_OK := $(patsubst formal/%.sby,$(BUILD)/formal/%.ok,$(SBY))
sby_files  = $(shell awk '/^\[files\]/ {f=1; next} /^\[/ {f=0} f && NF && substr($$1,1,1) != "\#" {print $$NF}' $(1))

define formal_needs
$(BUILD)/formal/$(1).ok: formal/$(1).sby $(call sby_files,formal/$(1).sby) $(wildcard $(TOOLS)/oss-cad-suite/VERSION)
endef
$(foreach s,$(SBY),$(eval $(call formal_needs,$(basename $(notdir $(s))))))

$(BUILD)/formal/%.ok:
	@echo "$*" >> $(BUILD)/formal/ran
	@set -o pipefail; env -u MAKEFLAGS -u MFLAGS sby -f --prefix $(BUILD)/formal/$* formal/$*.sby \
	    | grep --line-buffered -E "DONE|reached cover|failed assertion|ERROR"
	@touch $@

formal:
	@mkdir -p $(BUILD)/formal
	@: > $(BUILD)/formal/ran
	@$(MAKE) -s -k -j $(JOBS) $(if $(FRESH),-B) $(FORMAL_OK)
	@echo "formal: pass, $(words $(SBY)) job files; run now: $$(sort $(BUILD)/formal/ran | xargs echo | sed 's/^$$/none (nothing they read has changed)/')"

check: lint sim test formal

# --- bitstream ----------------------------------------------------------------

synth: $(BUILD)/$(TOP).json
pnr:   $(BUILD)/$(TOP).config
bit:   $(BUILD)/$(TOP).bit

$(BUILD)/$(TOP).json: $(BOARD_RTL) $(RTL)
	@mkdir -p $(BUILD)
	yosys -m slang -q -l $(BUILD)/yosys.log \
	    -p "read_slang --top $(TOP) -G SYS_DIV=$(SYS_DIV) -G UART_BAUD=$(UART_BAUD) -G SDRAM_PHASE_DEG=$(SDRAM_PHASE_DEG) -G SDRAM_READ_DELAY=$(SDRAM_READ_DELAY) -G FT_LINK=$(FT_LINK) -G FT_DELAY=$(FT_DELAY) -G FT_READ_CLOCKS=$(FT_READ_CLOCKS) $^ $(ECP5_CELLS); \
	        synth_ecp5 -top $(TOP) -json $@"

# Place and route with several seeds side by side, and print each one's worst
# path on the system clock, then the registers where the slow paths end over
# all the seeds (scripts/seed_table.py): how much of the timing is the design
# and how much the luck of one placement.
#   make seeds            make seeds SEEDS="1 2 3"
# Most placements take 4 to 10 minutes, a few 15 to 25, and now and then
# one's routing does not come to an end. A placement is stopped after
# SEED_MINUTES and counted as not meeting the clock, so that a round of work
# does not wait for the slowest; for a verdict that counts, give them longer:
#   make seeds SEEDS="1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16" SEED_MINUTES=40
# Each takes about 1 GB of memory, and they run side by side.
SEEDS ?= 1 2 3 4 5 6 7 8
SEED_MINUTES ?= 15

seeds: $(BUILD)/$(TOP).json $(LPF) $(FT_LPF) $(FLOORPLAN)
	@mkdir -p $(BUILD)/seeds
	@for n in $(SEEDS); do \
	    rm -f $(BUILD)/seeds/$$n.log $(BUILD)/seeds/$$n.json; \
	    timeout $(SEED_MINUTES)m nextpnr-ecp5 $(NEXTPNR_DEVICE) $(PNR_FAST) --json $< --lpf $(LPF) --lpf $(FT_LPF) --seed $$n \
	        --pre-place $(FLOORPLAN) \
	        --textcfg $(BUILD)/seeds/$$n.config --report $(BUILD)/seeds/$$n.json --detailed-timing-report \
	        -q -l $(BUILD)/seeds/$$n.log > /dev/null 2>&1 & \
	done; wait
	@python scripts/seed_table.py $(patsubst %,$(BUILD)/seeds/%.log,$(SEEDS))

$(BUILD)/$(TOP).config: $(BUILD)/$(TOP).json $(LPF) $(FT_LPF) $(FLOORPLAN) scripts/ft245_pins.py
	nextpnr-ecp5 $(NEXTPNR_DEVICE) $(PNR_FAST) --json $< --lpf $(LPF) --lpf $(FT_LPF) --seed $(SEED) --pre-place $(FLOORPLAN) \
	    --textcfg $@ --report $(BUILD)/$(TOP).report.json -q -l $(BUILD)/nextpnr.log
	@grep -E "TRELLIS_(FF|COMB|IO):|DP16KD:|MULT18X18D:|EHXPLLL:" $(BUILD)/nextpnr.log | tail -n 6
	@grep -E "Max frequency" $(BUILD)/nextpnr.log | tail -n 4
	$(if $(filter 1,$(FT_LINK)),python scripts/ft245_pins.py --lpf $(FT_LPF) --delay $(FT_DELAY) $@)

$(BUILD)/$(TOP).bit: $(BUILD)/$(TOP).config
	ecppack --compress $< $@

# The board is shared with other projects: `fpga-lease` says who has it, and
# stops this if it is somebody else (`fpga-lease --help`).
BOARD_IS_OURS = ! command -v fpga-lease > /dev/null || fpga-lease guard

prog: $(BUILD)/$(TOP).bit
	@$(BOARD_IS_OURS)
	openFPGALoader -b ulx3s $<

flash: $(BUILD)/$(TOP).bit
	@$(BOARD_IS_OURS)
	openFPGALoader -b ulx3s -f $<

# The FT232H link's test design (docs/ft232h-link.md, step 4). Its registers
# sit in the pin cells, so the pins' timing is the same for every seed and in
# every design that has the link; scripts/ft245_pins.py checks that they do and
# prints the arithmetic. The seeds are for the logic behind them. The bitstream
# is seed 1's.
LOOP_SEEDS ?= 1 2 3 4

loop: $(BUILD)/$(LOOP_TOP).bit

$(BUILD)/$(LOOP_TOP).json: $(LOOP_RTL) $(RTL)
	@mkdir -p $(BUILD)
	yosys -m slang -q -l $(BUILD)/loop_yosys.log \
	    -p "read_slang --top $(LOOP_TOP) -G SYS_DIV=$(SYS_DIV) -G UART_BAUD=$(UART_BAUD) -G FT_DELAY=$(FT_DELAY) -G FT_READ_CLOCKS=$(FT_READ_CLOCKS) $^ $(ECP5_CELLS); \
	        synth_ecp5 -top $(LOOP_TOP) -json $@"

$(BUILD)/$(LOOP_TOP).config: $(BUILD)/$(LOOP_TOP).json $(LPF) $(FT_LPF) scripts/ft245_pins.py
	@mkdir -p $(BUILD)/loop
	@pids=; for n in $(LOOP_SEEDS); do \
	    nextpnr-ecp5 $(NEXTPNR_DEVICE) $(PNR_FAST) --json $< --lpf $(LPF) --lpf $(FT_LPF) --seed $$n \
	        --textcfg $(BUILD)/loop/$$n.config -q -l $(BUILD)/loop/$$n.log & pids="$$pids $$!"; \
	done; for p in $$pids; do wait $$p || exit 1; done
	python scripts/ft245_pins.py --lpf $(FT_LPF) --delay $(FT_DELAY) $(patsubst %,$(BUILD)/loop/%.config,$(LOOP_SEEDS))
	cp $(BUILD)/loop/$(firstword $(LOOP_SEEDS)).config $@

$(BUILD)/$(LOOP_TOP).bit: $(BUILD)/$(LOOP_TOP).config
	ecppack --compress $< $@

loop-prog: $(BUILD)/$(LOOP_TOP).bit
	@$(BOARD_IS_OURS)
	openFPGALoader -b ulx3s $<

clean:
	rm -rf $(BUILD)
