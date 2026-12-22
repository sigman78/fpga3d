# The engine draws two textures

*2026-12-21, on `main`. Step 5 of `docs/two-textures.md`; TEX-02, TEX-34, TEX-35, ATT-10, VTX-07 to VTX-10.*

## What was built

A pixel can take its colour from two textures now, combined in one of four ways. There is still one texture unit. The
pixel goes through it once more: after its visit for the first texture, or its two with trilinear filtering, comes
one for the second.

Most of the work is choosing. Each visit has a bit that says which texture it is for, and everything that was
"the texture's" is now chosen by it: S and T, the size, filtering, clamping, address, format, the half of the cache.
Each choice goes into a register a clock before it is used, so that no known slow path became longer.

Behind trilinear filtering's stage there are two new ones. The first texture's visit leaves its colour and alpha in
a register and ends. The second one's is multiplied with it and added to it, and a clock later the combine
mode chooses.

`TWO_TEXTURES`, the switch of step 4, is gone. `RAST_CAPS` bit 9 is set.

## Where the design was wrong

It said that two visits can end in the same clock, and that the count of pixels on their way must then take off two.
I built that, and then broke it on purpose to see a test fail. None did. The visit right behind a first texture's
last is always the same pixel's second one, and that one does not end early. So it is one bit, with a check in
simulation in place of an adder.

## Checks

- Every write, every texture fetch and every counter against the model, in all four list formats, with the
  smallest cache (8 blocks, so 4 for each texture) and with the board's sizes. New tests: `two_textures` (anything with anything),
  `combined` (a ramp across with a ramp down, each mode, up to both stops). `any_parameters` sends any words
  to the new registers too.
- It matched at the first run. The one test that failed was wrong itself: `speed` allowed for 4 fetched blocks where
  the second texture has 16.
- 25 deliberate faults, four of them in the split colour stage: 23 caught. The two others turned out to be no faults: the double end above, and a kept
  colour that is overwritten only after its use. Both places are simpler now.

**Size,** against step 4 switched on: 901 flip-flops (192 of them the list's, 128 the interpolants'), 509 LUTs, 3
multiplier blocks (35 of 156), no block RAM.

## The clock

| 16 placements, seeds 1 to 16 | Meet 83.33 MHz | Worst | Middle | Mean |
| --- | --- | --- | --- | --- |
| Step 4, switched on | 15 | 80.46 | 92.88 | 91.78 |
| The engine, 42 stages | 14 | 82.48 | 90.72 | 89.54 |
| and the colour's product in two stages, 43 | **16** | 84.54 | 90.34 | 89.84 |

The first round had two failures, and both ended in one register: the pixel's colour times the texture's. That stage
is old. In one clock it added 1 to the colour, multiplied, and chose between lit and unlit, and with more around it the wires
to it grew. It is done as the new stage is now: the product alone, then the sum and the choice. A stage more costs a pixel
nothing. The pipeline is 43 stages, and all 16 placements meet the clock.

The mean is about 2 MHz lower than before the engine had this. That is the price, and there is not much room left.

## Next

Step 6: the board, and the corridor in one pass beside the picture in two.
