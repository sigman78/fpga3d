# A texture cache: textures stay in the SDRAM, and pixels learn to wait

*2026-12-19 · Phase 6, part 6 · follows [the serial line at 3 Mbaud](2026-12-19-serial-3-mbaud.md)*

Until this step the texture in use was copied whole into block RAM on a command, and the
pipeline read it there. Now textures are only in the SDRAM. The rasteriser keeps the 64-word
blocks it has used in block RAM and fetches a block when a pixel needs one that is not there.
For the first time something in the pixel pipeline can be late.

| | texture store (before) | texture cache |
| --- | --- | --- |
| Block RAM for textures | 88 | 36, and 3 for a queue |
| Block RAM in all, of 208 | 167 | 118 |
| Textures usable without a command in between | 1 | as many as are in the SDRAM |
| Largest texture's words kept at once | all 65,536 (+ smaller copies) | 32,768 |
| Cost of going to another texture | a load: 1.1 clocks a word, under 1 ms | none |
| Cost of the first use of 64 texels | none after the load | 77 clocks, 0.9 µs |
| Pipeline stages | 33 | 37 |
| Clocks per pixel (two triangles, 2944 pixels, simulated) | 1.152 | 1.155 |
| Demo, 900 frames, two solids and floor | 59.5 frames/s, 899 on time | 59.5 frames/s, 899 on time |

## The decision

The user's, as the next step after the serial line: *"continue with real texture cache. Note
that to cope with sdram/cache latency to combat stalls we can implement ROB N-entry reorder
buffer, do write combiners, maybe pack textures in morton order etc"*. In the same message:
a simplification round later, not now (noted in `docs/plan.md`).

The plan's order (perspective, MIP levels, serial line, then the cache) had put the cache last
on purpose: it must not change one pixel, so it could be checked against a model that had
stopped moving. That held: the model lost its copy of the texture and reads the memory for each
texel, and nothing else about what is drawn changed.

What became of the three hints, which were mine to decide:

- **Morton order: yes**, and it is what makes the rest simple. See below.
- **Reorder buffer: half of one.** A reorder buffer lets pixels behind a miss go ahead and
  retires them in order at the end. Here the pixels behind a miss wait, in a queue that sits
  *before* the cache and can give the same pixels a second time. What it has of a reorder
  buffer is the retiring: a pixel leaves the queue only when the cache has answered it. What
  it leaves out is the going ahead, which would gain nothing: the stages after the cache pass
  one pixel a clock whatever was looked up early, and the pixel that missed holds up the
  retiring until its block is there. A miss costs about what the fetch takes (below), and
  only the memory can be beaten. The division, 20 clocks deep, goes on filling the queue
  during a fetch.
- **Write combining: by what was already there.** The 64-pixel FIFO at the end of the pipeline
  collects the pixels drawn before a miss; the fetch takes the memory port for its 64 reads in
  one piece; then the writes leave in one piece. The SDRAM changes row once each way per
  fetch. Nothing new was built for it.

## Morton order

A texel's place in the memory is the bits of u and v in turn: u's bit 0, v's bit 0, u's bit 1,
and so on. Texels (0,0) (1,0) (0,1) (1,1) are words 0 to 3; the next 2×2 square to the right
is words 4 to 7. Every 64 words from a multiple of 64 are an 8×8 square.

Three things follow.

1. A block of 64 consecutive words, which is one run of SDRAM reads in one row, is a square of
   texels. Row after row, 64 consecutive words would be a strip 64 wide and one high: useless
   to a triangle that crosses it at any angle but one.
2. The four texels that bilinear filtering mixes are a 2×2 square somewhere, so one has even u
   and even v, one odd u and even v, and so on. In Morton order those are the address's lowest
   two bits. The old store had four memories "by parity of u and v"; the cache has four
   memories by the address's lowest two bits, and it is the same thing. Each of the four
   lookups goes to its own memory, in the same clock.
3. The smaller copies follow the texture, largest first, each in Morton order. The sizes
   before a copy add up to 4^n + 4^(n-1) + ..., which in binary is a 1 in every other place.
   So "the address of texel (u, v) of level k" is still wiring: u and v's bits in turn below,
   the pattern 01 01 01 above. No adder until the texture's own address is added, and since
   that is a multiple of 64 the adder is 18 bits and does not touch the place within a block.

