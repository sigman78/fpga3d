# The level comes alive: lights, water, monsters

*2026-12-29 · the Quake 2 demo · `sw/host/alive.py`, `actors.py`, `bsp.py`, `walk.py`; `Texture.write_texels` in `gpu.py` · no change of the FPGA*

Until now the level stood still. Now lights flicker and are switched, water moves, animated textures run, and monsters stand where they wait for the player. All of it is work of the PC, in ways the FPGA already had.
How each thing behaves follows the game's published source.

## Lights

A surface has up to four light maps, one for each **light style** that reaches it, and a style's brightness changes ten times a second. Eleven styles follow fixed patterns, a letter for each tenth of a second. The others are lamps with a
switch. In demo1 five of these are broken lamps: a timer with some chance in it sets off two relays, one 0.1 s after the other, so the lamp flashes. So the timers, relays, triggers and slow ramps are there too, as far as lights, doors and monsters need them.

The light maps are the second texture, 256x256 each, with many surfaces in one. When a style changes, the PC adds up the light maps of those surfaces that are in the visible set and whose styles changed, and sends only the blocks of 64 texels
that came out different (`Texture.write_texels`; `write` packs the whole texture anew each time, which is too slow to do ten times a second). 379 of demo1's 7,416 lit surfaces can change.

Some of the lamps look weak. That is the game's data: they add at most about 70 of 255.

## Water

The game's OpenGL renderer cuts water into pieces of 64 units and lets the texture coordinates of the corners sway: s by up to 8 texels, by the sine of t and the time, and t by that of s. The same here: 102 surfaces become 428 pieces.
They are cut along planes that all surfaces share, so neighbours are cut at the same places and stay without seams. With the eye under water, slime or lava, a colour is blended over the picture.

## Monsters and things to pick up

The models (`.md2`) are triangles with a list of poses, ten a second; what is drawn lies between two of them. A model's light is that of the light map on the floor straight below it, so a monster under a broken lamp flashes with it. What looks up and to the front gets
up to twice that.

They stand, with the movements the game gives them while they wait, and do nothing else: they do not see the player, and one can walk through them. Things to pick up lie there and turn, and stay. What the game brings only when something is triggered waits for that here too.

A model's triangles are sent with three corners each, though most corners are shared. Nobody has measured yet what sending them once would bring.

## Found on the way

- **Some walls should not have been there.** The level's file also has what is only there in deathmatch, or at another skill. Four walls in demo2 and two in demo3 were drawn, and stood in the way, that the game leaves out when one plays alone. A
  trigger of that kind would have switched demo3's lights.
- **The first timings were of the wrong link:** 17 frames a second, for the old version as well. `walk.py` takes the serial port unless told `--link ft245`. That the version before was measured in the same turn showed it at once.

## What it costs

Along the route (69 s), each version twice, in turns:

| | Before | Lights and water | And monsters |
| --- | --- | --- | --- |
| Frames a second | 59.5, 59.2 | 59.3, 58.8 | 56.1, 56.6 |
| Frames on time | 99.2, 98.6% | 98.1, 97.6% | 91.4, 92.6% |
| FPGA busy, median / 95% / most | 5.2 / 9.1 / 12.5 ms | 5.2 / 9.2 / 13.2 | 6.6 / 11.6 / 19.2 |
| CPU time, median / 95% | 2.4 / 3.6 ms | 2.9 / 5.0 | 4.1 / 7.1 |
| Input latency, median / 95% | 34 / 41 ms | 34 / 46 | 38 / 59 |

Lights and water cost next to nothing. Monsters cost about three frames a second: the slowest view has 4,800 triangles instead of 2,300 to 2,400. The scene decides, not the number of pixels, which stays nearly the same there. That is enough for now.

## Checked

Nineteen new tests with levels and models made up in the test, among them: the light maps in the memory are what they would be if the level had been read with the lights so, and only what changed is sent.
Thirty deliberate faults: seven were not caught at first, one in the lights and six in the monsters, and the tests are sharper now; all are caught. On the board, six views (under water, by a broken lamp, over water, and three with monsters in demo1 and demo3) match the reference model in every pixel.

## Not done

Monsters that walk, see and shoot; picking things up; lifts on rails; surfaces that flow (there are none in the demo's levels); the light of shots and explosions.
