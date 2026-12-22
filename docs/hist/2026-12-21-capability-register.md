# The design says what it has (CMD-05)

*2026-12-21, on `main`. Three read-only registers in the rasteriser's block: a version, a bit
for each capability, and the sizes. The library reads them in place of trying each register.
The first item taken from the specification by its reference.*

## How it came about

The library found out what a bitstream could do by trying: write a bit of a register that an
older design does not have, read it back, write the old value again. One such probe came
with every feature (`has_depth_state`, `has_blend`, `has_alpha_test`, and that day
`has_scissor` and `has_clamp`), and `format_of` tried two registers more. It worked, and it
had three faults: a probe writes to the design to ask it a question (and the one for the
vertex buffer restarts a strip that was begun); a feature with no register bit of its own
could not be asked for at all; and the sizes (largest texture, depth buffer) were numbers
in the library that nothing held against the bitstream. The specification had it as CMD-05,
"missing". The user: "lets add capability and version register".

## What was built

| Register | Bits | Is |
| --- | --- | --- |
| `RAST_CAPS` (+0x68) | 31:24 | the version of what the registers, parameter words and commands mean: 1 |
| | 23:0 | a bit for each capability that a design might not have |
| `RAST_LIMITS` (+0x6C) | 3:0, 7:4, 11:8, 15:12 | as powers of two: the largest texture's side (8), the texture cache's blocks (10), the vertex buffer's vertices (8), the multiple a texture's address is (6) |
| `RAST_DEPTH_WORDS` (+0x70) | 31:0 | the words of the depth buffer (76,800) |

The capability bits: 0 edge setup, 1 attribute setup, 2 the vertex buffer with indexed
triangles and culling, 3 `RAST_DEPTH`, 4 `RAST_BLEND`, 5 `RAST_ALPHA_TEST` and texel formats
with alpha, 6 the scissor rectangle, 7 clamped texture coordinates. They are the eight
things the library had a probe for.

The choices, none of them asked about beforehand:

- **In the rasteriser's block, not in the system's.** The sizes are the rasteriser's own
  parameters (`TEX_BITS`, `CACHE_SETS`, `DEPTH_WORDS`), so the registers are made from them
  and cannot say something the build is not: the test bench's small build (textures of 128,
  64 cache blocks, 3,000 words of depth) reads its own numbers. The system's `ID`
  (`0x56470001`) stays as it is: it answers "is this the design", and the PC's link check
  compares it.
- **The version is not a feature count.** It goes up only when something that exists
  changes its meaning, so that a program written for the version before would draw something
  else. A new capability sets a bit and leaves the version alone. So the library has one
  thing to check, "is the board's version above mine", and warns if it is.
- **Only what a design might lack has a bit.** Texture, filtering, perspective, mip levels,
  fog, dithering and drawing into a texture are in every design that has the register, and
  are not listed. A bit that cannot be 0 says nothing. The next features (BLD-10, DEP-08)
  take bits 8 and on.
- **0 means "before the register".** An unused address in the block reads 0, so an older
  bitstream answers "version 0, no capabilities", and the library then asks it the old way.
  The probes are still there for that, as private functions; nothing else calls them.
- **No build stamp.** A register with the commit the bitstream was built from was
  considered: "which commit is on the board" came up more than once this week. It would make
  the netlist differ with every commit, and with this design's spread between placements
  (80 to 96 MHz over 16 seeds) a document-only commit would then change which seeds pass.
  Left out; it could be done by patching the finished bitstream instead of the netlist.

In the hardware it is three constants in the read multiplexer of `rast_regs.sv`, which got
two parameters for it. A write to the three addresses does nothing.

The library: `capabilities(link)` gives a `Capabilities` (version, the names it has, the
sizes) from three reads and no write; `has_...(link)` and `format_of(link)` ask it;
`raster.py caps` prints it; and every `raster.py` command warns if the board's version is
above the library's.

## How it was checked

- On the model: the three values, that writes change nothing, that nothing is written when
  the library asks, and a small build's sizes. Nine stand-ins for older designs, each without
  the registers from some address on (and the oldest with a mode register that keeps no
  setup bits): the library finds the right capabilities by trying, leaves every register as
  it was, and picks the right submission format.
- On the hardware in simulation (`registers`): the constants with the bench's own sizes,
  writes of three values to each that change neither them nor twelve other registers.
- `make check`: 299 tests, lint, the video simulation, the 15 proof files.
- 16 placements: 15 meet 83.33 MHz, 80.91 to 96.00, middle 90.58 (before: 15, middle 91.50).
  Three constants do not make a path; the netlist differs and the placements with it.
- On the board (seed 7, 89.05 MHz, SRAM): `raster.py caps` prints version 1, all eight
  capabilities, 256 x 256, 1,024 blocks, 256 vertices, 76,800 words; `raster.py check`, 20
  rounds, seed 914, indexed and vertices: all ok; the demo at 59.4 frames a second.
- Not checked: the old way of asking, on a real older bitstream. It is the code that ran on
  the board until today, moved, and tested on the stand-ins only.

## Left open

- The library does not hold a render target against `RAST_DEPTH_WORDS` (DEF-09), or a
  texture against the largest size: it reads them and prints them.
- The 2D unit and the system registers have no version of their own.
