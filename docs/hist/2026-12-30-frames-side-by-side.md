# The next frame begins while this one is drawn

*2026-12-30. SPD-15, built and measured on the board. `Device.present` in `sw/host/gpu.py`, `HostLink.ask` in `hostlink.py`; no new bitstream.*

`2026-12-30-late-frames.md` found why 7% of the frames of the Quake ride were late: the PC and the FPGA took turns. Now they work side by side, where a frame would otherwise be late.

## What came of it

The same ride, 69 s, on the board. Old, new, new, old in turns; then twice more with the final numbers.

| | Frames a second | On time | Frame time, 95% | Input latency, median | 95% |
| --- | --- | --- | --- | --- | --- |
| Before | 57.1, 57.2 | 92.6%, 93.2% | 22.0 ms | 37.0 ms | 57.2, 56.9 ms |
| After | **59.1, 59.4** | **98.0%, 98.3%** | 19.7, 19.1 ms | 36.5 ms | 52.3, 50.1 ms |

The fear was that frames that begin earlier show older input. It is the other way round: a frame that misses its refresh costs more lag than one that begins 4 ms early.

What is left: in 5% of the frames the PC alone needs longer than a refresh to prepare and send. No order of the work helps there; less work on the PC, less to send, or a second processor core would.

## How it goes

- **A frame that is drawn within a refresh waits as before**: it begins with a refresh, and the next one with the next.
- **A frame that would take longer does not wait.** `present` asks for FRAMES and the counters, but does not wait for the answer, and says when the next frame should begin: so that it is drawn 4 ms before its refresh, and not before this one has been sent.
- **The answer is fetched in the next `present`.** Before that shows its picture, the one before must be on the screen for a refresh: else the new one would take its place, and the page to draw into next would still be looked at.
- **If the PC or the FPGA alone takes longer than a refresh**, neither is made to stand still, and frames come as fast as the slower of the two can.

To know when to begin, the library has to know how long a frame takes. The FPGA's own count of busy clocks, plus 0.9 ms and 0.03 ms a kilobyte, is that for 98% of 3,900 frames to within 0.6 ms.
When the refreshes are is known from one that was seen to begin; every five seconds a frame waits to see one again, because the two clocks drift.

`Presented.drawn`, `.counters` and `.refresh` are therefore not there at once for such a frame, but after the next `present` or `Device.finish()`. `walk.py` keeps its frames and asks at the end.

## Two things the board showed that the tests had not

1. **A frame of 165 ms, at the start of both rides.** The first frame after loading is slow, and the next was planned to take as long. Now the shorter of the last two counts: one slow frame says nothing about the next.
2. **4 ms to spare, not 2.** With 2 ms 3.5% of the frames were still late. One frame in ten takes 3 ms longer than the one before it, when light maps change. The recorded frames, played through the tests' link with a clock of its own, gave the number:

| To spare | 2 ms | 3 ms | 4 ms | 5 ms | 6 ms | 8 ms | not side by side |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Late | 5.5% | 3.0% | 1.7% | 1.3% | 1.2% | 1.1% | 8.5% |
| Input latency, median | 36.5 | 36.0 | 36.1 | 36.5 | 37.1 | 38.6 | 37.8 ms |
| 95% | 57.0 | 54.2 | 50.3 | 49.2 | 49.4 | 50.6 | 57.5 ms |

## How it is tested

`QueueLink` in `test_walk.py` is an FPGA that draws what it was sent while the PC goes on, with a screen whose clock drifts against the PC's. With frames of many lengths, and with random ones: no page is drawn into while it is on the screen, no picture that nobody waited for is lost, and
`Presented` says when each was drawn and seen. 18 of 20 deliberate faults are caught; the other two change nothing that can be seen.

One test failed for a reason of its own: `test_a_window_with_keys` read the gamepads that are plugged into this PC. It has the tests' own gamepad now.