The PC does the reordering when it uploads (`texture_words` in `raster.py`, which also makes
the smaller copies). A texture's address must be a multiple of 64; the library refuses others.

The user asked, with the step nearly done, whether Morton order makes sense at all. Counted:
64-word blocks touched by a filtered patch of texture, mean of 2000 random places.

| Texture | Patch | Morton | Row after row |
| --- | --- | --- | --- |
| 64×64 | 8×8 | 4.0 | 9.0 |
| 64×64 | 16×16 | 9.0 | 17.0 |
| 64×64 | all of it | 64 | 64 |
| 256×256 | 16×16 | 9.0 | 21.4 |
| 256×256 | 64×64 | 81 | 130 |

About half the fetches for a part of a texture, none saved for a whole one, and in the demo,
where whole textures are on screen and all fetching is 0.2 ms in 15 seconds, nothing to see.
What it buys here is the three points above: hardware without special cases.

**And it has a price that I did not say until asked.** A picture that the rasteriser draws is
row after row. Before this step it could be used as a texture; now it comes out scrambled. The
test that drew a picture and then drew *with* it still does so, for the rule about saying
that texture words have changed, but what it shows is no picture.

## The cache

`rtl/rast/rast_cache.sv`. 512 blocks of 64 words, in four memories of 8192 words (32 block
RAMs). A block's place is the lowest 9 bits of its number; next to each place, in a small
memory (4 block RAMs, one copy for each of the four lookups), is the rest of the number of the
block that is there, and a bit that says there is one. A lookup reads those for its four
blocks, compares, and three clocks after the question says "here are your four words" or "not
all here".

"Direct-mapped" is the simplest cache there is and the one with the best-known weakness: two
blocks that want the same place evict each other for ever. With textures placed at multiples
of 64 words by the PC, a texture's blocks are consecutive numbers and each has its own place
as long as the texture is at most 512 blocks (32,768 words: 128×128 with its copies fits,
256×256 does not). The demo's textures, 86 blocks each, sit at places 352, 480, 96
and 224: no two share a place.

A miss fetches one block: 64 reads as fast as the memory takes them, words written into the
four memories as they arrive, then the tag. If the pixel needs a second block that is missing
too (it can need four, at the corner where four blocks meet), it misses again when it comes
back. Its own four never evict each other: neighbouring squares have block numbers that
differ in their lowest two bits, so they have different places. That is why the smallest
cache that works has four places, and the tests run on that one too.

The cache does not watch the memory. When texture words are written, by the PC or by the
rasteriser drawing into what will be a texture, someone has to say so
(`Raster.textures_changed()`, bit 1 of the control register), and the cache forgets
everything: 512 clocks. A count of blocks fetched since then can be read back.

## The queue: how pixels wait without stopping the pipeline

Until now the pipeline's rule was "the stages never stop", and it still is. What changed is
that between stage 21 (the texel is known) and the cache there is a queue
(`rtl/rast/rast_queue.sv`), with one unusual property: reading it does not take the entry out.
It has three pointers: where the next entry is written, where the next one is read, and the
oldest one not yet *done*. An entry is done when the cache has said "here" for it, a few
clocks after it was read. If the cache says "not here", the read pointer goes back to the
oldest entry not done, and the same pixels come out again once the block is there.

The stages between the queue and the cache's answer drop what they hold on a miss: a handful
of flip-flops that say "there is a pixel here" are cleared. Everything behind the queue (the walk, the
edges, the division) knows nothing about any of it.

The queue is 64 entries because the engine already never lets more than 64 pixels be between
the walk and the memory. So it can never fill, and needs no "full" signal.

## Pacing the serial line by bytes

