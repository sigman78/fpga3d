# The FT232H link, in simulation

> Copied on 2026-12-22 from the sibling project [pvrfpga](https://github.com/sigman78/pvrfpga), commit `814b168`, unchanged below this note. "Here" is that project, and "the renderer" is pvrfpga's.
> The files it names are in this project too, brought over with it. See `../ft232h-link.md`.

2026-12-21. Item 3 of "Order of work" in `ft232h-link.md`: the gateware of the fast host
link, everything about it that can be settled without a wire. Nothing here has run on the
board.

## What is there

- `rtl/common/fifo_async.sv`: a FIFO between two clocks. Gray-coded pointers, two
  flip-flops each way, and `in_room`, the free words as the writer knows them.
- `rtl/host/ft245_bus.sv`: the state machine on the FT232H's pins, with all registers that
  go into the pin cells. `ft245_sync.sv` puts two FIFOs around it: two byte streams on the
  system clock.
- `rtl/host/ft245_loop.sv` with `boards/ulx3s/top_ft245_loop.sv`: the loopback test design.
  `make loop` builds it with four seeds and checks the pin cells
  (`scripts/ft245_pins.py`), `make loop-prog` loads it.
- `sim/models/ft232h_model.sv`: the FT232H's bus. It judges by its pins alone, checks the
  bus rules and the set-up times, puts rubbish on the data pins whenever they are not
  valid, and lets RXF# and TXE# come and go at random. `ft_wires.sv` puts the delays of
  pads, wires and clock network between it and the design.
- `sw/host/ft245_test.py`: the PC's test, itself tested against a stand-in that loses,
  doubles and damages bytes.

## Decisions

- **A byte in two clocks towards the PC.** With registers at the pins the FPGA learns that
  a byte was refused (TXE# high) when the next one is on the pins already. If TXE# is low
  again at that edge, the second byte is taken and the first is not, and giving it again
  puts it behind. So WR# is low every other clock: 30 MB/s. The way from the PC, the one
  frames take, runs at a byte a clock.
- **The FIFOs' resets act without a clock.** The FT232H's clock stands still until a PC
  program switches the mode on, and stops when it ends. A side that waits for its clock to
  be reset keeps its old pointer, and the other side takes that for words.
- **No byte taken is ever refused.** RD# goes high three bytes late at worst, so a read
  ends when fewer than four places are free. Four is exact: with three the proof and the
  bench both fail.

## Found on the way

- The plan called the inputs "comfortable". Their set-up is; their **hold** was not looked
  at: the FT232H promises 0 ns, the ECP5's pin registers want 3.3 without a delay. The
  inputs now go through the pin cells' delay.
- nextpnr takes the datasheet's mode for that delay, `SCLK_ZEROHOLD`, without a word and
  sets a delay of **0**. The number has to be given (127).
- The plan's way out for the outputs, launching on the falling edge, breaks the FT232H's
  set-up time: its inputs may change only in the 9.17 ns after its clock edge, and half a
  period later is after that. The PLL remains.
- nextpnr's "clock to async" figure (4.9 ns) is not the strobes' time. It is the data pins'
  output enable; registers in pin cells it does not time at all.
- The link said "ready" while it was in its own reset, and a byte offered then was gone. The
  bench found it (5,999 of 6,000 bytes). A clear over the UART would have hit it only if
  bytes were moving.
- The first form of the FIFO's proof used `$past`, whose registers keep a value from before a
  reset that comes between two clock edges. Induction found that as a false alarm. With
  registers reset together with the FIFO the proof closes, and 40 steps take 3 s instead of
  more than two minutes.

## Numbers

Four seeds of the test design: FT232H clock 84.5 to 91.7 MHz (60 needed), system clock 96.9
to 103.3 (83.33). 1,006 LUTs, 712 flip-flops, 3 block RAMs. The pointers
that cross between the clocks take at most 1.9 ns, far less than a period of either, so their bits arrive
together as the Gray code needs. The renderer's netlist has the
same cells as before.

Margins at the pins, worst case of both datasheets, 10 cm of wire (estimate 0.6 ns each way):

| | ns |
|---|---|
| out: 16.67 - 7.5 - 6.8 - 1.2 | 1.17 |
| in, set-up: 16.67 - 9 - 1.46 | 6.21 |
| in, hold | 0, with a delay at least Lattice's own |

Not in the first: our outputs are 8 mA at 3.3 V, the datasheet's figure is for 12 mA at
2.5 V and no load.

## Deliberate faults

25, each run through the proofs and the benches (those in the pads through `make loop`). 24
are stopped; one cannot show.

| fault | proof | bench |
|---|---|---|
| FIFO: binary writer's pointer crosses | stopped | **passes** |
| FIFO: room one word too many | stopped | stopped |
| FIFO: `out_valid` against the old read pointer | stopped | stopped |
| FIFO: read address a word late | stopped | stopped |
| FIFO: reader, or writer, is reset only by its clock (2) | stopped | stopped, by the stopped-clock tests alone |
| FIFO: one synchroniser flip-flop instead of two | passes | passes: nothing here models a flip-flop that settles late |
| bus: OE# and RD# low in the same clock | stopped | stopped |
| bus: a refused byte is not given again | stopped | stopped |
| bus: data after RXF# high is taken | stopped | stopped |
| bus: the FPGA drives while OE# is low | stopped | stopped |
| bus: no gap after a write, or after a read (2) | stopped | stopped |
| bus: a read stops at 3, or 2, free places (2) | stopped | stopped |
| bus: WR# low in every clock | stopped | stopped |
| bus: a byte is taken a clock late | stopped | stopped |
| bus: a burst never gives way to the other direction | passes: not a property there | stopped |
| bus: RD# and WR# launched on the falling edge | not run: the proof has one clock edge | stopped, by the set-up times |
| wires: no delay on the inputs | | stopped |
| wires: outputs 2 ns slower | | stopped |
| link: ready during its own reset | | stopped |
| pads: `SCLK_ZEROHOLD` | | stopped by the pin check |
| pads: RD#'s register not in the pin cell | | stopped by the pin check |
| pads: WR# with slow slew | | stopped by the pin check |

The binary pointer is the one to remember: on a simulator every flip-flop sees either all of
a change or none of it, so the bench runs on happily. Only the proof's rule, one bit a clock,
sees it.

## What only the board can show

The rate; whether the wires ring; whether the input delay is really in the path (run once
with `FT_DELAY=0` and compare); whether the 1.2 ns are there.
