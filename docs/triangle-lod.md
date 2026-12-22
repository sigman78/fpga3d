# Mip level selection entirely in the FPGA: design

*2026-12-22. GEO-18. A design with a study of its arithmetic, agreed with the user; nothing is built. The numbers are from `sim/models/lod_study.py`; those marked "estimate" are read off the code.*

## What it is about

Which mip level a pixel is drawn from (its LOD) is the log2 of how many texels a step of one pixel crosses. Today
the PC works out one number a triangle, the **triangle LOD**, and sends it as a word. The FPGA adjusts it for each
pixel's distance. With this change triangle setup works the number out, and the PC only turns mip levels on.

What it gives:

- An index stream that is only indices (DEF-10). It no longer depends on the view, so a program can keep it.
- One word a triangle less to send, and no logarithm a triangle on the PC.
- Mip levels for the second texture become cheap: the same unit runs once more, and there is no second word to send.

## The arithmetic

In perspective the FPGA interpolates S = u * Q, T = v * Q and Q. A step in x crosses, in u,

    (S' * Q - S * Q') / Q**2        texels, with S' and Q' the gradients

The triangle LOD is counted from a fixed Q, which multiplies by Q**2 again. So Q**2 goes away:

    triangle LOD = log2 |N| + a constant        N = S' * Q - S * Q', at the triangle's middle

and with the three vertices, N needs no division either:

    3 * area * N = the sum over the three pairs of vertices (i, j) of   w_ij * (S_i * Q_j - S_j * Q_i)

`w_ij` is made of differences of the vertices' y (for a step in x) or x (for a step in y). There are four such N: u and v,
in x and in y. The larger of N_ux**2 + N_vx**2 and N_uy**2 + N_vy**2 counts, as today. Its log2 is the place of its first 1 with
the bits below it as the fraction, which is what the engine does for each pixel's Q. The area's log2 is
taken off.

## How many bits

S_i * Q_j and S_j * Q_i can be nearly the same, and little is left of them when one is taken from the other. So the two products are
made **in full**, 32 by 32 bits, each from four small multiplications. Only what is left is cut, to 17 bits below its first 1, which is
what one multiplier block of the ECP5 takes. Everything after that is done with 17 bits.

The difference from the PC's word, in sixteenths of a level (3,000 random triangles of each kind, 6,000 magnified ones, less those that
are below level 0 by both words; the mean, what 99 % are within, the worst):

| Way | No perspective | Perspective | Texture coordinates far from 0 | Thin triangles | Magnified | The corridor |
| --- | --- | --- | --- | --- | --- | --- |
| all cut to 12 bits | 0.44, 1, 49 | 0.43, 1, 8 | 0.89, 10, 39 | 0.49, 2, 27 | 30.24, 131, 184 | 0.36, 1, 1 |
| all cut to 17 bits | 0.40, 1, 8 | 0.41, 1, 1 | 0.42, 1, 4 | 0.41, 1, 2 | **2.12, 33, 95** | 0.36, 1, 1 |
| **products in full, then 17 bits** | 0.40, 1, 2 | 0.41, 1, 1 | 0.41, 1, 1 | 0.41, 1, 1 | 0.41, 1, 1 | 0.36, 1, 1 |

"Magnified" is the hard case: large texels, texture coordinates up to 2,000 texels from 0, and a distance that is up to 64 times
larger at one vertex than at another. With 17 bits all through, a triangle there can be six levels off. The first version
of the study did not show this: it left out every triangle that the PC's word puts below level 0, and so those that the
FPGA's word would have lifted above it.

The 0.4 that is left is from the simple log2 and from rounding to a whole word. Two sixteenths is the worst of all of them.

**The same texture coordinates at all three vertices.** N is 0 then, and the PC sends the lowest word there is: level 0. S and T are rounded,
though, so the difference is not quite 0. With 17 bits all through, 188 of 5,999 such triangles get a pixel from level 1 or a
smaller one. With the products in full, none. A difference of (Q_i + Q_j) / 2 or less can be all from that rounding, and is
taken for 0 in perspective; the word is then the lowest, as the PC's.

**In pictures** (corridor and demo) 0.6 to 2.4 % of the pixels change with the nearest mip level: the line where one level gives way to
the next moves a little. With trilinear filtering 3.6 to 7 % change, by one or two steps of a colour.

With u, v and Q in place of S, T and Q nothing is lost either, and there are fewer multiplications. But only an indexed triangle has u
and v; S, T and Q are in the parameter list for both formats. One way for both.

## In the hardware

None of this is built, and the clocks and the size are estimates.

- **A unit of its own,** beside edge setup: about 64 multiplications, one after another through one multiplier block (48 for the
  twelve products in full, 12 by the differences of x and y, 4 squares), adders of 64 bits, and a shifter that finds the first 1.
- **When:** S, T and Q are in the list before edge setup starts, and edge setup takes about 150 clocks. The unit needs about
  100 (estimate: the multiplications, reading the words, about twenty shifts), so a triangle should take no clock longer. The area comes
  after ten clocks and is needed last.
- **The risk is the size and the speed of the shifter and the wide adders,** not the multiplier. The placements will say.
- **Where it reads:** the copy of the list in LUT RAM that attribute setup reads. Attribute setup does not read it at that time.
- **The word** goes to place 61 of the list, where the PC's goes today. The engine does not change, but for the fixed level below.
- **Primitive assembly** no longer waits for a word after an index.

## Decided

1. **LOD bias and a fixed level** get a register, `RAST_TEX_LOD` (+0x80): a signed bias in sixteenths of a level, and a bit that
   says the number is the level itself. As OpenGL's and Direct3D's LOD bias. The half level that rounds to the nearest mip
   level, which the library adds today unless filtering is trilinear, is added in the FPGA.
2. **`indexed` and `unindexed` triangles** no longer have the word. `pc_setup`, which is obsolete, keeps it. The version of
   the registers is 2, as for the change of the triangle formats: no bitstream is made between the two.
3. **Mip levels for the second texture** are a step of their own, after this one.

## The order of the work

1. This study. Done.
2. The reference model and the library: the arithmetic above word for word, the register, the streams without the word. The code
   takes the name "triangle LOD".
3. The unit, against the model on random and extreme triangles; then primitive assembly, the register block, all of it together.
4. 16 placements, the board, and the demo and the grid benchmark before and after.
