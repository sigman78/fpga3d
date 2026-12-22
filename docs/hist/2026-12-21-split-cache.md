# A texture cache that can be split in two

*2026-12-21, on `main`. Step 3 of `docs/light-maps.md`.*

## What was built

A block's place in the cache was the lowest ten bits of its number. Now the top one of the ten comes in with
the lookup. If the user gives the block's own bit, the cache is one, as before; if the user gives "which
texture is this for", it is two halves. The tag has that bit of the block's number too, so what is found is
always the right block, whichever way it was put there.

Nothing uses the second way yet: `rasteriser.sv` gives the block's own bit. So the board draws what it drew,
and the change could be placed and timed by itself.

## The bench

Each lookup of the cache's bench says now whose it is: nobody's (one cache), the first texture's or the
second's. Two tests are new. In one, two textures whose blocks have the same places take turns, and nothing is
fetched twice. In the other 3,000 lookups change between the ways with no flush, and the blocks fetched must be
those that the model's cache fetches, one for one.

Then the cache was broken on purpose in seven ways. One was not noticed: when a lookup misses, the top bit was
taken from its fourth word and not from the word that missed. All lookups in the bench had their four blocks
side by side, where that bit is the same for all. In a texture, the four texels around a point can lie in
blocks far apart, where large squares meet. The bench has such lookups now and notices.

## The smallest cache

Four blocks were the smallest cache before: a pixel's four, one place each. A half needs those four places
for itself, so now it is eight. One test then failed that has nothing wrong: it asks that more than 1,000
words were fetched, to be sure that it tests something, and with twice the cache one surface needed 832.

## Timing

The first 16 placements had a middle of 88.64 MHz, where the ones before had 90.82, and one missed the clock. In
none of them was the slowest path in the cache. That could be luck, so both versions were placed with 16
other seeds:

| 32 placements each | Meet 83.33 MHz | Middle | Mean |
| --- | --- | --- | --- |
| before | 32 | 91.27 | 91.40 |
| split | 30 | 88.64 | 89.09 |

2.3 MHz of the mean, give or take 0.8: not only luck. The cache's own paths lost about 1 MHz and have room. The slow
ones go from the bus's address through the choice of the unit into the rasteriser's registers, across the
chip and without a register on the way. They were there before and were not the slowest. Why a change in the
cache should bring them out was not found.

It was left so. 30 of 32 is enough to go on, and the next step works in those registers.

## Checks

- Lint, video simulation, proofs (none reads the cache) and tests pass. The rasteriser's benches ran in all
  four submission formats, with the smallest cache and with the board's.
- On the board (SRAM, seed 7, 92.81 MHz): `raster.py check` in four formats, seed 921, and the corridor in two
  passes with and without trilinear filtering: every pixel the model's, and the fetches as before.

## Angles for a write-up

- A policy of a cache as one input bit.
- A fault that no test notices is a hole in the tests, and a cheap one to find.
- 16 placements say that something may have changed; 32 against 32 say how much.
