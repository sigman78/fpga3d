# A fast link: the Adafruit FT232H breakout in synchronous FIFO mode

2026-12-21, written for the sibling project [pvrfpga](https://github.com/sigman78/pvrfpga) (commit `814b168`), which shares
the board and the breakout; brought here on 2026-12-22 for CMD-08 and changed where this project differs.

**What is here:** that commit's link: the gateware, its proofs and benches, the FT232H's model, the loopback design
and the PC's programs, changed on 2026-12-28 by what the board showed (`hist/2026-12-28-ft245-link-on-the-board.md`). How it was built and tested: `hist/2026-12-21-ft245-link-in-simulation.md`. **The main design has it too since 2026-12-28**, beside the serial line: `hist/2026-12-28-ft245-link-in-the-main-design.md`.

**On the board since 2026-12-28 (all steps done):** every byte right in both directions, also with the worst patterns; 14.8 MB/s to
the FPGA, 9.8 MB/s each way in the loop. For that the FPGA reads a byte in one clock of four: faster, the breakout loses bytes or hangs.
What has not been run here is marked "not
tried". Facts come from the FT232H datasheet
(DS_FT232H v2.0), FTDI's AN_130, Adafruit's guide and Eagle schematic, and this
repository's `boards/ulx3s/ulx3s_v20.lpf`, `docs/board/ulx3s-manual.md` and
`docs/board/ECP5U85-pinout.csv`.

## Why

The host port is a UART at 3 Mbaud through the board's own USB chip: at most 0.3 MB/s, some 4,900 bytes in a sixtieth of
a second. The demo with three solids uses 4,089 of them, with the FPGA busy a fifth of the time
(`hist/2026-12-22-demo-lit-floor.md`). The goal of 10,000 triangles a frame, 60 times a second, needs about 14 MB/s as a mesh of vertices and
indices (`goal-10k-tris.md`). Of the FT232H's modes only one gets there:

| mode | wires | speed (datasheet) |
|---|---|---|
| UART, 12 Mbaud | 2 | 1.2 MB/s |
| asynchronous FIFO | 12 | up to 8 MB/s claimed; about 1 MB/s is what people report |
| SPI through MPSSE | 4 | under 3.75 MB/s at 30 MHz |
| **synchronous FIFO** | 14 | up to 40 MB/s; expect 20 to 35 (estimate) |

In synchronous FIFO mode the FT232H gives a 60 MHz clock and moves one byte on each clock
edge, in one direction at a time.

## The breakout

Adafruit product 2264. Two revisions; both work.

| | USB-C revision | micro-USB revision |
|---|---|---|
| header 1 | 3V, 5V, GND, D0 to D7 | 5V, GND, D0 to D7 |
| header 2 | C0 to C9, GND | C0 to C9 |
| switch "I2C MODE" | yes | no |
| pull-ups | 12 k from D0 and from D1 to 3.3 V, always connected | none |

Pins are 3.3 V outputs, 5 V tolerant inputs. The ULX3S header pins are 3.3 V and **not**
5 V tolerant.

### The switch

The switch "I2C MODE" joins D1 to D2 (for I2C, where one wire is both data in and out).
**Set it to OFF.** In the ON position two bits of the data bus are shorted together and
every byte with bits 1 and 2 different arrives wrong.

The two 12 k pull-ups on D0 and D1 do no harm here.

### Pins to leave alone

- **C7**: has a divider from 5 V on the breakout, which puts about 3.5 V on the pin (my
  calculation from the schematic). It is the chip's "power save" input. Do not wire it to
  the FPGA.
- **C8, C9**: the red and green LEDs. Not part of the FIFO.
- **5V and 3V**: do not connect either to the ULX3S. Each board has its own USB power;
  only the grounds are joined.

### The EEPROM

The breakout has a configuration EEPROM (93LC56B) and it is shipped blank. Blank means the
chip starts as a UART. Synchronous FIFO needs both: "245 FIFO" written into the EEPROM
once, and the mode switched on by the PC's program each time it opens the device.

## Wiring

All on header J1 of the ULX3S, on pins nothing else on the board uses (GP/GN 0 to 7; 11 to
13 are shared with the ESP32). The clock goes to GP0, which is a primary clock input of
the FPGA.

On J1, GNn is pin 5 + 2n and GPn is pin 6 + 2n for n = 0 to 6; GN7 is pin 23 and GP7 pin
24. Pins 3, 4, 21, 22, 37, 38 are ground. Pin numbers are from the board's KiCad file; I
have not checked which corner is pin 1 on the board itself, so go by the silkscreen labels
(GP0, GN0, ...) and use the numbers as a cross-check.

| breakout | signal | direction | ULX3S | J1 pin | FPGA ball |
|---|---|---|---|---|---|
| C5 | CLKOUT, 60 MHz | to FPGA | GP0 | 6 | B11 |
| D0 | data 0 | both | GP1 | 8 | A10 |
| D1 | data 1 | both | GN1 | 7 | A11 |
| D2 | data 2 | both | GP2 | 10 | A9 |
| D3 | data 3 | both | GN2 | 9 | B10 |
| D4 | data 4 | both | GP3 | 12 | B9 |
| D5 | data 5 | both | GN3 | 11 | C10 |
| D6 | data 6 | both | GP4 | 14 | A7 |
| D7 | data 7 | both | GN4 | 13 | A8 |
| C0 | RXF#: low when a byte from the PC is waiting | to FPGA | GP5 | 16 | C8 |
| C1 | TXE#: low when there is room for a byte to the PC | to FPGA | GN5 | 15 | B8 |
| C2 | RD#: FPGA takes a byte | from FPGA | GP6 | 18 | C6 |
| C3 | WR#: FPGA gives a byte | from FPGA | GN6 | 17 | C7 |
| C6 | OE#: FT232H drives the data pins | from FPGA | GP7 | 24 | A6 |
| C4 | SIWU#: held high | from FPGA | GN7 | 23 | B6 |
| GND | ground | | GND | 3 or 4 | |
| GND (second pin, USB-C revision) | ground | | GND | 21 or 22 | |

GN0 (pin 5), beside the clock, stays empty.

Rules for the wires:

- **CLKOUT's wire on its own way**, a few centimetres from the data wires, with a ground wire twisted round it. Beside them it picks up
  their edges, and the FPGA counts clocks that were none (up to 73 bytes too many a MB). This was the first fault on the board.
- Short: 10 cm or less. At 60 MHz the margins are a few
  nanoseconds (see "Timing"). The same length matters less.
- Several ground wires, to J1 pins 3, 4, 21 and 22, all from the breakout's ground pins or pin.
- Better still, not done here: 100 nF and 10 uF between the breakout's 3V and GND.
- Wire with both boards unplugged. Then plug in the ULX3S first, the breakout second.
- Until the FPGA holds a design that knows these pins, they are inputs with weak pull-ups
  (the constraint file's default), which is safe: RD#, WR# and OE# are then high, which
  is "idle".

## Software to install

pyftdi is in the project's environment (`pyproject.toml`), and the udev
rule below is in place on this machine as `/etc/udev/rules.d/81-ft232h.rules`. `ftdi_eeprom` and the C
library are not installed and were not needed so far.

```sh
sudo apt install ftdi-eeprom libftdi1-dev        # only if the C library is wanted later
.tools/bin/uv add pyftdi                         # done; `uv sync` installs it elsewhere
```

Access without root, in `/etc/udev/rules.d/99-ft232h.rules`:

```text
SUBSYSTEM=="usb", ATTR{idVendor}=="0403", ATTR{idProduct}=="6014", MODE="0660", GROUP="plugdev"
```

then `sudo udevadm control --reload && sudo udevadm trigger`, and plug the breakout in
again.

**The serial port's name.** With a blank EEPROM the breakout shows up as a serial port
too. If it is plugged in before the ULX3S, it becomes `/dev/ttyUSB0` and the ULX3S
`/dev/ttyUSB1`, and `hostlink.py` talks to the wrong one. Either keep the plug order
(ULX3S first) or pass `--port /dev/serial/by-id/...` for the ULX3S. `openFPGALoader -b
ulx3s` finds the board by its own chip (0403:6015) and is not affected.

## Step 1: the breakout alone

Nothing wired. Switch OFF.

```sh
lsusb | grep 0403:6014            # the FT232H is there
```

## Step 2: write the EEPROM (once; done 2026-12-21, data pins changed 2026-12-28)

This changes the breakout until the EEPROM is erased: it no longer starts as a UART.
Whether Adafruit's Blinka/MPSSE use still works afterwards I have not checked.

```sh
python sw/host/ft232h_eeprom.py            # shows the image and its meaning, writes nothing
python sw/host/ft232h_eeprom.py --write    # writes it and reads it back
```

What happened here on a blank breakout:

- Read before: 256 bytes of `ff`. pyftdi's own tool, `ftconf.py`, stops there with
  "Invalid CRC or EEPROM content", with or without `-M 93c56`, so it cannot be used for the
  first write. The script makes the whole image itself: zeros, pyftdi's defaults (vendor
  0403, product 6014, 150 mA), port A's type "FIFO", driver "D2XX", 8 mA drive without slow
  slew or Schmitt inputs (the data pins at 4 mA with slow slew since 2026-12-28: byte 0x0c is 04), the EEPROM's type 0x56, and bit 7 of the USB attributes byte
  (pyftdi leaves those two at zero).
- First 16 bytes written: `01 00 03 04 14 60 00 09 80 4b 08 00 01 01 a0 12`.
- The script ends with a traceback, "Entity not found": that is the USB reset it asks for
  at the end, after the read-back. Harmless.
- After it the device is `Adafruit FT232H-FIFO`, serial `PVR00001`, URL
  `ftdi://ftdi:232h:PVR00001/1`, and `ftconf.py ftdi://ftdi:232h/1 -v` shows
  `channel_a_type: 1`. No unplugging was needed.
- Linux still makes a serial port for it (`/dev/ttyUSB1` here, the ULX3S kept
  `/dev/ttyUSB0`); pyftdi takes the device from the kernel's driver when it opens it.

Not tried: `ftdi_eeprom` with `cha_type=FIFO`, and FT_PROG on Windows (Scan and Parse, the
FT232H's "Hardware" entry, "245 FIFO", Program).

To undo: `ftconf.py ftdi://ftdi:232h/1 -E -u` (erases everything; not tried).

## Step 3: the clock, before any gateware

The 60 MHz clock on C5 appears only while a program has the mode switched on. A few lines
of Python do that and wait:

```python
import time
from pyftdi.ftdi import Ftdi

f = Ftdi()
f.open_from_url("ftdi://ftdi:232h/1")
f.set_bitmode(0xFF, Ftdi.BitMode.RESET)
time.sleep(0.01)
f.set_bitmode(0xFF, Ftdi.BitMode.SYNCFF)     # 0x40
input("60 MHz on C5 now; Enter to stop")
f.close()
```

With an oscilloscope: 60 MHz on C5. Without one, step 4's test design measures it.

Done 2026-12-21 with nothing wired: the mode switches on without an error, 64 bytes
written are accepted, nothing comes back (nothing gives any). The clock itself was not
looked at.

## Step 4: loopback through the FPGA

Done 2026-12-28. The board is needed for this: ask
first, and take the lease (`fpga-lease`), as for every use of it. If the ULX3S is not `/dev/ttyUSB0`, give its `--port`.

```sh
make loop-prog                              # the test design into the FPGA (SRAM only)
python sw/host/ft245_test.py --only clock   # does the FPGA see 60 MHz?
python sw/host/ft245_test.py                # everything, 100 MB in the main run
python sw/host/ft245_test.py --mb 1000      # the pass mark: a gigabyte
```

The test design (`boards/ulx3s/top_ft245_loop.sv`, `rtl/host/ft245_loop.sv`) sends every
byte back. Over the existing UART the program reads what it counted: the FT232H clock's
frequency, bytes taken, bytes given, and a CRC-32 of the bytes that arrived. LED 0 blinks
about once a second while the clock runs, the others count megabytes.

The program runs, in this order, and stops at the first that fails: the clock; 1 to 5,000
bytes at a time; the main run, every byte compared; the PC reading slowly (TXE# waits);
the PC writing slowly (RXF# waits); PC to FPGA only, which is the rate a frame would
get; and eight patterns that change most data lines at once, over and over. If the FT232H hangs, the program says so and resets it over the USB. When bytes are wrong it says where, which bits, and by the CRC whether they were
wrong on the way there or on the way back.

Pass: no wrong byte in 1 GB, and a rate above 6 MB/s, which was pvrfpga's need; this project's goal is 14. If bytes are wrong:

- on the way there, too many or too few: CLKOUT's wire (see "Wiring"). To see how much margin it has, build once with
  `HYSTERESIS=OFF` on `ft_clk` in the `.lpf`: a good wire has no errors even then;
- on the way there, the right number but wrong: the inputs. Try another delay, `make -B loop-prog FT_DELAY=64` (0 to
  127; here 0 to 96 are right and 127 is not, so the delay cell is in the path);
- on the way back: the outputs. Shorter wires, then the PLL (see "Timing");
- the FT232H hangs: read more slowly, `make -B loop-prog FT_READ_CLOCKS=8`;
- the clock test off 60 MHz: ringing on the clock's wire. Shorter, and the second ground.

Settings on the PC, from AN_130:

```python
f.set_latency_timer(2)                 # ms; the default 16 makes short replies slow
f.read_data_set_chunksize(16384)       # pyftdi's largest
f.write_data_set_chunksize(65536)
f.set_flowctrl("hw")
f.purge_buffers()
```

pyftdi is Python over libusb. Measured here: about 43 MB/s to the FT232H when the FPGA takes every byte at once, so at 14.8 the FPGA's
reading is the limit and pyftdi is fast enough. The C library (`ftdi_readstream` in libftdi) is not needed.

## Step 5: the host port over it

Loading the FPGA does not change: `make prog` over the ULX3S's own USB, as now. The
FT232H carries only the host port's bytes.

```sh
python sw/host/hostlink.py --link ft245 test
python sw/host/hostlink.py --link ft245 memtest
python sw/host/raster.py --link ft245 check
python sw/host/raster.py --link ft245 demo
```

Done 2026-12-28: all right, 12.9 MB/s into the SDRAM. `memtest` also makes the FPGA wait and compares the number of bytes that arrived with what was
sent. The UART stays as it is, for bring-up and as the fallback, and works at the same time; one program at a time should draw.

If a program says that the FT232H hung and was reset: run it again. If it happens often, read more slowly, `make -B bit FT_READ_CLOCKS=8`.


## How the bus works

From the datasheet, section 4.4. Everything changes on the rising edge of CLKOUT.

Reading (PC to FPGA):

1. The FT232H drives RXF# low: a byte is waiting.
2. The FPGA drives OE# low. The FT232H now drives the data pins; the first byte is there.
3. At least one clock later the FPGA drives RD# low. Each clock with RD# low and RXF# low
   is one byte taken; the next byte follows on the next clock.
4. RXF# goes high when there is no more. Data after that is not valid.
5. RD# high, then OE# high, and one clock before the FPGA drives the data pins itself.

Writing (FPGA to PC):

1. TXE# low: there is room.
2. The FPGA puts a byte on the data pins and drives WR# low. Each clock with WR# low and
   TXE# low is one byte given.
3. TXE# high: stop. The byte on the pins at that clock was not taken and must be given
   again.

What the gateware does with that: `rtl/host/ft245_bus.sv`. Reads can go at a byte a clock; on this breakout they go at a byte in **four**,
15 MB/s (`READ_CLOCKS`). At a byte a clock the FT232H drops off the USB when most of its data outputs change at once while it sends to the PC.
Writes go at a byte in **two** clocks, 30 MB/s: with registers at the pins the FPGA learns
that a byte was refused only when the next one is on the pins already, and if TXE# is low
again by then the second overtakes the first. The direction that needs the speed is the
other one.

One direction at a time. The FT232H's buffers are small (AN_130: two of 512 bytes a
direction in this mode), so the FPGA's side decides the rate.

## Timing

Datasheet table 4.1, against a clock period of 16.67 ns:

| | | min | max |
|---|---|---|---|
| CLKOUT to RXF#, TXE#, read data | t4, t5, t11 | 0 | 9 ns |
| OE# to read data | t6 | 0 | 9 ns |
| RD#, WR#, OE#, write data: set-up before CLKOUT | t7, t9, t12, t14 | 7.5 ns | |
| the same: hold after CLKOUT | t8, t10, t13, t15 | 0 | |

What that leaves the FPGA (my arithmetic, not measured):

- Out of the FPGA: 16.67 - 7.5 = 9.17 ns from CLKOUT to the FT232H having our signal. The
  ECP5 needs at most 6.8 ns of it from its clock pin to its output pin (family datasheet,
  table 3.22, speed grade 6, register in the pin cell, no PLL). The clock's wire here and
  the signal's wire there add: about 0.6 ns each for 10 cm (estimate). **1.2 ns are
  left**, and two things come out of them that the datasheet gives no number for: our
  outputs are 4 mA with slow edges at 3.3 V where its figure is for a fast 12 mA at 2.5 V, and it is for no load. (Planned as
  8 mA and fast; on the board that lost bytes and this does not. So this margin is measured, not calculated.)
  It fits, without much to spare. That is the worst case of both chips at once.
- Into the FPGA, set-up: 16.67 - 9 - 1.46 = 6.2 ns to spare with Lattice's own delay; ours may be
  longer, by less than 3.2 ns. Wire length mostly cancels.
- Into the FPGA, **hold**: this had been missed. The FT232H promises only that its outputs
  do not change before CLKOUT (0 ns). The ECP5 wants them held for 3.3 ns after it, since
  its clock takes that long to reach the registers. Without a delay in the data's way the
  FPGA could read the next byte. The pin cells have one, planned at its most and now at 32 steps, which the board chose (0 to 96 work; the bench's
  `ft_wires.sv` still has the planned delay, so it says nothing about the hold at 32; 127 steps of
  about 25 ps). With Lattice's own setting the datasheet gives a hold of 0, and that
  setting cannot be more than 127.
- Launching on the **falling** edge, an earlier version of this page's way out, does not
  work: the FT232H allows its inputs to change only from 0 to 9.17 ns after CLKOUT, and
  half a period plus 6.8 ns is outside that. In simulation the model stops it. If the
  outputs do not fit, the way out is a PLL (clock to output 4.1 ns instead of 6.8).

What place and route settles, and what it does not. nextpnr does not time a pin against
the chip outside. But with the registers in the pin cells there is nothing left for it to
decide, so the datasheet's times hold for every seed and for every design with the link in
it. `make loop` therefore reads the finished configuration (`scripts/ft245_pins.py`) and
fails unless all 13 pins have their registers in the pin cells, the outputs their drive
and slew rate, and the inputs their delay. Found on the way: nextpnr accepts the
datasheet's `SCLK_ZEROHOLD` mode for the delay and sets it to 0; the number has to be
given. The one register that cannot go into a pin cell is the data pins' output enable (up
to 4.9 ns to the pins in four seeds); it has a spare clock on both sides.

## Gateware changes

Built (order of work, 3):

| file | what |
|---|---|
| `rtl/common/fifo_async.sv` | a FIFO between two clocks (Gray-coded pointers), 2,048 bytes in one block RAM. Proved for all time, for any two clocks: `formal/fifo_async.sby` |
| `rtl/host/ft245_bus.sv` | the pins' state machine on the FT232H's clock, with the registers for the pin cells. Proved against an FT232H that does anything: `formal/ft245_bus.sby` |
| `rtl/host/ft245_sync.sv` | the two together: bytes in and out on the system clock, with valid and ready |
| `rtl/host/ft245_loop.sv` | step 4's test design: loopback, counters, CRC, the clock's frequency |
| `boards/ulx3s/ft245_pads.sv`, `ft245.lpf` | three-state pins and input delays; the pins by name (beside `ulx3s_v20.lpf`, not in it) |
| `boards/ulx3s/top_ft245_loop.sv` | step 4's top; `make loop`, `make loop-prog` |
| `sim/models/ft232h_model.sv`, `ft_wires.sv` | the FT232H's bus for the benches, with its rules and set-up times checked; the delays between it and the registers |

For the main design:

| file | what |
|---|---|
| `rtl/host/host_ft245.sv` | `ft245_sync` and a `host_bridge`, the counterpart of `host_uart.sv`. `host_bridge` already takes and gives bytes with valid and ready, so it is used unchanged, and the pause the UART never had comes for free: when the bridge is busy the FIFO fills, RD# stays high, and the PC's write waits |
| `rtl/common/fifo_deep.sv` | 32 KB between the two, since 2026-12-29: what the PC sends while the rasteriser is busy. Proved: `formal/fifo_deep.sby` |
| `rtl/host/host_arbiter.sv` | two bridges, one register bus: whichever has a request gets it, the other waits, and is passed at most once. Proved: `formal/host_arbiter.sby` |

Changed:

| file | what |
|---|---|
| `rtl/vgafpga_core.sv` | the second host port; `FT_LINK=0` leaves it out |
| `boards/ulx3s/top_ulx3s.sv` | the link's ports and `ft245_pads`, as in `top_ft245_loop.sv` |
| `Makefile` | `ft245.lpf` and the pin check for the whole design too; the third clock counts in `make seeds`; `FT_LINK=0` builds without the port |
| `sys_regs` | `LINKS`: the port is there; `FT_TAKEN`, `FT_GIVEN`: bytes each way. No error counter: the bus has nothing to count but the bytes |

Checks, as for everything else here (the first two and the faults are done, see
`hist/2026-12-21-ft245-link-in-simulation.md`):

- a model of the FT232H's bus in the Verilator bench (RXF#/TXE# that come and go at random,
  bytes offered and taken, the rules above as assertions: no RD# without OE# a clock
  before, never both directions, no data driven while OE# is low);
- `fifo_async` proved (no byte lost, none twice, never read empty or written full);
- a cocotb test of the register port through it, the same commands as the UART's test;
- deliberate faults: OE# and RD# in the same clock, the byte at TXE# going high not given
  again, data after RXF# high taken, the bus driven during a read.

Measured with it: 12.9 MB/s in a block to the SDRAM, of the link's 14.8, so the bridge keeps up. Every command still waits for the drawing before
it (`command-stream.md`, rough edge 1); how far that is what limits the triangle rate now was not measured.

## Software changes

`sw/host/hostlink.py`:

- `--link uart|ft245` in every program, `HostLink(link="ft245")` in Python. The transport is `sw/host/ft232h.py`, which behaves as `serial.Serial` does;
- short writes are gathered until something is read; `flush()` before a pause;
- before closing it waits for a reply, since closing stops the FT232H's clock with bytes still inside;
- the count of unanswered bytes (`UNANSWERED_MAX`) is for the UART only: over the FT232H a
  full FIFO makes the PC's write wait, nothing is lost. That settles DEF-07 for this link;
- a hang: the chip is reset and `LinkWasReset` raised; a memory block with nothing unanswered before it is done again by itself.

Not done: larger blocks a command (65,536 values is what the count's 16 bits hold); one block is 9 ms of the link.

`sw/host/ft245_test.py`: step 4's test.

## Order of work

1. Install, udev rule, step 1.
2. EEPROM (step 2), clock (step 3).
3. `fifo_async`, `ft245_sync`, the bus model, the loopback design; simulation. (Done
   2026-12-21 in pvrfpga, brought here on 2026-12-22.)
4. Wire, loopback on the board (step 4). (Done 2026-12-28: 14.8 MB/s to the FPGA, no wrong byte.)
5. `host_ft245`, the second port in `vgafpga_core`, `hostlink.py --link ft245`; the bench and
   cocotb; 16 seeds with the third clock. (Done 2026-12-28.)
6. Step 5 on the board; the demo over it. (Done 2026-12-28.)
7. `gpu-spec.md`: CMD-08 and DEF-07 get the port and its measured rate. (Done.)

The board and the breakout are shared with pvrfpga: steps 4 and 6 need it, and the wires stay
on J1 between runs, where they do not disturb a design that leaves those pins alone.

## Not verified

- Which corner of J1 is pin 1 on the board (go by the silkscreen names).
- The breakout's pull-ups, switch wiring and the divider on C7 are read from Adafruit's
  schematic, not from their text.
- All rates and timing margins above are from datasheets and arithmetic.
- The FT232H's set-up time of 7.5 ns is the datasheet's (table 4.1) as read for this page.
  FTDI's older documents on the FT2232H have other figures, up to 8 ns, which would leave
  0.7 ns.
- Why the FT232H hangs when it reads out fast while sending, and why bytes are lost when it is read in one clock of two or three. Its supply is
  the suspect; nothing was measured with an oscilloscope.
- How much margin one clock in four has: one in three already fails with `00 ff`.
