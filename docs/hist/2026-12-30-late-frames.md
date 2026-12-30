# Why some frames of the Quake ride are late

*2026-12-30. The user watched the ride on the board and saw slight slowdowns from 60 frames a second. A finding and a proposal. It was built the same day: `2026-12-30-frames-side-by-side.md`.*

## Since when

Since the monsters came, on 2026-12-29: 59.2 to 59.5 frames a second before, 56.1 to 56.6 with them. The shared vertices of today did not make it worse: two pairs of rides, the second in the other order, gave 57.1 and 57.1 with them, 56.5 and 56.5 without. About 7% of the frames still miss a refresh.

## Where the time goes

Medians in ms, 3,927 frames of the second ride. A refresh is 16.8 ms.

| | PC: choose faces, transform, clip, pack | Send | Then until the FPGA has drawn | Together |
| --- | --- | --- | --- | --- |
| Late frames (278) | 6.1 | 8.0 | 4.8 | 19.0 |

The FPGA is busy for 10.2 ms of those 19. It is not too slow, and neither is the PC: **they take turns.** `Device.present` waits until the picture is drawn, and only then does the next frame begin. So the FPGA stands still while the PC prepares, and the PC while the FPGA finishes.
Late frames have 1,830 triangles at the median, the others 770; most are between 55 and 65 s, where the monsters stand.

## What would help

Worked out from the recorded frames, not tried: how many take longer than a refresh. (Today 24% do; the third page hides most of them, and 7% are seen late.)

| | Frames longer than a refresh |
| --- | --- |
| Today | 24.4% |
| Send and draw 9% shorter, 17% shorter (what two-stage setup, and that with a faster bridge, bring for the mean Quake frame) | 19.6%, 13.3% |
| The PC 2 ms faster | 15.1% |
| **The PC begins the next frame when it has sent this one** | **5.0%** |
| That, with send and draw 9% shorter | 3.6% |
| The PC's work on a processor core of its own, beside sending | 1.8% |

**Proposal (SPD-15):** begin the next frame as soon as this one is sent, if this one is going to be late, and wait for the FPGA only before the next is shown. It is a change of `Device.present` and of who asks for the counters, for all programs and not only this one; no new bitstream. The three pages that it needs are there.

What to watch: a frame that begins earlier shows an older position of the player. So frames that are in time have to wait as they do now, and input latency has to be measured before and after (today 37 ms at the median, 57 at 95%). The page to draw into must be off the screen, which today follows from the waiting.

Two-stage setup (SPD-14) helps as well, and more so meshes with many small triangles, but by itself it would not cure this.
