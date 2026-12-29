# The FT232H link on the board: a disturbed clock, and a chip that trips over its own outputs

2026-12-28. Step 4 of `ft232h-link.md`: the add-on (a breakout with an FT232H, a clone of Adafruit's, on
loose wires to J1) meets the FPGA. In simulation and in the datasheets everything fitted. On the board there were two
faults, both invisible with random data at first, and neither was what it looked like.

**Where it stands:** every pattern right in both directions, 14.8 MB/s to the FPGA (goal 14), 9.8 MB/s each way in the loop.
The price: the FPGA takes a byte from the FT232H in one clock of four, where the bus allows one in each.

## Fault 1: bytes too many

Random data passed by the gigabyte, nearly: 3 bytes lost in 1 GB. All eight places looked at had the same three byte values,
so the data mattered. With `00 ff 00 ff ...` the FPGA counted 38 to 73 bytes too many in every MB.

- First explanation: ground bounce, since there was one ground wire for 15 signals. More grounds were added, and it got **worse**
  (from 9 of 171 blocks wrong to 104 of 128). The explanation was wrong, or at best a small part.
- What told more: sequences instead of pairs. `00 ff 0f` (eight lines rise together, fall in two steps) failed;
  `ff 00 0f` (fall together, rise in two steps) did not, in 72 MB. And leaving out any one of D0, D1, D2, D4 cured it, leaving out
  D3, D5, D6 or D7 did not. A shared ground or supply does not know which line is which. A wire beside others does.
- Which wire was the victim? RD# at the FT232H would give the same extra bytes. Three builds with stronger strobes: no change.
- The probe that settled it: the ECP5's inputs have hysteresis, on by default. With it **off on the clock pin alone** the errors went
  from 1.4 to 28,000 a MB. A fault made 20,000 times larger can be measured in a second and a half per pattern.
- The user moved CLKOUT's wire away from the data wires: 0 errors in 570 MB, and 0 with the probe build too. The probe
  shows margin where the normal build can only show "no error so far".

On the way, the FT232H's data outputs went from 8 mA fast to 4 mA slow (its EEPROM), the FPGA's outputs too, and the FPGA's input
delay from 127 steps to 32: 0 to 96 work, 127 no longer does.

## Fault 2: the FT232H drops off the USB

What was left: with `00 ff` in the loop the USB transfer died within a second, and only a USB reset brought the chip back. On one
USB port its 60 MHz clock stopped as well. One of six random runs of 1 GB died too, after the clock wire was moved.

Explanations that did not survive a test:

| explanation | test | result |
|---|---|---|
| USB port or cable | other port, other cable | hangs |
| the USB side cannot take the pattern | the chip's own MPSSE loopback, no wire switching | clean (at 3 MB/s) |
| the FPGA's eight outputs switching at once | D0 to D3 a clock before D4 to D7 | hangs |
| a disturbed strobe | RD#, WR#, OE# at 8 mA slow, 8 fast, 12 fast | hangs |
| the FPGA driving the wires at all | the two directions separated, below | **the other way round** |

A loop has the same bytes in both directions, so it cannot say which one hurts. Two small changes to the loop design can: send back
`byte xor noise`, or send back `55 aa` whatever arrives.

| PC sends | FPGA sends back | |
|---|---|---|
| `55 aa`, `00 ff`, `00 7f` | noise | hangs, 9 of 9 |
| random, `00 0f` | `55 aa` or `00 ff` | clean, 9 of 9 |

So it is the FT232H's **own** outputs, while it is sending to the PC. One direction alone never hung, and neither did writing and
reading strictly in turns. Why, is not known: its 3.3 V or its ground dipping is the likely thing, and the board is a clone whose regulator
and capacitors nobody has looked at. No measurement with an oscilloscope was made.

## The way out

The user asked whether going slower would help. The 60 MHz are the chip's, but how often RD# is low is the FPGA's choice:

| RD# low in one clock of | to the FPGA | worst patterns in the loop |
|---|---|---|
| 1 | about 43 MB/s | hangs within a second |
| 2 | | no hang, bytes lost on the way there |
| 3 | 19.4 MB/s | no hang, `00 ff` loses about 60 to 220 bytes a MB |
| **4** | **14.8 MB/s** | clean, over 700 MB |
| 8 | | clean, 100 MB |

Why bytes are lost at 2 and 3 was not looked for. 4 is the next step after one that fails, so there is little known margin:
capacitors at the breakout's 3V pin are still worth having.

Not built: scrambling what the PC sends, so that the wires always carry noise. It would only have made the hang rare.

## What changed

- `ft245_bus.sv`: `READ_CLOCKS`, 1 as before or a power of two. `ft245_sync.sv`, `ft245_loop.sv` and `make loop` use 4
  (`FT_READ_CLOCKS`). A burst is as many times longer, so that it has as many bytes.
- `ft245.lpf` 4 mA slow, `FT_DELAY` 32, the EEPROM script's data pins 4 mA slow (it now says whether the chip holds its image already:
  it does).
- `ft245_test.py`: a run `patterns`, eight of them. A hang is reported and the chip reset; a chip found hung is reset when it is opened.

## Checks

- Proof for all time at 1 and at 4, with the pace itself as a property. The bench runs everything at both, 10 runs.
- Five deliberate faults in the pacing: four stopped by proof and bench, the fifth (the parameter not passed on) by the bench alone.
- `FT_READ_CLOCKS=1` on the board: `patterns` fails with the hang, resets the chip, and the next program runs.
- The final build: 1 GB of random data in the loop and 240 MB of patterns, no wrong byte.

## For a write-up

- Random data is a kind test. Both faults needed `00 ff`, and the test program did not have it.
- Turn a rare error into a frequent one before looking for its cause: hysteresis off is a free oscilloscope for a clock wire.
- Use sequences of three: they tell rising from falling.
- A loopback cannot say which direction hurts, until one of them carries noise.
- "More grounds" was good advice and the wrong diagnosis.