The FPGA cannot tell the PC to wait (the USB chip's flow control line is not wired). The PC
libraries used to keep the input FIFO from overflowing by estimating how many clocks each
command would take. A triangle's time now depends on what is in the cache, which the PC does
not know. The rule that replaced the estimate was written down as "not built" in the last
entry: the FIFO cannot hold more than has been sent since the last reply, since a reply means
everything before it has been taken. So `HostLink` counts bytes sent since the last reply, and
before that would pass 4000 (of the FIFO's 4096) it reads the ID register and waits for the
answer. It lives in the link, the libraries know nothing of it, and the estimates
(`SYNC_CLOCKS`, `time_estimate`) are deleted. In 900 frames of the demo the link stopped to
ask 6 times (8 with three solids): the demo reads the frame counter every frame anyway.

## What the checks found

- **The queue's proof failed first, on a state that cannot happen.** The proof by induction
  starts from any state that satisfies the assertions, reachable or not. It found one with
  the read pointer equal to the oldest pointer but the proof's own count of "entries shown"
  at 7, in a 4-entry queue: my assertion `rd - first == shown + ...` was true of it, because
  it is arithmetic in 3 bits and 7 + 1 wraps to 0. One more line, `shown <= rd - first`, and
  the proof passes: every entry comes out in order, with its own data, however often the
  reader goes back. Bounded check and cover traces passed from the start.
- **The cache's unit test failed four of four on its first run, and it was the test.** After a
  miss my simulated user forgot one clock in its own list of lookups on the way.
- **The first run of the rasteriser against the model, with the cache in:** every test that
  compares pixels passed, at both cache sizes, including the order in which blocks are
  fetched. Five failures, all in what the converted tests assumed:
  - Reading the fetch count in the clock after the "forget" write gave the old count, 4. A
    read does not wait for a command to finish; the test now waits.
  - I had assumed a fetch costs at least its 64 reads. Measured: 102 clocks more for 2 blocks,
    51 each (98 and 49 in the end). The walk goes on during a fetch, and the clocks it loses anyway at each row's end
    are then not lost twice.
  - Three were thresholds of mine (how many different blocks a random scene touches; that 64×64
    pixels show all of a 128×128 texture, which they do not).
- **Found while converting the tests, before running them:** one of the test textures ended
  where one of the test surfaces began. With the old store that was harmless (the texture was
  a snapshot). With a cache, drawing into a texture while drawing with it gives whatever
  happened to be fetched earlier. The tests keep the two apart now, and the rule "say so after
  writing texture words" is tested on its own: draw with a texture, draw *into* it, say so,
  draw with it again.
- **A special case that was not one.** Writing the list of deliberate mistakes, I could not
  write one for the line that said "a one-texel picture needs only its one word": removing it
  changes nothing, since all four lookups then go to the same block anyway. The line is gone.
- **69 deliberate mistakes** in the queue, the cache, the engine, the registers, the model and
  the two libraries. 63 were caught, five of them only by a test running into its time limit
  (a lookup that never hits is asked again for ever; the cache's test now gives up at the
  fifth miss, and three of the five fail at once). The six that were not caught:
  - **The queue does not need to be told to hold** (two mistakes, one at each end of the
    wire). With the queue reading on during a fetch, every pixel was still right and so was
    every fetch: the pixel that missed is asked again and misses again until its block is
    there, and nothing behind it can get past. The hold only saves the asking. The bench now
    checks what the engine promises the cache, no lookup while it is busy, and both are
    caught.
  - **The cache did not drop the lookup that arrives with the miss**, and no test noticed,
    because my test's user never sent one then; the engine always may. The test's user now
    does.
  - **Three clocks of settling after a fetch, cut to one: nothing noticed.** Reasoned through,
    one is enough: the last write is in the clock after the state has moved on, and a lookup
    in that clock would read the old value. The counter is gone, a fetch is two clocks
    shorter, and removing the one clock that is left is caught (after a fetch at once; after
    forgetting only when I added a lookup, in the first clock that the cache is free, of the
    place that is emptied last).
  - **The texel's address ignored whether the texture has smaller copies: nothing noticed**,
    rightly. Without copies the level is always 0, which has no larger picture before it. The
    input is gone.
  - **Forgetting and a miss in the same clock**: cannot happen. Left.
- **`make check`**: lint, 68 tests (63 before: the cache alone, three for the link's pacing
  with a stand-in for the worst board there could be, one for the library's texture calls),
  42 proofs (39: the queue's three). All passing.

## Numbers

Simulated, memory answering each read after 2 to 6 clocks:

| Two triangles, 2944 pixels | clocks | |
| --- | --- | --- |
| One colour | 3399 | 1.155 a pixel |
| Textured and filtered, 4 blocks to fetch | 3399 + 296 | 74 a block |
| The same drawn twice | 2 × 3399 + 296 | the second time costs nothing |
| In perspective | 3399 + 284 | 71 a block |
| From the smaller copies, 2 blocks | 3399 + 98 | 49 a block |

(Before the settling time was cut, below: 304, 304, 292 and 102.)

With the real SDRAM controller and the SDRAM model, in the whole-system simulation: 302 clocks
of reading for 4 blocks, 75.5 each, and two more for each to finish: 77. Forgetting everything
takes 513. I could not time a fetch on the board: the serial line's
round trip is a millisecond, a fetch is under a microsecond, and the FPGA spends most of its
time waiting for bytes whatever the cache does.

On the board, after a reload that was announced (the monitor blanks):

- **Timing.** 97.5 MHz on the build's seed, and all eight seeds meet 83.33 MHz: 85.4, 95.3,
  93.8, 86.0, 97.5, 89.2, 92.0, 91.5. Before this step seven of eight did, 81.0 to 92.2. The
  first build of this step, before the follow-ups below, had 87.7 MHz on the same seed: the
  placement's luck is larger than anything the follow-ups changed.
- **Size.** 11,079 flip-flops (12,284 before), 12,452 LUTs (13,115), 118 block RAMs (167).
- **Checks.** The link test, the memory test, the 2D check, and the random triangles against
  the model: 8 rounds each of two seeds off screen, 3 rounds on screen. All pass, with
  textures now coming out of the SDRAM through the cache.
- **The demo, 900 frames.**

| | two solids and floor | three solids and floor |
| --- | --- | --- |
| Frames a second | 59.5 | 59.5 |
| Frames on time | 899 of 899 | 899 of 899 |
| Bytes a frame | 786 to 1560 | 1825 to 2857 |
| Texture blocks fetched, in all 900 frames | 244 | 318 |
| Times the link stopped to ask (pacing by bytes) | 6 | 8 |

Three textures of 86 blocks are 258 blocks: nearly every block is fetched once, in the first
frames, and then never again. All the fetching of the 15 seconds is 244 × 0.9 µs = 0.2 ms.

## What is not built

- **Two places for each block** (a 2-way cache), which would end the "two blocks evict each
  other for ever" case. Not needed while the PC places textures and they fit. It would matter
  for 256×256 textures seen large, or for many textures in one scene.
- **Fetching ahead.** The queue knows which blocks the next 60 pixels will need. A second
  fetch could start before the pixel that needs it arrives.
- **Drawing in Morton order**, so that a drawn picture can be a texture again: a mode bit that
  makes a square surface's pixel address the bits of x and y in turn. Wiring.
- **Walking triangles block by block** instead of row by row, to keep consecutive pixels'
  texels together. The user's note, made while this step was being finished; in the plan as
  something to try, with a way to measure the gain in the model first.
- **Watching writes.** The rasteriser could notice its own writes into a cached block and drop
  it. Left to the PC, which knows.
- **A proof of the cache.** The queue is proven. The cache is tested against a memory in which
  every word is different, with a cache small enough that blocks evict each other all the
  time, and by the comparison of every fetch with the model's prediction. A proof that "what a
  lookup returns is what the memory holds" needs the memory itself as a free function and an
  invariant over all four block RAM memories; I did not attempt it.
- **A command queue.** The user asked mid-step whether a queue or buffer for submitted
  commands makes sense. Not now: the 4096-byte input FIFO already holds about 31 of the
  longest triangles, and it is nearly always empty, because a triangle takes 0.43 ms to arrive
  and tens of microseconds to draw. It becomes worth having when the sender is ten times
  faster (the ESP32 question of the last entry): a second set of parameter registers, so the
  next triangle loads while this one draws, or a list of triangles in the SDRAM.

## Angles for a write-up

- "You need a reorder buffer for cache misses in a pipeline." Only if pixels overtake. A queue
  that can be read twice, placed before the lookup, keeps them in order for three pointers
  and a handful of flip-flops.
- Morton order as the one decision that made three problems the same problem: SDRAM runs are
  squares, bilinear's four texels land in four memories, MIP addresses stay wiring.
- The model that predicts fetches. Comparing pixels cannot see a cache that fetches too much;
  a 20-line subclass of the reference model that plays the cache can, and it matched the
  hardware on the first run.
- A fetch that costs less than its own length, and why.
- What the deliberate mistakes taught: two parts of the design that were not needed, one
  that was three times as long as needed, and one promise that nothing checked.
- The pacing rule that needed no knowledge of the hardware, written down as "not built" one
  step before it became necessary.
