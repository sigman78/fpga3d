# A register on the display fetch's answers

*2026-12-20 · simulation, and placed and routed: 8 of 8 seeds meet 83.33 MHz; not on the board ·
`rtl/video/fb_fetch.sv`*

One register stage in the display's line fetch took the design from 4 of 8 placements that
meet timing to 8 of 8.

## What set it off

The depth state (`2026-12-20-depth-state.md`) added an equality comparison and a few gates to
the rasteriser, and the placements went from 7 of 8 meeting 83.33 MHz to 4 of 8. None of the
failing paths was in the new logic. Four of five were this one:

    u_arbiter.tag_rd / tag_wr  ->  u_scanout.u_line_buffer.wr_addr, u_scanout.u_fetch.frame_base
    8 levels of logic, about 3.2 ns, plus about 9 ns of routing

The memory arbiter says whose answer a read's data is by looking it up in a small FIFO of
tags, in the clock the data arrives. The display's fetch used that in the same clock: to write
the line buffer, to count the column, and to end the line. The arbiter sits with the SDRAM
controller and the fetch with the display, so most of the path was wire. It had always been
the display's slowest path; with the design this full, any change anywhere moves the placement
enough to push it over.

The user had asked for the depth state to be committed and pushed "when verified", and by the
project's own rule (7 of 8 seeds) it was not.

## What was changed

`fb_fetch` keeps an answer in flip-flops for one clock before it uses it:

```systemverilog
always_ff @(posedge clk) begin
    answer      <= rsp_valid && !rst;
    answer_data <= rsp_rdata;
end

assign buf_we   = busy && answer;
assign buf_data = answer_data;
```

A line is in the buffer one clock later than before, out of the roughly 2,600 clocks a
display line lasts and the 350 or so a fetch takes. Nothing else changes: the unit counts its
answers, so an answer that is late by a clock is still the same answer, and a new line can only
be started when the last answer of the one before has been used.

Only the display's port was cut, not the arbiter's output for everyone. The other readers (the
texture cache, the blitter, the memory window, the self-test) are near enough or were not on the
list, and a register in the arbiter would have changed its proof and every reader's timing.

## Result

Eight placements each, same clock target:

| | Meet 83.33 MHz | Slowest | Middle | Mean | Fastest |
| --- | --- | --- | --- | --- | --- |
| Before the depth state | 7 of 8 | 80.56 | 89.72 | 88.64 | 92.15 |
| With the depth state | 4 of 8 | 80.64 | 84.19 | 84.19 | 87.54 |
| With this register as well | **8 of 8** | 84.52 | 90.31 | 89.93 | 93.22 |

The paths that are slowest now are all inside the rasteriser: the trilinear mix (`tex_33`), the
walk's enable (`px`), the colour multiply (`c_34`), primitive assembly's multiplier. No
placement gets `tex_33` above 94.9 MHz, so that is where the next limit is.

## Checks

`make lint`; the display's tests and the whole-design test (`test_fb_scanout.py`,
`test_core.py`, run fresh) pass with the register; `make check` on the tree that also has the
alpha blend being brought back.

## What it says

The seed table had this path at the top for some time ("slow in 8 of 8"), and it was left
because the placements met timing. A path like that is worth cutting when it is first seen and
cheap to cut, and not when it starts to fail: a failure costs a round of place and route to
find out that the change that triggered it was not at fault.
