# Vertex alpha: where it fits, and what it is a factor of

*2026-12-22. ATT-06, BLD-09; designed with it: TEX-26, TEX-37. The design: `../vertex-alpha.md`. Model and library; no hardware changed.*

The user asked for vertex alpha and for ways to mix the vertex colour and alpha with the textures, and whether that makes sense given how
the vertex colour is used. It was used for one thing: the texture is multiplied by it. So a colour could darken a texture and nothing else.

## Decided by the user

All three parts, in the order vertex alpha, colour combine mode, two textures mixed by an alpha. Vertex alpha needs shading.
Perspective-correct colour and alpha right after. `pc_setup` goes without.

## What was found

**The place was there already.** Blue has a 16-bit word to itself, in the vertex buffer and in the list, and its upper half was "not looked at".
Alpha goes there: no word more on the link, which is what is short. The plan of the day before had counted six words more in the list; they
are only the gradients' places inside the FPGA.

**The empty half has a price: a mode bit.** The library has always sent 0 there. If shading alone turned vertex alpha on, every program
would draw with an alpha of 0. The bit is 12 of `RAST_MODE`, free since that morning.

**A factor, not a replacement.** The vertex colour replaces the constant colour, so the vertices' alpha could have replaced the constant alpha, and
saved a multiplier. It is a factor instead: a cloud with soft edges can then be faded as a whole by one register. Multipliers are not short.

**No multiplier for the mixes.** The design of two textures expected three more for a mix by an alpha. The blend unit already shows how to do
without: `base + term * weight` with the operands chosen in front. What it costs is a stage, and timing is where to look.

## Checked

- 16 new tests. The alpha is seen through the alpha test: at each pixel it must be the plane through the three alphas, worked out in exact
  fractions. One alpha at all vertices must be the same picture as a constant alpha, in random states with no, one and two textures, in each
  of the four combine modes: the fault in TEX-36, a new bit read as part of an old field, had passed tests that used one mode.
- 11 deliberate faults in copies of the model and the library, all noticed.
- The benches of the hardware use a model made without vertex alpha (`vertex_alpha=False`) until the hardware has it.

## For a write-up

- What to do with 8 bits that nobody looks at, and why they still need a switch.
- One multiplier and three operands: four blend modes, four combine modes and a cross-fade are the same sum.
