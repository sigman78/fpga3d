# The fast link: an FT232H breakout in synchronous FIFO mode

The second way from the PC to the board, beside the serial line (USB serial, 3 Mbaud, 0.3 MB/s): an Adafruit FT232H breakout on header J1, with the same commands and registers
([command-stream.md](command-stream.md)). It was written for the sibling project https://github.com/sigman78/pvrfpga, which shares the board and the breakout.

In this mode the chip gives a 60 MHz clock and moves one byte on each edge, in one direction at a time. Its other modes are too slow.

Measured on the board (2026-12-28, Python): 14.88 MB/s to the FPGA and 9.8 MB/s each way at once with the loopback design; 12.9 MB/s in a block into the SDRAM, 6.5 back.

## The breakout

Adafruit product 2264. **The ULX3S header pins are not 5 V tolerant.**

The USB-C revision has headers "3V, 5V, GND, D0 to D7" and "C0 to C9, GND", the switch "I2C MODE" and 12 k pull-ups from D0 and D1 to 3.3 V; the micro-USB revision has neither switch nor pull-ups. Both work.

- **Set the switch "I2C MODE" to OFF.** On, it joins D1 to D2, and bytes with differing bits 1 and 2 arrive wrong.
- **C7:** leave open: a divider from 5 V puts about 3.5 V on it (worked out from the schematic). C8 and C9 are the LEDs.
- **5V and 3V:** connect neither to the ULX3S; only the grounds are joined.

The breakout's configuration EEPROM (93LC56B) is shipped blank, and blank means the chip starts as a UART. Step 2 writes "245 FIFO" into it once; the PC's program then switches the mode on each time.

## Wiring

Nothing else on the board uses GP/GN 0 to 7; GP0 is a primary clock input. Pin names: `boards/ulx3s/ft245.lpf`, three-state pads and input delays: `boards/ulx3s/ft245_pads.sv`.

