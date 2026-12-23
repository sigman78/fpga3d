# Colour in perspective in the demo: a lit floor

*2026-12-22. `raster.py demo` uses ATT-07 (`../perspective-colour.md`). `--linear-color` turns it off.*

![In perspective](2026-12-22-demo-lit-floor.png) ![Linear](2026-12-22-demo-lit-floor-linear.png)

Left in perspective, right linear: look at the warm and the cold light on the near part of the floor.

## Choices

**The mode alone did not show.** Only the solids and the ball of glass had colours at their vertices, and their triangles are small. In eight frames on the model at most 5,300 of 76,800
pixels changed, by about one step of the display's colours. So the floor got a light at its corners, warm and cold near the eye and white far away, and the lattice is lit
by the lamp that goes round. Now 22,000 to 27,000 pixels differ, by 18 of 255 on average.

**The ball of glass stays linear.** It has no texture, so its vertices would need 1/w for this alone (VTX-11): 333 to 348 bytes a frame, for at most about 400 pixels a step apart.

## Measured on the board

300 frames each, twice, on a quiet machine:

| | 2 solids (the default) | bytes a frame | 3 solids | bytes a frame |
| --- | --- | --- | --- | --- |
| Before | 59.4 frames a second | 3,588 | 59.4 | 4,052 |
| Lit, in perspective | 59.4 | 3,626 | 58.2 to 58.4 | 4,089 |
| Lit, linear | 59.4 | 3,627 | 58.4 | 4,088 |
| Lit, the glass in perspective too | 59.4 | 3,959 | **39** | 4,425 |

The FPGA is busy 3.32 ms a frame with two solids and 3.54 ms with three, before and after: the mode's clocks do not show. What counts is the bytes. With three solids the demo was at
the edge of what gets over the line in a sixtieth of a second, and 38 bytes more make 5 or 6 frames in 300 late.

## For a write-up

- The first run gave 37 frames a second beside 57, while tests were loading the PC, and looked like a bad measurement. It was right: the glass's bytes were the cause.
- The FPGA had time for five times the work. The serial line had none for 370 bytes.
