# A 2D accelerator before the triangles, and what it taught about timing

*2026-12-19 · commit `8c11c60` · Phase 4*

The plan said "first triangles". We built a rectangle engine instead: fill, outline, copy with
transparency. In simulation it had one bug and then matched its reference model access for
access; on the board it worked on the first load. Then it took longer to make it *fit a 10 ns
clock* than it had taken to write. This entry is about both halves.

## The decision

Triangles need a lot at once: fixed-point formats, a fill rule, a Z-buffer, a reference model,
and a way to compare hardware with it. Rectangles need the same *machinery* with none of the
arithmetic: commands in registers, clipping, address computation, long runs of memory accesses,
a reference model. So the 2D accelerator became Phase 4 and everything after it moved up by one.

The interface was left open ("you decide a surface"). What was chosen:

- A **surface** is any rectangle of 16-bit pixels in the SDRAM: base address, width, height. The
  framebuffer is one. So is a sprite sheet, or a second page being drawn while the first is shown.
- Three commands: **FILL**, **BOX** (outline), **COPY** (optionally leaving out a key colour).
- Coordinates are signed; rectangles may hang over any edge and are clipped to the destination.
- A copy may overlap its own source.
- **No polling.** A register write that arrives during a command waits for it. The PC sends
  commands back to back; a read of memory waits too, so "draw, then read back" just works.

## The order it was built in

The whole stage was one working session. This is the sequence, with what each step produced and
what it ran into; the sections after it go into the parts worth more words.

1. **A change of plan, mid-sentence.** The session started as "Phase 4, first triangles". Two
   messages later it was "programmable rectangle rendering": clear to a colour, filled
   rectangle, box, copy rectangle to rectangle, "you decide a surface". Nothing had been written
   yet, so nothing was lost.
2. **The interface, on paper.** Surfaces, three commands, ten registers at bus address `0x04..`,
   signed coordinates, clipping to the destination, "writes wait while busy". Decided before any
   code, because the model, the library and the hardware all have to agree on it.
3. **The reference model** (`sim/models/blit_model.py`): registers in, memory accesses out, in a
   defined order. Then its own tests (`test_blit_model.py`, no simulator involved), which state
   each command pixel by pixel on a picture kept as a list of rows and compare.
4. **The PC library** (`sw/host/gfx.py`), written against the model through a stand-in for the
   serial link. So before any hardware existed, `g.fill(...)`, `g.copy(...)` already drew
   pictures, and the register protocol had been used end to end.
5. **Clipping, the first RTL** (`rtl/blit/blit_clip.sv`): one axis, used twice. Small enough to
   prove completely, so it got a proof before it got a test bench. This is where the reserved
   words and the three attempts at a free value happened (below).
6. **Registers, engine, top** (`blit_regs.sv`, `blit_engine.sv`, `blitter.sv`). The engine is a
   state machine of ten states: load, clip, per-row address, then either a run of writes (fill)
   or a run of reads into the line buffer followed by a run of writes (copy). A box is the same
   machine run four times with thin rectangles. A pipeline register on the way out gives the
   memory side clean signals.
7. **The test bench** (`test_blitter.py`): cocotb plays the register bus on one side and the
   memory on the other, with adjustable stalls and read delays. Every test draws with the real
   library on the model, replays the same register writes into the hardware, and compares the
   two lists of memory accesses. First run: every test failed, all at the same place, all for
   the one bug described below (`busy` after command 0). After that fix, and one in the bench
   itself (it started a second clock and a second memory for every test), they passed.
8. **Into the system** (`rtl/vgafpga_core.sv`): bus target `0x04`, fourth port on the memory
   arbiter, and the PC's own memory accesses held back while a command runs. A whole-system test
   draws through the simulated serial line, reads memory back and captures display lines.
9. **Mutation tests.** 52 deliberate bugs, each in its own copy of the tree. One survived and
   bought a new test.
10. **Synthesis, and the timing work.** By far the longest step; its own section below.
11. **The board.** `gfx.py check` (random commands on the FPGA and the model, memory compared)
    passed on the first load. The demo keeps two pages, a background surface and a sprite sheet
    in the SDRAM, redraws a page per frame with one full-screen copy and twelve keyed sprite
    copies, and flips pages on the frame boundary: 600 frames in 10.1 s, none dropped. One thing
    had to be added for the real link: the FPGA buffers 1024 incoming bytes, and commands that
    wait for drawing would overflow it, so the library keeps a rough count of the drawing time
    it has sent and asks for a reply (which waits for the drawing) before the buffer could fill.
12. **Documents**: the design description, the diagrams, the plan (rectangles became Phase 4,
    triangles Phase 5), and this entry.

Step 10 alone took longer than steps 3 to 9 together.

## The model came first

`sim/models/blit_model.py` is the specification, written before any RTL: a short Python file
whose heart is one 25-line function. Two decisions in it shaped the hardware:

