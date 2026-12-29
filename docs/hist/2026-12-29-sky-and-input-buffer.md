# The sky only where it shows, and an input buffer that holds a frame

*2026-12-29 · the first two items of `2026-12-29-where-the-time-goes.md` · `walk.py`, `rtl/common/fifo_deep.sv`, `rtl/host/host_ft245.sv`, `ft232h.py`*

## The sky

It was drawn over the whole picture whenever a sky face was in the potentially visible set. Now the faces that show it are clipped to the view and it is drawn in the rectangle around them, or not at all. FPGA busy: 10.6 to 8.9 ms, for 0.1 ms on the PC.

In 60 views one pixel differs: a hairline between two walls that do not quite meet, where bright sky shone through and now nothing does.

## The buffer

A command that has to wait for the rasteriser holds everything behind it, and the FIFO behind the FT232H held 2 KB. A frame is 32 KB in the mean. Now 32 KB more fit, in 16 block RAMs.

**The simple way does not work.** `ft245_sync`'s own FIFO is a parameter, but with 32 KB one placement in eight met 83.33 MHz (71 to 89): the 16 RAMs' outputs went straight to the command decoder. A register behind the RAMs made it worse, none of eight: now
the FIFO's next read address, which depends on "taken" in the same clock, and its comparison with the other clock's pointer were too slow for their wires.

So the link stays as it was, and `fifo_deep` stands behind it, made for many RAMs: the wires to them and from them have a clock each. Since a word takes three clocks on its way, it is fetched before it is asked for: up to 8 words are on their way or in a small
FIFO of LUTs, so there is always a place for them and nothing on the way has to wait. 7 of 8 placements meet the clock (83.1 to 92.4 MHz, middle 88), as many as before. The default seed is 1 now (92.37 MHz).

**4 KB instead of 16 KB at a time.** The driver gathered 16 KB before it sent anything, so the FPGA began late. With 4 KB it begins earlier: 0.8 ms.

## What it brought

60 views of the user's walk, a quiet PC, the two designs in turns. ms, in the mean:

| | PC sends | FPGA busy | Drawn after | 95% | Within one refresh |
| --- | --- | --- | --- | --- | --- |
| Before | 10.2 | 10.6 | 15.7 | 23.0 | 62% |
| Sky | 10.0 | 8.9 | 14.3 | 21.1 | 82% |
| + oblique walls | 10.8 | 9.1 | 15.2 | 23.1 | 67% |
| + buffer | 4.8 | 9.1 | 14.5 | 21.0 | 82% |
| + 4 KB at a time | 4.9 | 9.1 | 13.8 | 20.1 | 82% |

The estimate for the buffer was 2.6 ms "at best"; it is 1.5 with the smaller pieces. What it does bring is the PC's time: it is done with a frame 6 ms earlier.

## The brake that was left

Along the user's route all this changed next to nothing: 55.1 to 55.5 frames a second. Of the frames that missed their refresh, a fifth were done in about 16 ms and then waited 18 ms more.

`Device.present` lets a frame that is in time wait for its refresh, and one that is late go on at once. It told the two apart by an estimate of when the refresh began, and that is up to a millisecond late, since the FT232H holds back an answer for that long. A frame
that just missed was taken for one that just made it, and waited for the refresh after. Now the FPGA's count of refreshes decides, which was read anyway: did it change during the frame? The estimate is left for a frame that begins after a pause.

The user's route, 74 s, a quiet PC:

| | Frames a second | A frame, 95% | Key to light, middle | 95% | 99% |
| --- | --- | --- | --- | --- | --- |
| Before | 55.1 | 24 ms | 39.1 ms | 58.4 | 68.9 |
| Sky, walls, buffer, 4 KB | 55.5 | 33 | 36.3 | 57.6 | 69.5 |
| + the refresh counted | 58.4 | 20 | 34.9 | 53.6 | 58.9 |

What is left are places where a picture takes 16 to 24 ms: those need the FPGA to be faster (setup that overlaps drawing, the early depth test).

## Checks

- `fifo_deep` is proved for all time (`formal/fifo_deep.sby`): order, nothing lost or doubled, a place for each word that is fetched. In simulation at 64 and at 32,768 words.
- The bench of the whole system over both links; on the board the memory test over both, as many bytes counted as were sent, two views the same as the model's in every pixel.
- A program killed in the middle of drawing leaves up to 34 KB of commands behind. 12 of 12 times the next program opened the link and passed its test.
