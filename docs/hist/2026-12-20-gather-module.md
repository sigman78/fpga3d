# Vertex buffer and indexed drawing, step 2: the primitive assembly module

*2026-12-20 · simulation only, not wired in · `rtl/rast/rast_prim_assembly.sv`*

The second of four steps of `docs/vertex-buffer.md`. A new module takes three indices, reads
their vertices from the vertex buffer, and writes the list that stage 3 wants: the vertices
from top to bottom, each attribute at them, and in perspective S, T and Q.

## The decision

Under the user's goal for the session (see step 1's entry), so the choices are mine:

- **One thing after another**, as in the edge setup and attribute setup modules: one memory
  read a clock, one list word a clock. A triangle's setup is 2,000 clocks anyway.
- **The scaling is a shift a clock**, at most 30. Three registers of 32 bits that move
  left together until one has bit 30 set. A shifter that does it in one clock would be
  three times 32 bits by 31 places of logic for at most 30 clocks saved.
- **The product is 32 by 32 bits in four multiplier blocks** with a register after them and
  one after their sum. The module does not borrow the attribute setup's multiplier: that one
  is 50 by 18 and inside a module that is not touched.
- **The vertex buffer's memory is outside the module**, like the list: the module has an
  address and gets a word a clock later.

## How it works

    S_KEYS      x and y of the three vertices, as they came
    S_COMPARE   each pair compared: y first, then x
    S_ORDER     who is top, middle, bottom; and whether that turned the triangle over
    S_COPY      each vertex's words to their places in the list
    in perspective:
    S_W, S_SCALE, S_Q    the three 1/w, moved left together, written as Q
    S_UV        six times: two words of u or v, times that vertex's Q, two words of S or T
    S_LEVEL     the LOD base
    S_END       `done`

Comparing signed numbers as one 32-bit number without a sign: y above x, each with its sign
bit turned over.

## Numbers (simulation; synthesis of the module alone)

- 23 clocks with depth only, 29 with colours, 42 with u and v as well. In perspective 88,
  and one more for each bit that 1/w is moved: 118 at most. The same for every triangle of a
  mode, but for that.
- 439 flip-flops, 485 LUT4, 101 carry cells, 4 multiplier blocks.

## What was checked

- **Against the model, word for word** (`sim/cocotb/test_rast_prim_assembly.py` on
  `tb_prim_assembly.sv`: the memory, the module, a list written the way the register block
  writes): 12,000 triangles in all 16 modes; vertices of any words, as a picture has them,
  at the ends of 16 and 32 bits; two and three in one row and at one position; one vertex
  twice or three times; 1/w of every size. The places written are exactly the model's, the
  other places keep what they held, and "turned over" is the model's.
- **One after the other**: a triangle started in the clock the one before is done, and one
  started in the clock after its vertex's last word was written.
- **A reset at every clock** of a triangle in perspective.
- **56 of 56 deliberate faults stopped**, each by a test and not by the build. They were
  put into a copy of the module, so the repository's file was never a faulty one.
- Lint clean.

## What went wrong

- **Only my guesses at the clocks**: "more than 120 at most" (it is 118), "more than 110
  for the reset's triangle" (103). The module gave the model's words at its first run. The
  test now has the exact count for every mode.

## What is not built

- Not wired in: no register writes a vertex yet, and nothing starts the module.
- No proof, as for the edge setup and attribute setup modules: the arithmetic is the
  model's.
- Not placed: no timing for it. The products' registers were put in for that, by guess.

## Angles for a write-up

- A float's exponent done once for three numbers.
- Sorting three things with three comparisons and two small sums.