1. **A copy reads a whole row, then writes it.** That alone makes sideways overlap safe.
2. **Rows go bottom-up when the destination is lower than the source.** That makes vertical
   overlap safe. One comparison (`y > src_y`) picks the direction.

The model does its memory accesses in a definite order, and that turned out to be the strongest
test available: the cocotb bench records every access the hardware makes (read or write, address,
data) and compares the list with the model's, element by element. Not "is the final picture the
same" but "did it do the same thing, word for word". A wrong address that happens to be
overwritten later, a pixel written twice, a read from the wrong place that happens to hold the
right value: all of these show.

The model is tested too, against an even plainer statement (loop over every pixel, "is it in the
rectangle and on the surface?"), so the chain is: per-pixel definition → model → hardware.

The same model runs against the real board: `python sw/host/gfx.py check` sends random commands
to the FPGA and to the model, reads the SDRAM back and compares.

## How the hardware does it

```
register bus → blit_regs → blit_engine → pipe_reg → memory arbiter (port 3) → SDRAM
```

Per rectangle: pick it (a BOX is four thin rectangles), clip it on each axis, multiply
row × width once for the destination and once for the source to get the first row's address, and
from then on each row is one addition away. Per row: a fill is one run of write requests, a word
per clock. A copy issues all the row's reads without waiting for answers (they come back in
order, a few clocks behind), stores them in a 1024-pixel block RAM, then writes the row out.

The line buffer is 17 bits wide, not 16. The extra bit says "this pixel has the key colour, leave
it out", decided when the pixel arrives from memory. The write phase then looks at one bit
instead of comparing 16.

Measured in simulation: 1.009 clocks per pixel for a clear, 2.03 for a copy, which makes a
320×240 clear about 0.8 ms and a full-screen copy about 1.6 ms. On the board the demo redraws a
full-screen background and 12 sprites every frame at a steady 60 frames a second, limited by the
display, not by the FPGA or the 1 Mbaud link.

## Things that went wrong, small

**Keywords.** `before` and `inside` are reserved words in SystemVerilog (constraint syntax and
set membership). Both were natural names for signals in a clipping module. The error messages
("unexpected before") are at least honest.

**The only functional RTL bug.** Writing command 0 (used by the library as "wait until idle")
raised `busy` for one clock. The library's own `wait()` exposed it at once: write 0, read busy,
expect 0, got 1.

**A test that failed because the design was right.** The whole-system test clears the screen and
immediately asks for the last pixel. The read correctly waited 0.8 ms for the clear, and the test
helper gave up after 0.1 ms. The fix was in the test.

**The mutation test that slipped through.** 52 bugs were injected one at a time; one survived.
With `leave_out = pixel[16]` instead of `copy && pixel[16]`, a *fill* looks at key-colour marks
left in the line buffer by an earlier *copy* and skips pixels. No test did a fill after a keyed
copy of a row that was entirely key-coloured. Now one does. The lesson is the usual one: leftover
state in a shared buffer is where the bugs are, and random tests only find them if they mix the
operations.

## A proof for "every pixel, every rectangle"

Clipping one axis has 61 input bits. No simulation covers that. The property is easy to say,
though: *a pixel is drawn exactly if it was asked for and lies on the surface.*

The trick is to make "a pixel" an input:

```systemverilog
input logic signed [19:0] p      // any pixel coordinate at all
...
wire wanted     = (p >= pos) && (p < pos + len);
wire on_surface = (p >= 0)   && (p < limit);
wire given      = !empty && (p >= first) && (p < first + count);

assert (given == (wanted && on_surface));
```

The solver chooses inputs freely, so one assertion covers all pixels and all rectangles at once.
It runs in under a second.

Getting there took three tries, and the failures are worth knowing:

- `(* anyconst *) logic [19:0] f_p;` is the yosys idiom for a free value. With the `slang`
  front end the attribute did nothing; the wire was simply undriven, and the proof "failed" with
  a counterexample that made no sense (it broke an assertion that was plainly true for the values
  shown). A proof that fails for the wrong reason is easy to believe.
- `$anyconst` as a system function is unknown to both slang and Verilator.
- An extra **input port** is understood by everything. Since the real module should not have a
  port that exists only for proofs, the properties moved into a small wrapper,
  `formal/blit_clip_check.sv`.

Later the clipping was spread over three clocks (see below), and the statement became: *whenever
the inputs have been the same for the last three clocks, the outputs are right* (`$past(x, 1..3)`).
The module's outputs depend on nothing older than three clocks, so induction a few steps deeper
than that closes the proof.

## Things that went wrong, large: 100 MHz

The first build with the blitter reached **84.9 MHz**. The design had been at 107 MHz before.
What followed was a sequence of "fix the worst path, find the next one". The numbers are from
nextpnr, same netlist, eight place-and-route seeds each time:

