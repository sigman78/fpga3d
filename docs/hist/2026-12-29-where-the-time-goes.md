# Where a frame's time goes

*2026-12-29 · an analysis; items 1 and 2 were done the same day (`2026-12-29-sky-and-input-buffer.md`) · 60 views from a walk of 74 s by the user through the Quake 2 level, on the board; one thing switched off at a time*

## A frame, in the mean

| Part | ms | |
| --- | --- | --- |
| PC, before anything is sent | 2.3 | choosing faces 0.8, transform and clipping 1.4 |
| FPGA busy | 10.4 | see below |
| FPGA idle, waiting for the link | 2.9 | the bytes alone take 2.2 at the wire's speed |
| **until it is drawn** | **15.6** | 95%: 22; a refresh is 16.8 |

The FPGA's 10.4 ms: a model of three numbers fits the board within 0.8%: 321 clocks a triangle, 3.7 a row, 0.99 a texture visit.

| Part of it | ms | |
| --- | --- | --- |
| Texture visits | 5.2 | 2.1 a pixel; 2.8 without the sky: the texture, its next mip level, the light map |
| Triangle setup | 2.5 | 608 triangles; half are smaller than 32 pixels. Nothing is drawn meanwhile |
| Texture cache misses | 2.1 | 1,881 blocks at 92 clocks, 64 of them the words themselves |
| Rows | 0.7 | |

## What was found

1. **The sky is drawn over the whole screen in all 60 views**: 39% of all pixels, and 3% of its pixels are seen. It is drawn if a sky face is in the potentially visible set, not in view. Inside the rectangle around the
   sky faces in view: 10.5 to 8.8 ms, in 12 views compared the same picture in every pixel. (Finding the rectangle in plain Python took 1.2 ms; it has to be done in numpy.)
2. **The link and the drawing do not overlap.** All bytes of a frame sent in one piece, without Python between them: 12.9 instead of 13.4 ms, the FPGA idle for 2.5. So it is not the driver. The input FIFO holds 2 KB, a frame has 32 KB in the mean (95%: 69).
   `FIFO_DEPTH` in `host_ft245.sv` is a parameter, and 49 block RAMs are free: 32 KB takes 16 of them.
3. **The depth test is the last stage.** A hidden pixel pays for all its texture visits first: 51% of the pixels, 26% once the sky is right. A test before the texture is possible as the engine is: two pixels of one place are never in it together.
4. **Setup does not overlap drawing** (SPD-09).
5. **Not limits:** writing colours to the memory (switched off: 0.1 ms less), registers and state (2% of the bytes), the number of draw calls, the chip's size (35% of the logic, 76% of the block RAM, 27% of the multipliers).

## What each would bring (estimates, from the model and these views)

| Change | FPGA busy | Drawn after | 95% |
| --- | --- | --- | --- |
| Now | 10.4 | 15.6 | 22.1 |
| Sky only where it shows (measured, but for its cost on the PC) | 8.8 | 14.0 | 20.2 |
| + a FIFO that holds enough (at best) | 8.8 | 11.4 | 16.4 |
| + setup that overlaps drawing | 7.5 | 10.1 | 14.4 |
| + early depth test | 6.4 | 9.0 | 12.0 |

Each alone, on top of the sky: setup 1.3 ms, early depth test 1.1 (1.4 with walls sorted from near to far), both textures in one visit 1.5, a cache miss without its 28 clocks of waiting 0.4. The savings of setup and of the depth test overlap a little; the last row does not count that.

## Lag

39 ms from key to light in this walk. A shorter frame alone does not shorten it, as pictures change only with the refresh; but one that takes 9 ms can look at the keys 5 or more later. That was tried at today's speed and brought nothing (`2026-12-29-walking-and-lag.md`).
