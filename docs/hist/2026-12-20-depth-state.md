# Depth state: compare function, clear value, depth only

*2026-12-20 · simulation; placed and routed with 4 of 8 seeds meeting timing; not on the board · `rtl/rast/rast_engine.sv`,
`rtl/rast/rast_regs.sv`, `rtl/rast/rast_depth.sv`*

The rasteriser's depth test could be switched on and off, and so could the depth write. What a
pixel had to be to pass was fixed: nearer. Now it is a register.

## What set it off

The user: "lets close small missing gaps - z-test configuration and on/off and which ever else
sidekick pvrfpga project find missing".

Two of those were there already: `RAST_MODE` bit 0 is the depth test and bit 1 the depth write,
since the first rasteriser. The configuration was not.

The sibling project has no list of what this one lacks (its `docs/plan.md` compares the two
feature by feature and found them level), so its session was asked. Its first answer was a wide
list; its second passed on the user's narrowing: render-state switches only, which left three
things, all of them depth state.

## What was built

One register, `RAST_DEPTH` at +0x54:

| Bits | | After reset |
| --- | --- | --- |
| 15:0 | The depth clear value: what `RAST_CTRL` bit 0 writes into every word of the depth buffer | 0xFFFF, the farthest |
| 18:16 | The depth compare function | 1, less |
| 19 | Depth only: a pixel that passes writes its depth and not its colour | 0 |

**The compare function is three bits, one for each way a comparison can come out:** bit 16
passes a pixel whose depth is less than the buffer's, bit 17 one that is equal, bit 18 one that
is greater. The eight combinations are the usual eight functions, and in the usual order: 0
never, 1 less, 2 equal, 3 less or equal, 4 greater, 5 not equal, 6 greater or equal, 7 always.
(OpenGL's constants `GL_NEVER` to `GL_ALWAYS` are 0x200 plus this number, and Direct3D's
`D3DCMP_` values are this number plus one. The order is the encoding.) In the pipeline that is
a comparison for equality beside the one for less that was there, and three AND gates:

```systemverilog
wire z_less  = sz[CMP] < depth_rdata;
wire z_equal = sz[CMP] == depth_rdata;
wire z_pass  = (depth_func[0] && z_less) || (depth_func[1] && z_equal) || (depth_func[2] && !z_less && !z_equal);
wire pass    = !depth_test || (pk[CMP] && z_pass);
```

**The clear value** replaces a constant in `rast_depth.sv`. A clear still takes 1,024 clocks.
With it the depth buffer can be used the other way round: cleared to 0, compare function
greater, the farther pixel wins.

**Depth only** is a colour write mask of one bit. A pixel that passes is counted off as a
rejected one is (it never reaches the FIFO to the memory), and its depth is written as usual.
It is what a pass that lays down depths before the colours needs; the colour pass then draws
with equal, or less or equal.

In the library: `Raster.depth(test=True, write=True, func=None, only=None)` with `func` one of
`DEPTH_FUNCS` by name, `Raster.clear_depth(value=0xFFFF)`, and `has_depth_state(link)` for
whether the design on the board has the register. A new `Raster` writes the register to its
reset value, as it does the mode, so that a program before it leaves nothing behind.

## Decisions on the way (mine)

- **A register of its own, not mode bits.** The mode register has 13 bits in use and a clear
  value is 16 more. Depth test and depth write stay where they were, so nothing that was
  written against the old map changes.
- **A pixel beyond the depth buffer still fails with the test on, whatever the function**, and
  that includes "always". The depth buffer holds 320x240; a larger surface has pixels without
  a depth, and "there is nothing to compare with" was a fail before. With "always" one could
  argue either way; it stays a fail so that the function does not change which pixels have a
  depth. (With the test off they are drawn, as before.)
- **"Depth only" with the depth write off draws nothing.** It is allowed, and tested, and
  costs the pixels' clocks.
- **The names** are OpenGL's, lower case: `lequal`, `gequal`, `notequal`.

## From the sibling's list, looked at and not changed

- **Colour clamp.** Its pixel arithmetic clamps a colour channel to 0..255 before use; this one
  has no clamp. It does not need one: setup adds half a unit to an attribute of which the
  whole part is used, so the rounding of the gradients cannot take a 0 below 0 or a 255 above
  it at a pixel centre inside the triangle (`Plane.words` in `sw/host/raster.py` says why, and
  the rule of precision in `attribute-setup.md` holds the FPGA's setup to the same).
- **Fog when the depth buffer and the drawn pixel disagree** (depth write off, or "always").
  A tile-based renderer has to keep two depths for that. Here a pixel's fog goes by its own
  depth at the time it is drawn, whatever the buffer holds, so there is nothing to keep; the
  new random test draws in fog to pin that down.
- **Texture addresses lose their low six bits.** Documented at `RAST_TEX_BASE`, and the
  library refuses an address that is not a multiple of 64. The sibling withdrew it.

Out of scope by the user's narrowing, and not started: alpha blending (parked on the
`alpha-blend` branch), texture wrap modes, a scissor rectangle, culling for triangles that are
not indexed.

## Checks

- Model, `sim/cocotb/test_raster_model.py`: each function against a buffer of a known depth
  with a triangle nearer, at the same depth and farther; depth only; the buffer the other way
  round; the state staying unless given.
- Hardware against the model, `sim/cocotb/test_rasteriser.py`: the same three, with what is
  drawn said in the test and not asked of the model; and `depth_state`, 60 triangles on each of
  three surfaces with any function, test, write, depth only, clears to any value and fog, with
  and without a stalling memory. The registers test reads and writes the new one.
- Seven faults put into the RTL one at a time (less made less or equal; greater made not
  less; depth only still writing the pixel; depth only not writing the depth; the clear value
  ignored; the function's reset value; the depth-only bit lost on the way into the register):
  each fails at least one of the new tests or the registers test.
- `make check`: lint of 48 modules, 245 tests (the rest passed over as unchanged), the video
  simulation, 14 proof job files: all pass.
- Placed and routed with eight seeds: **4 of 8 meet 83.33 MHz** (80.64 to 87.54, mean 84.19),
  where the design before this change had 7 of 8 (80.56 to 92.15, mean 88.64). That is below
  the project's rule of 7 of 8. None of the paths that fail is in the new logic: four of the
  five are from the memory arbiter's tag of whose answer it is (`u_arbiter.tag_rd`, `tag_wr`)
  into the display's fetch (`u_scanout.u_line_buffer.wr_addr`, `u_fetch.frame_base`), eight
  levels of logic and three quarters routing, and one is the engine's old `c_34`. The
  default seed, 7, is among those that fail (81.67), so no bitstream was built. What this
  says is that the design has no margin left for a change anywhere to move the placement;
  the display's path is the next thing to cut.

## Not done

The board still holds the bitstream from before the terminology pass. It has no `RAST_DEPTH`:
a write to it does nothing there and it reads 0, so the library works with it and draws with
"less". Loading the new one blanks the monitor for a moment; it waits for the user's word or
for the next change that needs the board anyway.
