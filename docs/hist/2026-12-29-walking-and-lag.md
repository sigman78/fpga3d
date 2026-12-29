# Walking through the level, and how long a key takes to become light

*2026-12-29 · step 3 of the Quake 2 demo · `sw/host/player.py`, `route.py`, `walk.py`, `bsp.py`; `Device.present` in `gpu.py` · 57 frames a second along a route of 69 s; 36 ms from key to light in the middle*

## Walking

The level's file has its rock a second time, as brushes: convex bodies, each behind some planes. A player's box that moves is a point that moves against brushes made larger by the box. The game finds the brushes
through its tree; here numpy looks at the boxes of all of them, about 1,700, at once and then works out only those near the player. The player's movements for a frame, with stairs and doors, take about 0.4 ms.

The measures are the game's: a box of 32 x 32 x 56, 300 units a second, stairs up to 18, a jump of 45. Doors open when one is near, buttons when they are touched, and what must be shot breaks at a touch, as there is
nothing to shoot with. A door is the same faces drawn with another matrix. Lifts on rails stand still.

## A route that nobody had to walk

`--record` keeps what a player walks. The first route was found by a program instead: it tries a player's steps on a grid of 32 units (2,200 places can be reached), chooses a way past the monsters' and items' places, going first where one can still
come back from, and then walks it with a player's own movements: `sw/host/routes/demo1.txt`, 69 s, past 60 of 93 things. That is a test of the collisions too: none of the 2,200 places is in a wall.
The other 33 were not looked into one by one; some lie behind jumps, which this program does not try.

## Speed

| Along the route | median | 95% | 99% | most |
| --- | --- | --- | --- | --- |
| a frame, ms | 17.0 | 22.0 | 33.0 | 34.0 |
| FPGA busy, ms | 8.3 | 13.6 | 16.4 | 19.9 |
| the PC's own work, ms | 2.1 | 3.0 | 3.4 | 5.1 |
| key to light, ms | 36.0 | 56.1 | 65.7 | 83.5 |

94.9% of the pictures stood for one refresh of the screen, 5.1% for two, none for more.

**Found by walking: 31 frames a second in a place where a frame takes 16 ms.** A frame counted as quick if it took less than a refresh (16.8 ms), and then waited to be on the screen. But one that begins a millisecond after a refresh and takes 16 is too
late for the next, and waited for the one after. What counts is whether a refresh began meanwhile. 61 there now. The ride along the route hardly shows it (56.4 and 56.7 before, 56.9 after): it stays nowhere long.

## Lag

Worked out, not filmed: from the moment the program looks at the keys to the refresh with the picture, which `FRAMES` tells to a fraction of a millisecond, and 8.8 ms more to the middle of the screen. A key pressed at any time waits
for the next look, half a frame in the middle. **What is not in it: the keyboard, its way through the PC, and the monitor.** `--flash` is for those: it lights the board's LEDs when a key is seen and draws a white square; a film in slow motion shows the rest. Not done yet.

Where the 36 ms go, about: 8 until the next look, 17 until the refresh, 9 until the beam is in the middle. (Medians do not add up exactly.)

**Tried: look at the keys later.** A quick frame is ready some milliseconds before its refresh, so it could begin that much later. With the longest of the last six frames as the guess and a margin of 3 ms: 34.9 instead of 36.3 ms in the middle, the same at
95%, and 7.3% instead of 6.7% stood twice. With 1.5 ms: 35.8 ms and 13.1%. Not worth it, not kept. What would help is a frame that takes less: the link and the drawing do not overlap (CMD-07), about 3 ms.

## Checks

- `test_player.py`: random moves among random bodies, each place on the way tried; stairs, slopes, corners, water, a ladder, doors that push and wait, in levels made of boxes; somebody who runs about at random is never inside anything.
  The lag's percentiles against 200,000 keys followed one by one. `test_walk.py`: a door drawn half open is the picture of a level that has it there; the screen's refreshes with a clock of the test's own.
- On the board: a half-open door, every pixel the model's; the window with keys from a program: walking, turning, jumping, flying.
- 43 deliberate faults: 31 caught at first. One of the other 12 was a line that did nothing, which is gone; the tests catch the rest now.

## Missing

What the ride asks for and the FPGA has not: only textures with sides that are not powers of two (TEX-05), which the PC resizes. The lights that flicker, water that moves, and monsters are the program's to do, not the FPGA's.