| State | Seeds 1–8, MHz | Passing | What limited most seeds |
| --- | --- | --- | --- |
| Register after the line RAM | 97.1 93.6 96.0 94.6 93.9 84.6 90.1 94.3 | 0 of 8 | a different path each time |
| + clipping in 3 clocks, simpler counters, `no_rw_check` | 101.3 99.9 89.8 101.0 93.6 97.8 98.0 95.3 | 2 of 8 | the register bus |
| + register stage on the bus | 100.2 100.7 96.0 95.8 106.0 95.5 105.1 98.6 | 4 of 8 | the SDRAM controller |

What each step found:

**1. A block RAM's output is late.** The first critical path started at the line buffer's output
with a clock-to-output time of **5.83 ns** — more than half the period gone before any logic. The
engine decided "skip this pixel?" from that output and fed the decision back to the RAM's address
in the same clock: 11.8 ns. The rule that came out of it: a block RAM's output goes into a
flip-flop and nowhere else. (A `pipe_reg` between the buffer and the write request; the same
rule had already been learned once, at the UART FIFO.)

**2. Three carry chains in a row.** Clipping was written as one expression: add, compare and
choose, subtract. Each of those is a carry chain, and in series they came to about 50 logic
levels. Now each has its own clock, and the engine waits three clocks per rectangle, which
nobody will ever notice.

**3. Synthesis adds logic you did not write.** The line buffer is written and read on the same
clock. Verilog says a read of the word being written returns the *old* word; the FPGA's RAM does
not promise that; so yosys quietly adds a comparator on the two addresses and a set of
flip-flops to patch the result. That comparator was on the critical path. The engine never
reads a word in the clock it is written, so `(* no_rw_check *)` on the memory tells the tool
not to bother. (This attribute does pass through slang; the synthesis log changes from
"non-transparent" to "don't care on collision" for that RAM.)

**4. The register bus had been growing all along.** Address decode, then a multiplexer over
every register of every target, then the bridge's own logic: 11 LUT levels, and each new block
with registers made it longer. The blitter's ten registers were the last straw, but not the
cause. The fix is structural: targets answer in one clock, the bridge gets the answer from
flip-flops in the next. One more clock per access, on a link where an access takes 70 µs.

**5. What is left is in the oldest module.** The SDRAM controller compares each request's row
with the open row, decides from that whether it is ready, and steers its output registers: about
9 LUT levels. Only 2 ns of that 10 to 11 ns path is logic; the rest is routing. (A guess at
why: the controller's output flip-flops want to sit near the SDRAM pins at the edge of the chip,
and what it talks to does not.)

Two side notes:

- **Seeds matter more than expected.** The same netlist ranged over 10 MHz from seed to seed.
  One build tells you very little. (nextpnr's default is not seed 1: same netlist, 91 MHz by
  default, 97 MHz with `--seed 1`.)
- **None of this showed in simulation or proof.** Every version above passed every test.

## An idea not built

There is a neat way out of the last path. While a row is open, *the open row is always the row
of the last request taken*: either that request opened it, or it was taken because it matched.
So "is this request for the open row?" is the same question as "is it for the same row as the
request before it?", and that can be answered one stage earlier, where requests are queued, with
both addresses sitting in flip-flops. The controller would get a one-bit hint instead of doing a
15-bit comparison. Better still, the hint is safe in one direction: saying "not the same row"
when it is only costs time (the row is closed and reopened), so the proof obligation is
one-sided.

It was not built, because it changes a proven module and its proof, and because of the next
section.

## The decision this ended in

Midway through the timing work the question came from the other side of the table: why hold on
to 100 MHz if it is this hard, when we could relax the goal and tighten it later? If a simple 2D
engine struggles at that frequency, back off.

That is the right instinct. 100 MHz was a round number picked when the SDRAM controller was
brought up; nothing depends on it. It does set the memory bandwidth, which is the real limit of
this design, but nothing needs that bandwidth yet. So:

- the cheap, structural fixes above stay (they are improvements at any frequency);
- the controller is left alone;
- the system clock goes down to 83 MHz, the next frequency the PLL offers, for about 20% margin.
  That is the next entry.

## Checks at the end of this step

- `make check`: lint, 22 test files, 35 proof tasks, all passing.
- Mutation tests: 52 injected, 51 caught by test or proof after the one added test. The one not
  caught removes a guard on the bus register stage that only matters if two accesses came back
  to back, which the bridge never does.
- On the board (at 100 MHz, seed 5, 106 MHz reported): host-link test and 32 MB self-test as
  before; `gfx.py check` six rounds of 60 random commands identical to the model; demo 600 frames
  in 10.1 s with 600 frames displayed; no late display lines, no dropped serial bytes.

## Angles for a write-up

- *Specification as a 30-line Python model, and comparing access by access instead of picture by
  picture.*
- *One assertion for every pixel: free inputs in formal proofs, and three ways not to declare
  one.*
- *It passed every test and missed timing by 15%: a tour of five critical paths.* The table
  above is the spine of that post.
- *The logic you did not write: read-during-write emulation around block RAM.*
- *When to stop optimising: the open-row hint we did not build.*
