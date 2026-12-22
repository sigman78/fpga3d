# Depth bias: the choices, before anything is built (DEP-08, DEP-12)

*2026-12-21, on `main`. A specification change only.*

## How it came about

After the blend modes the user asked "does depth offset has modes?", then what had been
implemented or planned for it. The honest answer to the second was: nothing but one line.
DEP-08 said "depth bias (polygon offset), missing" and named no terms, no unit and no
register. The user asked for the choices to be put in the specification.

## What the APIs have

No modes. Depth bias is two numbers added together: a constant (`units` in
`glPolygonOffset`, `DepthBias` in Direct3D) and a slope-scaled one (`factor`,
`SlopeScaledDepthBias`), which grows with how steeply the triangle's depth changes across
the screen. Direct3D adds a clamp on the total. OpenGL has three enables, for filled
polygons, lines and points, which is the nearest thing to a mode.

## What the specification now says

- DEP-08 is the constant term; DEP-12, new, the slope-scaled term. Both missing.
- DEP-13 (a clamp on the total, a stop at the ends of the depth range) and DEP-14 (enables
  by kind of primitive) are new and "No?": proposals to leave out, the user's to confirm.
- A table of choices under the depth table: the unit (one depth step, signed, negative
  towards the eye), the slope (the larger of the two gradients), its factor (a power of
  two: a shift, no multiplier), what is biased (compared and written depth), where (once a
  triangle, on the start value in triangle setup), and the register (a new one at +0x74
  with a capability bit; fields fixed when built).

## One correction on the way

The first answer in the conversation said the total would "saturate at 0 and 65535".
Reading the model before writing it down showed that this is not free: the depth
interpolant is 32 bits that wrap, with no room above, so a stop at the ends is a compare a
pixel on a wider interpolant. The bias as specified adds nothing per pixel, so a biased
depth that leaves the range wraps round, and the program has to leave room. That is the
second half of DEP-13.

Also checked: both gradients exist where the term would be added. `rast_attr_setup` makes
the gradient per pixel and, before it adds the long edge's step, the gradient per row. In
the two older submission formats the PC makes the gradients, so there the library adds
the bias; the parameter list the engine gets has the per-row step along the edge, not the
gradient down, so the engine cannot do the slope term for itself.

## Meanwhile

A program moves a decal's z itself; a second pass over the same triangles uses the depth
compare function "equal" (DEP-04); the demo's shadows lie 0.03 above its floor.