On J1, GNn is pin 5 + 2n and GPn pin 6 + 2n (n = 0 to 6), GN7 pin 23, GP7 pin 24; pins 3, 4, 21, 22, 37, 38 are ground (from the board's KiCad file). Go by the silkscreen labels.

| Breakout | Signal | ULX3S | J1 pin | Ball |
|---|---|---|---|---|
| C5 | CLKOUT, 60 MHz | GP0 | 6 | B11 |
| D0 | data 0 | GP1 | 8 | A10 |
| D1 | data 1 | GN1 | 7 | A11 |
| D2 | data 2 | GP2 | 10 | A9 |
| D3 | data 3 | GN2 | 9 | B10 |
| D4 | data 4 | GP3 | 12 | B9 |
| D5 | data 5 | GN3 | 11 | C10 |
| D6 | data 6 | GP4 | 14 | A7 |
| D7 | data 7 | GN4 | 13 | A8 |
| C0 | RXF#, to the FPGA: low when a byte from the PC waits | GP5 | 16 | C8 |
| C1 | TXE#, to the FPGA: low when there is room for one to the PC | GN5 | 15 | B8 |
| C2 | RD#, from the FPGA: takes a byte | GP6 | 18 | C6 |
| C3 | WR#, from the FPGA: gives a byte | GN6 | 17 | C7 |
| C6 | OE#, from the FPGA: the FT232H drives the data | GP7 | 24 | A6 |
| C4 | SIWU#: held high | GN7 | 23 | B6 |
| GND | ground (USB-C revision: both pins) | GND | 3 or 4, 21 or 22 | |

GN0, beside the clock, stays empty. Rules for the wires:

- **CLKOUT's wire goes its own way**, a few centimetres from the data wires, with a ground wire twisted round it. Beside them it picks up their edges, and the FPGA counts clocks that were none
  (up to 73 bytes too many in a MB). More ground wires alone did not cure this.
- Short, 10 cm or less, with several ground wires (J1 pins 3, 4, 21, 22). Matching lengths matters less.
- Not tried: 100 nF and 10 µF from the breakout's 3V to GND.
- Wire unplugged. Plug in the ULX3S first.
- A design without these pins leaves RD#, WR# and OE# pulled up, which is idle: the wires can stay on the board.

## Setting one up from nothing

### Step 1: the breakout alone

Nothing wired, the switch OFF.

pyftdi is part of the project's environment (`pyproject.toml`); the C library and `ftdi_eeprom` are not needed. For access without root, put this in `/etc/udev/rules.d/99-ft232h.rules`:

```text
SUBSYSTEM=="usb", ATTR{idVendor}=="0403", ATTR{idProduct}=="6014", MODE="0660", GROUP="plugdev"
```

```sh
sudo udevadm control --reload && sudo udevadm trigger
lsusb | grep 0403:6014            # plug the breakout in again first: the FT232H is there
```

**The serial port's name.** The breakout shows up as a serial port too. If it is plugged in before the ULX3S it takes `/dev/ttyUSB0`, and the programs talk to the wrong one. Keep the plug order, or pass
`--port /dev/serial/by-id/...`.

### Step 2: write the EEPROM (once)

The breakout is then no UART until the EEPROM is erased (Blinka/MPSSE use afterwards is not checked).

```sh
python sw/host/ft232h_eeprom.py            # shows the image and what differs from the chip's; writes nothing
python sw/host/ft232h_eeprom.py --write    # writes it and reads it back
```

- pyftdi's own `ftconf.py` refuses a blank EEPROM, so the script makes the whole image (port A "FIFO", driver "D2XX", 150 mA).
- **The data pins are set to 4 mA with slow edges.** At 8 mA and fast they make false clock edges on CLKOUT's wire. CLKOUT, RXF# and TXE# stay at 8 mA and fast.
- A traceback "Entity not found" at the end is harmless (the USB reset after the read-back). The device is then `Adafruit FT232H-FIFO`, serial `PVR00001`.
- Not tried: erasing (`ftconf.py ftdi://ftdi:232h/1 -E -u`), FT_PROG on Windows.

### Step 3: the clock

The 60 MHz clock on C5 appears only while a program has the mode switched on:

```python
import time
from pyftdi.ftdi import Ftdi
f = Ftdi()
f.open_from_url("ftdi://ftdi:232h/1")
f.set_bitmode(0xFF, Ftdi.BitMode.RESET)
time.sleep(0.01)
f.set_bitmode(0xFF, Ftdi.BitMode.SYNCFF)
input("60 MHz on C5 now; Enter to stop")
f.close()
```

Use an oscilloscope, or step 4's design.

### Step 4: loopback through the FPGA

Now wire it. If you share the board and have a lease tool for it called `fpga-lease` (not part of this repo; the Makefile and `hostlink.py` ask it if it is there), take the lease first.

```sh
make loop-prog                              # the test design into the FPGA (SRAM only)
python sw/host/ft245_test.py --only clock   # does the FPGA see 60 MHz?
python sw/host/ft245_test.py                # everything, 100 MB in the main run
python sw/host/ft245_test.py --mb 1000      # a gigabyte
```

The test design (`boards/ulx3s/top_ft245_loop.sv`, `rtl/host/ft245_loop.sv`) sends every byte back, and the program reads its counters and CRC over the UART. `make loop` places four seeds and checks the pin cells ("Timing").
It stops at the first run that fails: the clock, a few bytes at a time, the main run with every byte compared, slow reading, slow writing, one way only, and eight patterns that change most data lines at once.
**Pass:** no wrong byte in 1 GB and at least 6 MB/s (the program's minimum; this design gives about 14). Random data alone is a kind test: both faults met on this board needed patterns.

The report says whether wrong bytes were wrong already in the FPGA (its CRC) or went wrong on the way back:

- **Too many or too few, going there:** CLKOUT's wire. To see its margin, build once with `HYSTERESIS=OFF` on `ft_clk` in the `.lpf`; a good wire has no errors even then.
- **Wrong values, on the way there:** try another input delay, `make -B loop-prog FT_DELAY=64` (0 to 96 work here, 127 does not).
- **Wrong on the way back:** shorter wires. **A hang:** `make -B loop-prog FT_READ_CLOCKS=8`. **Clock off 60 MHz:** shorter clock wire, a second ground.

### Step 5: the host port over it

The main design has the link (`FT_LINK=1`, the Makefile's default). Loading the FPGA is as before (`make prog`, over the ULX3S's own USB).

```sh
python sw/host/hostlink.py --link ft245 test
python sw/host/hostlink.py --link ft245 memtest
python sw/host/raster.py --link ft245 check
python sw/host/raster.py --link ft245 demo
```

If a program says that the FT232H hung, run it again; if it happens often, `make -B bit FT_READ_CLOCKS=8`.

## In the design

```text
pins <-> ft245_bus (60 MHz) -> fifo_async -> pipe_reg -> fifo_deep (32 KB) -> host_bridge -> host_arbiter -> register bus
                            <- fifo_async <----------------------------------------------
```

A command that has to wait holds its bridge, the FIFOs fill and the PC's write waits, so nothing is dropped. Both links can be open at once, but the other port's accesses may come into a block command: one program draws,
the other only looks. The system registers `LINKS`, `FT_TAKEN` and `FT_GIVEN` say that the link is there and count its bytes, the only thing that shows a byte lost or doubled on the wires.

## How the bus works

Datasheet section 4.4. Everything changes on the rising edge of CLKOUT.

- **Reading (PC to FPGA).** RXF# low: a byte is waiting. The FPGA drives OE# low, and the FT232H drives the data pins. At least a clock later it drives RD# low: each clock with RD# and RXF# low takes a byte. RXF# high: the data is not
  valid. Then RD# high, OE# high, and a clock with nobody driving.
- **Writing (FPGA to PC).** TXE# low: there is room. The FPGA puts a byte on the pins and drives WR# low: each clock with WR# and TXE# low gives a byte. A byte at whose clock TXE# was high was not taken and is given again.

What the gateware does with that (`rtl/host/ft245_bus.sv`):

- **Reads go at one byte in four clocks**, 15 MB/s (`READ_CLOCKS`, `FT_READ_CLOCKS` in the Makefile). The bus allows one a clock, but **do not raise it** on this breakout: at 1 the FT232H drops off
  the USB within a second when most of its data outputs change at once while it also sends to the PC; at 2 and 3 bytes are lost. Why is not known. One clock in four has no known margin.
- **Writes go at one byte in two clocks**, 30 MB/s: a refused byte is known only a clock later, and the next must not overtake it.
- Directions take turns, and one gives way after 1,024 clocks (256 for each of `READ_CLOCKS`).

## Timing

`scripts/ft245_pins.py` holds these numbers and prints the margins. Clock period 16.67 ns. FT232H, datasheet table 4.1:

| | min | max |
|---|---|---|
| CLKOUT to RXF#, TXE#, read data | 0 | 9 ns |
| RD#, WR#, OE#, write data: set-up before CLKOUT | 7.5 ns | |
| The same: hold after CLKOUT | 0 | |

ECP5 (FPGA-DS-02012 table 3.22, speed grade 6, register in the pin cell, no PLL): clock pin to output pin at most 6.8 ns; input set-up 1.46 ns with Lattice's delay; input hold without a delay 3.3 ns.
10 cm of wire is taken as 0.6 ns (estimate).

| Margin | Sum | ns |
|---|---|---|
| Outputs | 16.67 - 7.5 set-up - 6.8 clock to output - 1.2 (clock's and data's wire) | 1.17 |
| Inputs, set-up | 16.67 - 9 FT232H - 1.46 | 6.21 (our delay may be up to 3.2 ns longer than Lattice's) |
| Inputs, hold | 0 FT232H - 3.3 + 32 steps of about 25 ps | -2.5 |

- **The output margin is not proven by this arithmetic.** The 6.8 ns is for a fast 12 mA output at 2.5 V with no load. Ours are 4 mA with slow edges at 3.3 V: later by an unknown amount. 8 mA fast lost
  70 to 200 bytes in a GB on the way to the PC with the worst data, 12 and 16 mA more. That the outputs are in time is **measured on the board**, not calculated.
- **The negative hold is no error here:** the FT232H's slow outputs hold for longer than 0, and delays of 0 to 96 steps read every byte right. The delay is a number (`DELAYG`, `USER_DEFINED`) because nextpnr accepts
  `SCLK_ZEROHOLD` and sets 0. The bench (`sim/models/ft_wires.sv`) has a longer delay, so it says nothing about hold at 32 steps.
- Falling-edge outputs would miss the set-up time; if they ever do not fit, use a PLL (clock to output 4.1 ns).
- nextpnr does not time a pin against the chip outside. With the registers in the pin cells the times hold for every seed, so `make loop` (and `make bit` with the link) runs `ft245_pins.py` on the finished configuration and fails unless
  the 13 signals have their registers in the pin cells, the outputs their drive and slew rate and the inputs their delay. Only the data pins' output enable cannot go into a pin cell; it has a spare clock on both sides.

## The PC's side

`sw/host/ft232h.py`; `HostLink(link="ft245")`.

- Short writes are gathered (up to 4,096 bytes) until something is read. Call `HostLink.flush()` before a pause.
- Closing stops the FT232H's clock with bytes still inside, so the link reads a register first.
- A hung chip is reset over USB and `LinkWasReset` is raised. What was on its way is lost; only a memory block with nothing unanswered before it is done again.
- After a program was killed while sending, the next one's first bytes are often lost. So the link first sends a zero byte, which the bridge ignores, and waits 10 ms.
- An open defect: DEF-13 in [gpu-spec.md](gpu-spec.md).

## Not verified

- Which corner of J1 is pin 1; the pull-ups, switch and C7 divider (read from the schematic).
- Why the FT232H hangs and why bytes are lost at faster reads. Its supply is the suspect; no oscilloscope was used.
- The 7.5 ns set-up time is the current datasheet's; older FT2232H documents say up to 8 ns.

## Where it came from

- [archive/ft232h-link.md](archive/ft232h-link.md): plan.
- [hist/2026-12-28-ft245-link-on-the-board.md](hist/2026-12-28-ft245-link-on-the-board.md): the two faults on the board.
- [hist/2026-12-28-ft245-link-in-the-main-design.md](hist/2026-12-28-ft245-link-in-the-main-design.md): the second host port.
- [hist/2026-12-21-ft245-link-in-simulation.md](hist/2026-12-21-ft245-link-in-simulation.md): benches, proofs.
