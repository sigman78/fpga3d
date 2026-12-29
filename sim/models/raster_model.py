"""Reference model of the rasteriser, rtl/rast/rasteriser.sv.

It has the hardware's registers and does to a memory and to a depth buffer
exactly what the hardware does, pixel for pixel and in the same order. The
register table is at the top of rtl/rast/rast_regs.sv.

What the hardware draws
-----------------------
One thing: a triangle, described by a list of 16-bit parameter words written
one after the other to the PARAM register; the last one starts the drawing.
Which words there are depends on the mode: see "The parameter list" below.
(The PC works the numbers out: sw/host/raster.py.)

A triangle has one long edge, from its top vertex to its bottom vertex (the
"major" edge), and two short ones on the other side, one after the other
(the "minor" edges). It is drawn row by row from the top:

    for each row:
        the pixels between the major edge's x and the minor edge's x are
        drawn, starting at the major edge and walking away from it: to the
        right if the major edge is the left one (`dir` 0), to the left if it
        is the right one (`dir` 1);
        then both edges step to the next row.

The first `rows1` rows use the first minor edge, the next `rows2` rows the
second.

An edge is a whole-number x and a remainder. Stepping a row adds `step` to x
and `n` to the remainder `e`; when the remainder reaches `d` it gives one more
pixel to x and loses `d`. With n/d the fractional part of the edge's slope
this follows the true edge exactly, with no rounding that could add up.
An edge's x is the first pixel whose centre is at or to the right of it. So
with the major edge on the left the pixels are x_major .. x_minor - 1, and
with the major edge on the right they are x_major - 1 down to x_minor.

Besides its place, a pixel has attributes that are interpolated linearly
across the triangle: its depth; with shading on, red, green and blue; with
texture on, the texture coordinates u and v. Each such attribute has three
parameters, all 16.16 fixed point:

    start   the value at the first row's first pixel
    row     the gradient per row: what is added from a row's first pixel to
            the next row's, when the major edge moves by its whole `step`
            only
    px      the gradient per pixel: what is added per pixel to the right.
            Walking to the left it is subtracted; and when the major edge
            takes its extra pixel, the next row's first pixel is one further
            right, and gets it added.

What happens to a pixel
-----------------------
It is drawn only inside the destination surface, and there only inside the
scissor rectangle: SCISSOR_MIN has its left column in bits 10..0 and its top
row in bits 26..16, SCISSOR_MAX the first column right of it and the first
row below it, in the same bits. After reset they are 0, 0 and 1024, 1024:
the whole surface. A pixel outside the rectangle is as one outside the
surface: not drawn, not counted, it only moves the interpolants along. (The
depth buffer's clear is not held to the rectangle.)

What the design has
-------------------
Three registers say what the design is, so that a program need not try.
They are read only, and a write to one does nothing.

    CAPS         [31:24] the version: 2. It goes up when a register, a
                 parameter word or a command changes its meaning, so that
                 a program written for the version before would draw
                 something else; a new capability alone does not change it.
                 (2 since mode bit 11 alone turns triangle setup on, and
                 triangle setup makes the triangle LOD, which was a word
                 sent with each triangle before.)
                 [23:0] a bit for each capability that a design might not
                 have (CAP_...): this model has all of them, unless it is
                 made without the second texture (`two_textures`) or
                 without vertex alpha (`vertex_alpha`) or without the colour
                 combine mode (`color_combine`) or without the mix of two
                 textures (`texture_mix`) or without colour in perspective
                 (`perspective_color`), as the hardware once was. What
                 every design with this register has is not listed.
    LIMITS       sizes, each the power of two it is: [3:0] the largest
                 texture's side (8: 256 texels), [7:4] the blocks that the
                 texture cache keeps (10: 1024), [11:8] the vertices of the
                 vertex buffer (8: 256), [15:12] the words that a texture's
                 address is a multiple of (6: 64).
    DEPTH_WORDS  the words of the depth buffer (76,800).

With the depth test on, it
is drawn only if its depth passes the depth compare function against the
depth buffer's value there: after reset, if it is less; the DEPTH register
has a bit each for less, equal and greater, which makes the usual eight
functions from never to always. With depth writing on, a drawn pixel's depth
replaces that value. With the DEPTH register's "depth only" bit that is all
a drawn pixel does: its colour is not written. The depth buffer
has DEPTH_WORDS entries, addressed by y * width + x: pixels past its end fail
the depth test, whatever the function, and are never written to it. A clear
sets every entry to the DEPTH register's clear value, after reset the
farthest. The upper half of the 16.16 depth
is what is compared and stored.

A pixel has an alpha, 0 to 255: the BLEND register's constant alpha (bits
7..0; 255 after reset), and with texture on that times the texture's alpha
there (see "The texture"), where the texture's 255 stands for 1:
(constant * (texture's + 1)) >> 8. So it is the constant alpha where the
texture is opaque or has no alpha, and the texture's alpha when the constant
is 255. Two things look at it: the alpha test, and blending.

With vertex alpha on (mode bit 12, with shading) the constant alpha is first
multiplied by the alpha interpolated for the pixel from the three vertices,
in the same way, 255 again standing for 1:

    own   = (constant * (vertices' + 1)) >> 8
    alpha = (own * (texture's + 1)) >> 8           without texture: own

It needs triangle setup: a list of edge parameters and gradients (mode bit 11
off) has no words for it, and its pixels have 255 there. Without shading the
mode bit does nothing. (docs/vertex-alpha.md)

The alpha test comes with the depth test, before anything is written. The
pixel's alpha is compared with the ALPHA_TEST register's reference value
(bits 7..0) by that register's alpha compare function (bits 10..8: a bit
each for less, equal and greater, as for the depth; after reset all three,
"always"). A pixel that does not pass is not drawn: no colour, no depth, and
nothing is read for blending. It still counts as a pixel.

Its colour is the COLOR register's, or with shading on the red, green and
blue interpolated for it (8 bits each: bits 23..16 of the 16.16 values). With
texture on, each part is then multiplied by the texture's there (see below),
where a colour's 255 stands for 1: white leaves the texture as it is.

That is the colour combine mode "modulate". The register COMBINE has others
(docs/vertex-alpha.md): t is the texture's part, or the two textures' once
they are combined; c the pixel's own; a the first texture's alpha.

    COMBINE [2:0]  0  modulate      (t * (c + 1)) >> 8
                   1  modulate 2x   min(255, (t * (c + 1)) >> 7)
                   2  add           min(255, t + c)
                   3  add signed    t + c - 128, but not below 0 or above 255
                   4  decal         c + (((t - c) * (a + (a >> 7))) >> 8): the
                                    texture where it is opaque, the pixel's own
                                    colour where it is transparent, exactly
                   5 to 7           the same as 4
            [4]    the texture's alpha is not a factor of the pixel's alpha
            [5]    nor is the vertices'

0 to 3 are the combine modes of two textures, with the same numbers. Without
texture there is nothing to combine: the pixel's colour is its own in every
mode. Bits 4 and 5 are about the pixel's alpha alone; decal has its a all the
same.

With fog on (mode bit 9), the colour is then moved towards the FOG_COLOR
register's, the further the deeper the pixel is: see "Fog" below.

With blending on (the BLEND register's bit 8), the pixel does not replace
what is in the memory at its place but is mixed with it: see "Blending"
below.

That has 8 bits per part where the memory has 5, 6 and 5. Without dithering
the lowest bits are cut off. With dithering an area of a colour between two
of the memory's colours comes out as a mix of both. For that the part is
first put on the memory's scale, where its 31 colours are 8 apart: 1/32 of
it is taken off (for green, with 63 colours 4 apart, 1/64), so that 255
becomes 248 and each of the memory's own colours, which is 8 times its
number plus its upper bits again, becomes 8 times its number exactly. Then
a number that depends on where the pixel is (0 to 7, from a 4x4 pattern) is
added and the lowest bits are cut off. One of the memory's colours stays as
it is in every pixel, and nothing can go past the largest.

The texture
-----------
A picture of 1, 2, 4, ... up to 256 pixels ("texels") wide, and as many or
any other of those high, in the memory at address TEX_BASE, which is a
multiple of 64 (the lowest six bits written are not kept). TEX_SIZE says how
large: bits 3..0 the width's logarithm, 0 to 8, and bits 7..4 the height's.
A texel is a word like a pixel of the framebuffer: RGB565. Bits 10..9 of
TEX_SIZE say if the texture has another format, one with alpha:

  0  RGB565    no alpha: it counts as 255 everywhere
  1  ARGB1555  bit 15 alpha (1 opaque, which counts as 255, and 0 as 0),
               bits 14..10 red, 9..5 green, 4..0 blue
  2  ARGB4444  bits 15..12 alpha, 11..8 red, 7..4 green, 3..0 blue
  3            (taken for 2)

Each part is widened to 8 bits by repeating its upper bits below. With
bilinear filtering (and with trilinear, between two levels) the alpha is
mixed as the colour's parts are: between an opaque texel and a transparent
one it goes from 255 to 0 by sixteenths, also in ARGB1555.

The texels are not stored row after row but in "Morton order": the bits of a
texel's place are those of u and v in turn, u's lowest bit lowest. So texels
(0,0) (1,0) (0,1) (1,1) come first, then the same square to the right of
it, then the two squares below: every run of 4, 16, 64 ... words from a
multiple of its length is a square of the picture. (The hardware fetches 64
words at a time and keeps them: an 8 x 8 square, which the pixels around
will want too.)

That is for a square picture. In one that is wider than high, or higher
than wide, u and v take turns only for as many bits as the shorter side
has, and the bits that the longer side has left follow above those
(`place_in`): the picture is a row (or a column) of squares, one after the
other, each in Morton order. No word is left out for that: a texture of w
by h texels is w * h words, whatever its shape. And a run of 64 words is a
piece 8 x 8 where the picture is 8 or more high, 16 x 4 where it is 4
high, 32 x 2, and 64 x 1 for a single row of texels.

With bit 8 of TEX_SIZE set, the texture has a mip chain. Its smaller mip
levels follow it in the memory, each half as wide and half as high as the
one before, but never less than 1 (64 x 16 is followed by 32 x 8, 16 x 4,
8 x 2, 4 x 1, 2 x 1 and 1 x 1), and each in the same order, down to a single
texel: level 0 is the texture itself, and the last level is the longer
side's logarithm. What is in them is the PC's business (normally each texel
is the mean of those that it covers in the level before).

A texture can be drawn, too: with mode bit 8 the surface is in Morton
order as well, pixel (x, y) at DST_BASE + `place_in` of x and y and not at
DST_BASE + y * width + x. (The place in the depth buffer is then that number
as well.) How many bits x and y take turns for is the logarithm of the
surface's shorter side, rounded up (`surface_turns`). That is meant for a
surface whose sides are powers of two. Any other has its pixels at addresses
of their own all the same (the shorter side's coordinate always fits the
bits that take turns), with holes between them: it takes more room than it
has pixels.

The model reads the memory for every pixel. The hardware keeps what it has
read in its texture cache (rtl/rast/rast_cache.sv) and does not notice when
the memory changes: whoever writes texture words must then write CTRL with
bit 1 set, which flushes the texture cache. Without that, what is drawn is
the old or the new, and the model does not say which.

u and v are counted in texels, u to the right and v down, with texel (0, 0)
covering 0..1 in both. They wrap around at the texture's size, so that the
texture repeats in all directions.

Or they are clamped: with bit 11 of TEX_SIZE u is, with bit 12 v. A pixel
beyond the texture's edge that way then gets the texel at that edge, and
with bilinear filtering a pixel within half a texel of the edge gets the
edge's texel alone, not a mix with the one at the opposite edge. In
numbers, for the level a pixel is drawn from, which is `size` texels that
way: the texel's whole number (after the half texel that filtering takes
off) below 0 becomes 0, and size - 1 or more becomes size - 1; in both
cases the fraction becomes 0. (So the neighbour that filtering reads is
still the next texel, wrapped: it is read and weighs nothing.) For this
the division's result is taken with 20 bits, signed, in place of the
lowest 12: it is right for u and v below 4,096 texels either way.

A second texture
----------------
(docs/two-textures.md. A model made with `two_textures` off is a design
without all of it, as there have been.)

With mode bit 13, and texture on, a pixel has a second texture: a light map,
a detail texture, a glow. It has registers and texture coordinates of its
own, u2 and v2, which are interpolated and divided as u and v are, by the
same Q (S2 and T2).

    TEX2_BASE   its address, a multiple of 64
    TEX2_SIZE   [3:0], [7:4] its width's and height's logarithms, [10:9] its
                texel format, [11] and [12] clamp u2 and v2: all as in
                TEX_SIZE. [8] its mip levels follow it: with mip levels on
                (mode bit 7) it is drawn with them, see below
                [13] it has bilinear filtering (mode bit 5 is the first
                texture's alone)
                [16:14] the combine mode, below
                [17] trilinear filtering of this one (mode bit 10 is the first
                texture's alone)

Each of red, green and blue of the first texture there, after filtering of
either kind, is combined with the second one's:

    0  modulate      (first * (second + 1)) >> 8             255 leaves the first as it is
    1  modulate 2x   min(255, (first * (second + 1)) >> 7)
    2  add           min(255, first + second)                0 leaves the first as it is
    3  add signed    first + second - 128, but not below 0 or above 255: 128 leaves
                     the first as it is, less is darker and more is brighter
    4  mix by the vertices' alpha          first + (((second - first) * (v + (v >> 7))) >> 8)
    5  mix by the second texture's alpha   the same, with that alpha as v
    6, 7                                   the same as 4 and 5: bit 16 says "mix", bit 14 by which alpha

(4 and 5: docs/vertex-alpha.md. An alpha of 0 is the first texture and 255 the
second, exactly. The vertices' alpha is the one interpolated for the pixel,
by itself: without the constant alpha, and whatever COMBINE bit 5 says of
the pixel's alpha. A pixel without vertex alpha has 255 there, and so has a
second texture whose format has no alpha: the second texture is what shows.)

And what comes out takes the place of the texture's colour in all that
follows. The texture's alpha is the first one's; the second's is used by mode 5 alone.
The second texture's texels are asked for after the first one's (each of the
two: its own level's and then, with trilinear filtering, the next one's).

The second texture's mip levels (docs/second-texture-mip-levels.md) are
chosen as the first one's are ("Mip levels" below), by a triangle LOD of its
own, which triangle setup makes of S2, T2 and Q; TEX_LOD has a LOD bias or a
fixed level for it. A list of edge parameters and gradients (mode bit 11 off)
has no word for it: the triangle LOD is then the lowest there is, and the
level 0, or the fixed one.

Fog
---
How much fog there is at a depth is the PC's to say, as a table of 64
amounts, 0 (none) to 255 (nothing but fog): entry i is the amount at depth
i * 1024. A write to FOG_TABLE sets one entry: bits 13..8 which, bits 7..0
the amount. Between two entries the amount goes evenly from one to the
next, by the depth's bits 9..2; after the last entry it stays that entry's.

    i      = depth >> 10
    amount = table[i] + (((table[i + 1] - table[i]) * ((depth >> 2) & 255)) >> 8)
    weight = amount + (amount >> 7)                     0 .. 256
    part   = part + (((fog's part - part) * weight) >> 8)       for red, green and blue

(>> rounds down, also for negative numbers.) An amount of 0 leaves the
colour as it is and 255 makes it the fog's exactly. The fog's colour is a
16-bit colour, widened to 8 bits a part like COLOR. The table is in a memory
of the hardware that a reset does not clear.

Blending
--------
A blended pixel reads the memory word at its place first (if it passes the
depth test, and is not drawn "depth only": otherwise nothing is read),
widens it to 8 bits a part like any 16-bit colour, and mixes. How much of
the pixel's own colour goes in is the pixel's alpha, 0 to 255 (see "What
happens to a pixel": the BLEND register's constant alpha in bits 7..0, times
the texture's alpha); bit 8 of the register turns blending on, and bits
10..9 are the blend mode:

    weight = alpha + (alpha >> 7)                          0 .. 256
    0  alpha blending, the pixel over what is there:
       part = there + (((part - there) * weight) >> 8)
    1  additive, the pixel added to what is there:
       part = min(255, there + ((part * weight) >> 8))
    2  multiplying, what is there times the pixel:
       part = (there * (part + (part >> 7))) >> 8
    3  premultiplied alpha, the pixel over what is there, its colour taken
       as already multiplied by its alpha:
       part = min(255, part + there + ((-there * weight) >> 8))

With alpha 255 mode 0 is the pixel's colour exactly and with 0 what was
there exactly. Mode 2 takes no notice of the alpha (the alpha test does, as
ever): a white pixel leaves what is there, a black one makes it black; it
is for light maps and shadows. Mode 3 is mode 0 for a colour that has been
multiplied by its alpha beforehand, in the texture: what is there times
the rest of the alpha, plus the pixel as it is; a texel of alpha 0 then
adds its colour, and one of alpha 255 covers. A pixel drawn in mode 3 is
not put in fog, whatever mode bit 9 says: fog would give the fog's colour
to pixels that are transparent, and that would be added.

The dithering comes after the mixing. The mode bits without bit 8 do
nothing. The reads are part of what the model defines: one for each
blended pixel that is drawn, in the pixels' order (`dst_reads`). After
reset the register is 0xFF: blending off, alpha 255.

A pixel's texture coordinates
-----------------------------
On a surface seen at an angle u and v do not change evenly from pixel to
pixel: the far part of the surface takes fewer pixels than the near part.
What does change evenly on the screen is u/w, v/w and 1/w, with w the
distance from the eye. So three attributes are interpolated across the
triangle, S, T and Q, and every pixel divides:

    u = 4096 * S / Q,  v = 4096 * T / Q   texels

S and T are signed 32-bit numbers and Q an unsigned one. Only the ratios
count, so the PC is free to scale all three by any one factor per triangle,
and uses that to make Q large (about 2**31 at the vertex nearest the eye),
which keeps the division precise. With perspective off (mode bit 6) Q is
not in the list and is taken as 2**28 everywhere: then u = S / 65536, S is
plain u in 16.16 fixed point, and the division changes nothing.

The division is done the way the hardware can do it for a pixel every clock
(`perspective` below):

    n = the number of leading zero bits of Q (31 for a Q of 0 or 1)
    m = Q << n: its upper 16 bits are 1 and fifteen more, the "mantissa"
    r = 2**31 // (those upper 16 bits): the reciprocal, 32768 .. 65536,
        exact but for its own rounding down
    s = bits 32..15 of S << n, a signed 18-bit number
    u = (s * r) >> 16, of which the lowest 12 bits are used: 8 for the
        texel (the texture is at most 256 a side and repeats) and 4 for the
        fraction

For a Q that is a power of two (so always with perspective off) this is
the exact quotient rounded down to a sixteenth of a texel: r is 65536 and
the rest is shifts. Otherwise it can be up to one more sixteenth too small
(S is cut to 18 bits), and off by one part in 32768 of itself either way (Q
is cut to 16 bits and r is rounded down, which pull opposite ways). The
whole part of u must fit 12 bits (4096 texels either way); what does not fit
wraps around.

Without filtering a pixel gets the texel that its u, v lie in. With
bilinear filtering it gets the weighted mean of the four texels whose
centres are around it, by how near it is to each: u and v less a half are
split into a whole part (the upper left one of the four) and a fraction, the
4 bits there are. The mean is exact for those 4 bits, rounded once at the
end.

Which mip level
---------------
A texture drawn small shows only some of its texels, and other ones in the
next frame: it flickers. With mip levels on (mode bit 7) each pixel takes
its texels from the mip level whose texels are about as large as a pixel
there.

How many texels of level 0 a step of one pixel covers is, on a flat surface
and in the direction in which the texture is squeezed most, very nearly

    (a number that is the same all over the surface) / Q**2

(w times as far away, a surface is w times smaller, and it is also seen at
a flatter angle, which squeezes it by w once more.) The LOD (level of
detail: which mip level) is the log2 of that. So there is one word for the
triangle, the triangle LOD `base`, and each pixel adds minus twice the log2
of its Q, in sixteenths of a level (`mip_level` below):

    lod   = base + 32 * n - f
    level = lod // 16, but at least 0 and at most the texture's last level

n is the number of Q's leading zeros, which the division has counted
already, and f the 5 bits below the first 1 of Q: Q is m * 2**(31 - n)
with m from 1 to 2, so minus twice its log2 is 2 * n - 2 * log2(m) - 62,
log2(m) is taken as m - 1, and the 62 is in `base` already. That
m - 1 is right at both ends and 0.086 too small in between, so a level can
begin up to a sixth of a level early. `base` is a signed 16-bit word.
Without perspective Q is 2**28 for every pixel and the level is the same
for the whole triangle: (base + 96) // 16. If the texture is there
without its mip levels, the level is 0 whatever the mode.

Triangle setup makes the triangle LOD (`triangle_lod_word` below;
docs/triangle-lod.md; in the hardware it is rtl/rast/rast_triangle_lod.sv).
In a list of edge parameters and gradients (mode bit 11 off) it is a word of
the list. The register TEX_LOD changes the choice:

    TEX_LOD    [11:0] signed, in sixteenths of a level: the LOD bias, which
               triangle setup adds to the triangle LOD; or, with
               [12] a fixed level: this is the LOD of every pixel, whatever
               its Q and the triangle LOD, in every kind of list
               [27:16], [28] the same two for the second texture

u and v then count in texels of that level: both are shifted right by the
level before anything else is done with them.

Between two mip levels (trilinear filtering)
--------------------------------------------
Where the LOD goes from one mip level to the next, the picture gets blurrier
at a line. With mode bit 10 (and mip levels on, and a texture that has
them) a pixel takes its texture colour from two mip levels, its own and the
next smaller one, each as described above (filtered or not), and takes
their weighted mean by how far it is from the one to the other: lod's
lowest 4 bits.

    frac = lod % 16                                    0 if lod < 0, or at the last level
    part = own + (((next - own) * frac) >> 4)          red, green, blue

At the last level, and below level 0, both are the same level and the mean
is that level's colour. The texels of the own level are asked for first,
then those of the next (`mip_levels` below).

The parameter list
------------------
    0        [0] direction
    1        first row
    2, 3     rows along the first short edge; rows along the second
    4..8     the long edge: x in the first row, step, remainder e, n, d
    9..13    the first short edge, the same
    14..18   the second short edge, the same, in its own first row
    19..24   depth: start, gradient per row, gradient per pixel (two words
             each, low half first)
    25..42   red, green, blue, six words each: only with shading on
    43..54   S, T, six words each: only with texture on. Without
             perspective they are u and v in 16.16 fixed point
    55..60   Q, six words: only with texture and perspective on
    61       the triangle LOD, signed, in sixteenths of a level: only with
             texture and mip levels on
    62..73   S2, T2, six words each, as S and T: only with a second texture
The words that the mode leaves out are not sent: after word 24 comes word 43
if shading is off and texture on, and after word 54 comes word 61 if
perspective is off and mip levels on; with a second texture word 62 comes
after the last of those up to 61 that the mode has. The list ends with the
last word that the mode has (24, 42, 54, 60, 61 or 73), or any word after
that one. The PARAM
register reads as the number of the word that comes next.

The list of three vertices
--------------------------
(docs/edge-setup.md, docs/attribute-setup.md, and docs/attribute-reciprocal.md
for the arithmetic; in the hardware it is rtl/rast/rast_edge_setup.sv and
rtl/rast/rast_attr_setup.sv.)

With mode bit 11 (triangle setup) the list has the triangle's three vertices,
and the hardware works out the words that the drawing goes by. The list
begins with the three positions, in place of words 0 to 18; after them comes
each interpolated attribute as it is at the three vertices.

    0, 1     x and y of the top vertex, in sixteenths of a pixel (signed)
    2, 3     of the middle vertex
    4, 5     of the bottom vertex
    19..21   depth at the top, the middle, the bottom vertex: 0 to 65535
    25..30   with shading: for each vertex a word with red in its upper
             half and green in its lower, and a word with blue in its lower
             half and, with vertex alpha, alpha in its upper (without, that
             is not looked at); 0 to 255 each
    43..48   with texture: S at the top, the middle, the bottom vertex,
             32 bits each, low half first: what the interpolated S is to be
             there, signed, 16.16 (without perspective: u)
    49..54   T, the same (without perspective: v)
    55..60   with texture and perspective: Q, the same but not signed
    62..67   with a second texture: S2 at the three vertices, as S
    68..73   T2, the same

After word 5 comes word 19, after word 21 word 25 or 43 or the end, after
word 30 word 43 or the end; the rest as in the other list, but that word 61
is never sent. The list ends with the last word that the mode has: 21, 30,
54, 60 or 73.

Then edge setup makes words 0 to 18 from words 0 to 5 (`edge_setup_words`
below). The triangle is rejected (nothing is drawn, and no triangle counted)
if the vertices are not in order from top to bottom (by y; either order for
two with the same y), if no row's centre is between the top and the bottom
vertex on the surface, or if the three are on one line (a degenerate
triangle). The surface's height is the DST_SIZE register's at that moment.

With texture and mip levels on the triangle LOD is made from words 0 to 5
and 43 to 60, and is word 61 (`triangle_lod_word`).

Attribute setup follows (`attr_setup_words` below). It makes for each
attribute the six words in its usual place (19 to 24 for depth, and so on),
which takes the place of what the PC sent there: all per-vertex values are
read before any of those is written. Alpha, which comes with blue, has its six
words in places 74 to 79: no list ever sends those. Then the triangle is
drawn as ever.

An attribute's six words are within the rule of sw/host/raster.py ("How
precise") for the plane through the three per-vertex values as they were
sent: they are made of three quotients by the triangle's area, and each
quotient is the exact one, rounded to the nearest, or the whole number next
to that towards 0 (the division is a multiplication by the area's
reciprocal of 34 bits: `attr_setup_words`). Where a word does not fit its
32 bits (a steep gradient on a narrow triangle), it is the low 32 bits of
what that arithmetic gives.

The vertex buffer, and indexed triangles
----------------------------------------
(docs/vertex-buffer.md.)

The rasteriser has a vertex buffer of 256 vertices, 16 words each:

    0, 1     x and y, in sixteenths of a pixel (signed)
    2        depth: 0 to 65535
    3, 4     red in the upper half and green in the lower; blue in the lower
             half of the next, and alpha in its upper (looked at only with
             vertex alpha on, when the triangle is drawn)
    5..8     u and v in texels: 32 bits each, low half first, signed, 16.16
    9, 10    1/w: 32 bits, not signed; 2**31 at the nearest distance there
             is, half of that twice as far
    11..14   u2 and v2, as u and v

    VTX_ADDR   write [7:0]: the index of the vertex whose first word is
               written next. Reads as that index, with the word within the
               vertex in [11:8].
    VTX_DATA   write: the next word of that vertex. Which words a vertex has
               goes by the mode at each word, like a list's: 0, 1, 2; with
               shading 3 and 4; with texture 5 to 8; with texture and
               perspective 9 and 10 (and without texture too, if colour is in
               perspective: see below); with a second texture 11 to 14. After a vertex's last word comes the
               next vertex's first, after vertex 255 vertex 0.
    PRIM       [1:0] the primitive topology, how the indices written to
               INDEX make triangles: 0 (and 3) a triangle list, every three
               are one; 1 a triangle strip, each with the two before it; 2 a
               triangle fan, each with the first and the one before it
               [2] back-face culling: triangles are culled by their winding
               on the screen, in the order their indices came (for a strip's
               every second triangle: the other winding)
               [3] which are culled: 0 the clockwise ones, 1 the others
               A write is a primitive restart: indices written before are
               dropped.
    INDEX      write [7:0]: the index of a vertex in the vertex buffer; with
               [15], a primitive restart before it. The index that completes
               a triangle starts it.

An indexed triangle is drawn like a list of three vertices, whatever mode
bit 11 says, and the list is made of its three vertices in the vertex
buffer (primitive assembly, `assemble` below): the three are sorted from top
to bottom by y (of two with the same y the one further left is first; two at
the same place stay in the order their indices came in), and x, y, depth,
colour, and u and v go to the list's places as they are. In perspective the
three 1/w are moved left by the same number of bits, as far as the largest
stays below 2**31, and are Q; S and T are u * Q / 2**28 and v * Q / 2**28,
rounded to the nearest whole number (halves up), the low 32 bits; S2 and T2
are made of u2 and v2 the same way.

With mode bit 14, and shading and perspective, an indexed triangle's colour
and alpha are in perspective too (docs/perspective-colour.md), with texture
or without. Primitive assembly then makes for each of red, green, blue and
(with vertex alpha) alpha, c from 0 to 255, a word of 32 bits at each vertex,

    C = (c * 2**20 * Q + 2**27) >> 28                  its low 32 bits

in places 25 to 42 (red, green, blue: six words each, low half first, at the
top, the middle and the bottom vertex) and 74 to 79 (alpha); and Q in places
55 to 60 also where there is no texture. Attribute setup makes gradients of
them in those same places, without the half that it adds to a linear colour,
and a pixel's colour is C / Q, divided as S / Q is, to the nearest whole
number and stopped at 0 and 255 (`perspective_colour`). For a triangle sent
on PARAM the bit does nothing: its list and its colours are as ever.

The parameter list is afterwards at its
first word. A vertex's words are as they were last written, whatever the
mode was then; what they are before any write is not defined (0 here).
"""

AW = 24
MASK = (1 << AW) - 1
M16 = 0xFFFF
M32 = 0xFFFFFFFF
MAX_SIZE = 1024
DEPTH_WORDS = 320 * 240
FAR = 0xFFFF             # what a cleared depth buffer holds after reset: the depth clear value then

# Register offsets within the rasteriser's block. Keep in step with rtl/rast/rast_regs.sv.
CTRL, DST_BASE, DST_SIZE, MODE, PARAM, COLOR, TEX_BASE, TEX_SIZE = 0x00, 0x04, 0x08, 0x0C, 0x10, 0x14, 0x18, 0x1C
TEX_FETCHES = 0x20       # hardware only: blocks of texture fetched from the memory since the last flush
# Counters, set to 0 by CTRL_ZERO: triangles started; pixels of them on the
# surface; those written to the memory (the rest failed the depth test);
# blocks of texture fetched (CachedRasterModel only). And two that only the
# hardware has, which read 0 here: clocks busy, clocks waiting for the cache.
TRIANGLES, PIXELS, WRITTEN, FETCHED, CLOCKS, CACHE_CLOCKS = 0x24, 0x28, 0x2C, 0x30, 0x34, 0x38
# What the design is and has. Read only: a write does nothing.
CAPS = 0x68              # [31:24] the version of the registers' meaning; [23:0] a bit for each capability
LIMITS = 0x6C            # sizes, each as a power of two: [3:0] the largest texture's side, [7:4] the blocks the
                         #   texture cache keeps, [11:8] the vertices of the vertex buffer, [15:12] the words
                         #   that a texture's address is a multiple of
DEPTH_WORDS_REG = 0x70   # the words of the depth buffer
VERSION = 2              # goes up when a register, a parameter word or a command changes its meaning, so that
                         #   a program written for the version before would draw something else
CAP_EDGE_SETUP = 1 << 0  # MODE bit 11, triangle setup: the edge parameters from the vertex positions,
CAP_ATTR_SETUP = 1 << 1  #   and the gradients from the attributes as they are at the vertices
CAP_INDEXED = 1 << 2     # the vertex buffer and indexed triangles, with culling: VTX_ADDR, VTX_DATA, PRIM, INDEX
CAP_DEPTH_STATE = 1 << 3  # DEPTH: depth compare functions, depth clear value, depth only
CAP_BLEND = 1 << 4       # BLEND: alpha blending and additive blending
CAP_ALPHA_TEST = 1 << 5  # ALPHA_TEST, and texel formats with alpha
CAP_SCISSOR = 1 << 6     # SCISSOR_MIN, SCISSOR_MAX
CAP_CLAMP = 1 << 7       # TEX_SIZE bits 11 and 12: clamped texture coordinates
CAP_BLEND_MODES = 1 << 8  # BLEND bit 10: the multiplying and the premultiplied blend modes
CAP_TWO_TEXTURES = 1 << 9  # MODE bit 13, TEX2_BASE, TEX2_SIZE: a second texture on a pixel
TEX_LOD = 0x80           # [11:0] the LOD bias or the fixed level, signed, in sixteenths of a level; [12] it is a fixed level;
                         #   [27:16] and [28] the same for the second texture
LOD_FIXED = 1 << 12
TEX_LOD_MASK = 0x1FFF1FFF
LOWEST_LOD = 0x8000      # the triangle LOD where there is none to be had: level 0
CAP_SECOND_LEVELS = 1 << 10  # TEX2_SIZE bits 8 and 17, TEX_LOD bits 28 to 16: mip levels for the second texture
CAP_VERTEX_ALPHA = 1 << 11   # MODE bit 12: an alpha at each vertex
CAP_COLOR_COMBINE = 1 << 12  # COMBINE: how the texture is combined with the pixel's own colour
CAP_TEXTURE_MIX = 1 << 13    # TEX2_SIZE bit 16: two textures mixed by an alpha
CAP_PERSP_COLOR = 1 << 14    # MODE bit 14: colour and alpha in perspective, for indexed triangles
CAPS_ALL = 0x7FFF        # this model has all of them, unless it is made without some of the last six
COMBINE = 0x84           # [2:0] the colour combine mode, COMBINE_MODULATE to COMBINE_DECAL
COMBINE_NO_TEX_ALPHA = 1 << 4    #   the texture's alpha is left out of the pixel's
COMBINE_NO_VTX_ALPHA = 1 << 5    #   the vertices' alpha is
COMBINE_MASK = 0x37      # the bits that the hardware keeps
SCISSOR_MIN = 0x60       # the scissor rectangle: [10:0] its left column, [26:16] its top row
SCISSOR_MAX = 0x64       #   [10:0] the first column right of it, [26:16] the first row below it
SCISSOR_MASK = 0x07FF07FF
TEX2_BASE, TEX2_SIZE = 0x78, 0x7C        # the second texture (0x74 is kept free for a depth bias)
SCISSOR_ALL = MAX_SIZE << 16 | MAX_SIZE      # SCISSOR_MAX after reset (SCISSOR_MIN: 0)
FOG_COLOR = 0x3C         # the fog's colour, 16 bits
FOG_TABLE = 0x40         # write only: [13:8] an entry of the fog table, [7:0] the amount of fog there
FOG_ENTRIES = 64
VTX_ADDR, VTX_DATA, PRIM, INDEX = 0x44, 0x48, 0x4C, 0x50     # the vertex buffer, and indexed triangles
VTX_COUNT = 256               # vertices in the vertex buffer
V_X, V_Y, V_Z, V_RG, V_B, V_U, V_V, V_W = 0, 1, 2, 3, 4, 5, 7, 9   # a vertex's words in the vertex buffer (u, v and 1/w are two each)
V_U2, V_V2 = 11, 13           #   (and so are the second texture's u and v)
PRIM_LIST, PRIM_STRIP, PRIM_FAN = 0, 1, 2
PRIM_CULL = 4            # back-face culling: triangles are culled by their winding
PRIM_CULL_CCW = 8          # 0: those that are clockwise on the screen are culled; 1: the others
PRIM_MASK = 0xF
INDEX_RESTART = 0x8000       # with an index: a primitive restart before it
DEPTH = 0x54             # depth state: [15:0] the depth clear value, [18:16] the depth compare function, [19] depth only
# The depth compare functions: bit 0 passes a pixel whose depth is less than
# the buffer's (nearer), bit 1 one that is equal, bit 2 one that is greater.
DEPTH_NEVER, DEPTH_LESS, DEPTH_EQUAL, DEPTH_LEQUAL, DEPTH_GREATER, DEPTH_NOTEQUAL, DEPTH_GEQUAL, DEPTH_ALWAYS = range(8)
DEPTH_FUNC_SHIFT = 16
DEPTH_ONLY = 1 << 19     # a pixel that passes writes its depth (with depth write on), and not its colour
DEPTH_MASK = 0xFFFFF     # the bits that the hardware keeps
DEPTH_RESET = DEPTH_LESS << DEPTH_FUNC_SHIFT | FAR
BLEND = 0x58             # blend state: [7:0] the constant alpha, [8] alpha blending on, [9] additive
BLEND_ON = 1 << 8        # mix the pixel with what is in the memory there
BLEND_ADD = 1 << 9       # with BLEND_ON: add to it (blend mode 1)
BLEND_MODE_SHIFT = 9     # bits 10..9, with BLEND_ON: the blend mode
BLEND_OVER, BLEND_ADDITIVE, BLEND_MULTIPLY, BLEND_PREMULT = 0, 1, 2, 3
BLEND_MASK = 0x7FF       # the bits that the hardware keeps
BLEND_RESET = 0xFF       # off; alpha 255
ALPHA_TEST = 0x5C        # alpha test: [7:0] the alpha reference value, [10:8] the alpha compare function
ALPHA_FUNC_SHIFT = 8     #   (the same numbers as the depth compare function: DEPTH_NEVER .. DEPTH_ALWAYS)
ALPHA_MASK = 0x7FF       # the bits that the hardware keeps
ALPHA_RESET = DEPTH_ALWAYS << ALPHA_FUNC_SHIFT       # every pixel passes

CTRL_CLEAR_DEPTH = 1
CTRL_FLUSH_TEX = 2       # the hardware flushes its texture cache: nothing to do here
CTRL_ZERO = 4            # the counters to 0
TEX_LEVELS = 256         # TEX_SIZE: the texture's mip levels follow it
TEX_FORMAT_SHIFT = 9     #   [10:9] the texel format:
TEX_RGB565, TEX_ARGB1555, TEX_ARGB4444 = range(3)
TEX_CLAMP_U = 1 << 11    # TEX_SIZE: u is clamped at the texture's edges, not wrapped around
TEX_CLAMP_V = 1 << 12    #   and v
TEX2_FILTER = 1 << 13    # TEX2_SIZE: bilinear filtering of the second texture
TEX2_TRILINEAR = 1 << 17  #   trilinear filtering of it
TEX2_COMBINE_SHIFT = 14  #   and how the two are combined, three bits:
COMBINE_MODULATE, COMBINE_MODULATE_2X, COMBINE_ADD, COMBINE_ADD_SIGNED = range(4)
COMBINE_DECAL = 4        # for the texture and the pixel's own colour only (COMBINE); 5 to 7 are the same
COMBINE_MIX = 4          # for two textures only (TEX2_SIZE): mixed by the vertices' alpha,
COMBINE_MIX_TEXTURE = 5  #   or with bit 0 by the second texture's; 6 and 7 are the same two
TEX_BLOCK = 64           # words the hardware fetches at a time; TEX_BASE is a multiple of it
MODE_DEPTH_TEST = 1
MODE_DEPTH_WRITE = 2
MODE_SHADE = 4
MODE_DITHER = 8
MODE_TEXTURE = 16
MODE_FILTER = 32
MODE_PERSP = 64
MODE_MIP = 128
MODE_MORTON = 256        # the surface is in Morton order, like a texture
MODE_FOG = 512
MODE_TRILINEAR = 1024    # with mip levels: trilinear filtering
MODE_SETUP = 2048        # triangle setup: the list has the three vertices
MODE_VERTEX_ALPHA = 4096      # with shading and triangle setup: the vertices have an alpha
MODE_TWO_TEXTURES = 8192      # with texture: a second one
MODE_PERSP_COLOR = 16384      # with shading and perspective, for indexed triangles: colour and alpha in perspective
MODE_MASK = 0x7FFF       # the bits that are kept (without a second texture, vertex alpha, or colour in perspective: all but its bit)
TEX_BITS = 8             # the largest texture is 256 x 256

# The parameter words of a triangle, in the order they are written.
P_FLAGS, P_Y, P_ROWS1, P_ROWS2 = 0, 1, 2, 3
P_MAJOR, P_MINOR1, P_MINOR2 = 4, 9, 14      # five words each: x, step, e, n, d
P_Z = 19                                    # six words each: start, row, px; low half first
P_R, P_G, P_B = 25, 31, 37                  # only with shading on
P_U, P_V = 43, 49                           # only with texture on: S and T
P_Q = 55                                    # only with texture and perspective on
P_LOD = 61                                  # only with texture and mip levels on
PARAMS = 62                                 # places in the list with one texture
P_U2, P_V2 = 62, 68                         # only with a second texture: S2 and T2
PARAMS_TWO = 74                             # places in the list with two
P_A = 74                                    # alpha's six words: made by attribute setup, never sent
PLACES = 80                                 # all there are
Q_ONE = 1 << 28                             # the Q of a triangle without perspective
FLAG_DIR = 1                                # the major edge is the right one: walk to the left

BAYER = [[0, 8, 2, 10], [12, 4, 14, 6], [3, 11, 1, 9], [15, 7, 13, 5]]


def signed16(value):
    value &= M16
    return value - 0x10000 if value & 0x8000 else value


def edge_step(x, e, step, n, d):
    """One row down an edge. Returns the new x and remainder, and whether x
    took its extra pixel. All values are 16-bit words."""
    total = e + n                       # 17 bits
    extra = total >= d
    if extra:
        total -= d
    return (x + step + extra) & M16, total & M16, extra


def expand565(color):
    """An RGB565 word to 8 bits per part: the upper bits repeated below."""
    r, g, b = color >> 11, (color >> 5) & 0x3F, color & 0x1F
    return r << 3 | r >> 2, g << 2 | g >> 4, b << 3 | b >> 2


def expand1555(color):
    """An ARGB1555 word to 8 bits per part, red, green, blue and alpha: the
    colours' upper bits repeated below, and alpha 255 or 0."""
    r, g, b = (color >> 10) & 0x1F, (color >> 5) & 0x1F, color & 0x1F
    return r << 3 | r >> 2, g << 3 | g >> 2, b << 3 | b >> 2, 255 * (color >> 15)


def expand4444(color):
    """An ARGB4444 word to 8 bits per part, red, green, blue and alpha: each
    part's four bits twice."""
    return ((color >> 8) & 15) * 17, ((color >> 4) & 15) * 17, (color & 15) * 17, (color >> 12) * 17


def texel_parts(word, tex_format):
    """A texel's red, green, blue and alpha, 8 bits each, for a texture of
    that format (TEX_SIZE bits 10..9)."""
    if tex_format & 2:
        return expand4444(word)
    return expand1555(word) if tex_format else (*expand565(word), 255)


def to565(r, g, b, x, y, dither):
    """8 bits per part to an RGB565 word, for the pixel at x, y."""
    if dither:
        t = BAYER[y & 3][x & 3]
        r, g, b = r - (r >> 5) + (t >> 1), g - (g >> 6) + (t >> 2), b - (b >> 5) + (t >> 1)
    return (r >> 3) << 11 | (g >> 2) << 5 | (b >> 3)


def combined(first, second, mode):
    """A part of the first texture's colour and the same of the second's, 8
    bits each, as one: by the combine mode of TEX2_SIZE. (Or a part of the
    texture's colour and of the pixel's own, by COMBINE's: `lit`.)"""
    if mode == COMBINE_ADD:
        return min(255, first + second)
    if mode == COMBINE_ADD_SIGNED:
        return max(0, min(255, first + second - 128))
    return min(255, (first * (second + 1)) >> (7 if mode == COMBINE_MODULATE_2X else 8))


def mixed(first, second, alpha):
    """From one part to the other by an alpha: 0 is the first, 255 the second."""
    return first + (((second - first) * (alpha + (alpha >> 7))) >> 8)


def two_as_one(first, second, vertex_alpha, mode):
    """The parts of two textures' colours at a pixel (each one's alpha last)
    as one texture's: by the combine mode of TEX2_SIZE. The alpha is the first's."""
    if mode & COMBINE_MIX:
        alpha = second[3] if mode & 1 else vertex_alpha
        return [mixed(a, b, alpha) for a, b in zip(first[:3], second)] + first[3:]
    return [combined(a, b, mode) for a, b in zip(first[:3], second)] + first[3:]


def lit(texel, own, combine):
    """The colour of a pixel with texture: of the texture's parts there (its
    alpha last) and the pixel's own colour, by the register COMBINE."""
    if combine & COMBINE_DECAL:
        return [mixed(c, t, texel[3]) for t, c in zip(texel, own)]
    return [combined(t, c, combine & 3) for t, c in zip(texel, own)]


def fog_weight(table, depth):
    """How far a pixel of this depth goes towards the fog's colour: 0 not at
    all, 256 all the way."""
    i = depth >> 10
    here, after = table[i], table[min(i + 1, FOG_ENTRIES - 1)]
    amount = here + (((after - here) * ((depth >> 2) & 0xFF)) >> 8)
    return amount + (amount >> 7)


def two_textures_on(mode):
    """Whether pixels have a second texture."""
    return bool(mode & MODE_TEXTURE and mode & MODE_TWO_TEXTURES)


def vertex_alpha_on(mode):
    """Whether vertices have an alpha, for a triangle that goes through
    triangle setup."""
    return bool(mode & MODE_SHADE and mode & MODE_VERTEX_ALPHA)


def persp_color_on(mode):
    """Whether colour and alpha are in perspective, for an indexed triangle."""
    return bool(mode & MODE_SHADE and mode & MODE_PERSP and mode & MODE_PERSP_COLOR)


def last_word(mode):
    """The place of the last parameter word a triangle has in this mode."""
    if two_textures_on(mode):
        return P_V2 + 5
    if mode & MODE_TEXTURE:
        if mode & MODE_MIP and not mode & MODE_SETUP:
            return P_LOD
        return P_Q + 5 if mode & MODE_PERSP else P_V + 5
    if mode & MODE_SETUP:
        return P_R + 5 if mode & MODE_SHADE else P_Z + 2
    return P_B + 5 if mode & MODE_SHADE else P_Z + 5


def next_place(count, mode):
    """The place of the parameter word that comes after the one at `count`,
    which is not the list's last. (The first of these that holds: the mode
    may have been changed within a list.)"""
    vertices = mode & MODE_SETUP
    if count == 5 and vertices:
        return P_Z
    if count == P_Z + 2 and vertices:
        return P_R if mode & MODE_SHADE else P_U
    if count == P_R + 5 and vertices:
        return P_U
    if count == P_Z + 5 and not mode & MODE_SHADE:
        return P_U
    if count == P_V + 5 and not mode & MODE_PERSP or count == P_Q + 5:
        return P_LOD if mode & MODE_MIP and not vertices else P_U2
    return count + 1


def list_length(mode):
    """How many parameter words a triangle has in this mode."""
    texture = ((18 if mode & MODE_PERSP else 12) + (1 if mode & MODE_MIP and not mode & MODE_SETUP else 0)
               + (12 if two_textures_on(mode) else 0)) if mode & MODE_TEXTURE else 0
    if mode & MODE_SETUP:
        return 9 + (6 if mode & MODE_SHADE else 0) + texture
    return 25 + (18 if mode & MODE_SHADE else 0) + texture


def first_row(y):
    """The first row whose centre is at or below `y` (sixteenths of a pixel)."""
    return (y + 7) >> 4


def edge_words(a, b, row):
    """The five words of the edge from vertex `a` down to vertex `b`, in
    `row`: x, step, remainder e, n, d (see edge_step). x is the first pixel
    whose centre is at or to the right of the edge in that row; the
    remainder counts in 1/dy of a pixel. Whole numbers only: two
    multiplications and two divisions."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    p = (a[0] - 8) * dy + dx * (16 * row + 8 - a[1]) + 16 * dy - 1
    x, e = divmod(p >> 4, dy)           # rounded down, also where p is negative
    step, n = divmod(dx, dy)
    return [x & M16, step & M16, e, n, dy]


def edge_setup_words(verts, height):
    """Edge setup: parameter words 0 to 18 from the six words of the vertex
    positions (`verts`), for a surface of `height` rows; or None if the
    triangle is rejected."""
    a, b, c = ((signed16(verts[i]), signed16(verts[i + 1])) for i in (0, 2, 4))
    if not a[1] <= b[1] <= c[1]:
        return None
    area = (b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1])
    top, bottom = max(first_row(a[1]), 0), min(first_row(c[1]), height)
    if top >= bottom or area == 0:
        return None
    middle = min(max(first_row(b[1]), top), bottom)
    words = [FLAG_DIR if area < 0 else 0, top, middle - top, bottom - middle]
    words += edge_words(a, c, top)
    words += edge_words(a, b, top) if middle > top else [0] * 5
    words += edge_words(b, c, middle) if bottom > middle else [0] * 5
    return words


def signed32(value):
    value &= M32
    return value - (1 << 32) if value & (1 << 31) else value


def vertex_attrs(params, mode, persp_color=False):
    """The interpolated attributes that the mode has, from a list of
    per-vertex attributes: for each, the place of its six words, what it is
    at the top, the middle and the bottom vertex as a whole number of
    1/65536, and whether half a unit is added to where it starts (for depth
    and colour, of which the drawing uses the whole part: see
    `attr_setup_words`). `persp_color`: the colours are those of an indexed
    triangle with colour in perspective, 32 bits at each vertex."""
    out = [(P_Z, [word << 16 for word in params[P_Z:P_Z + 3]], True)]
    whole = lambda place: [params[at] | params[at + 1] << 16 for at in range(place, place + 6, 2)]  # noqa: E731
    if persp_color:
        for place in (P_R, P_G, P_B) + ((P_A,) if vertex_alpha_on(mode) else ()):
            out.append((place, [signed32(value) for value in whole(place)], False))
        if not mode & MODE_TEXTURE:
            out.append((P_Q, whole(P_Q), False))
    elif mode & MODE_SHADE:
        words = params[P_R:P_R + 6]
        out.append((P_R, [(word >> 8) << 16 for word in words[0::2]], True))
        out.append((P_G, [(word & 0xFF) << 16 for word in words[0::2]], True))
        out.append((P_B, [(word & 0xFF) << 16 for word in words[1::2]], True))
        if vertex_alpha_on(mode):
            out.append((P_A, [(word >> 8) << 16 for word in words[1::2]], True))
    if mode & MODE_TEXTURE:
        for place in ((P_U, P_V) + ((P_Q,) if mode & MODE_PERSP else ()) + ((P_U2, P_V2) if two_textures_on(mode) else ())):
            out.append((place, whole(place) if place == P_Q else [signed32(value) for value in whole(place)], False))
    return out


def attr_reciprocal(area):
    """The reciprocal of a triangle's area (the direction's sum without its
    sign: 1 to below 2**32) as attribute setup has it
    (docs/attribute-reciprocal.md): (inverse, n). The area moved left n
    places has its bit 31 set, and the inverse is 2**65 - 1 divided by that,
    rounded down: 34 bits, the top one set."""
    n = 32 - area.bit_length()
    return ((1 << 65) - 1) // (area << n), n


def attr_quotient(dividend, inverse, n):
    """A dividend (with a sign, of any size) divided by the area whose
    reciprocal this is, to the nearest: the product, moved right one place
    less than all the way (rounded down, as `>>` does), one added, the last
    place dropped. It is the exact quotient rounded to the nearest of
    dividend / area * (1 - e) with e from 0 to below 2**-33: so it is the
    exact quotient rounded to the nearest (halves up), or the whole number
    next to that towards 0, for every quotient below 2**32 either way."""
    return ((dividend * inverse >> (64 - n)) + 1) >> 1


def attr_setup_words(verts, head, values, half):
    """Attribute setup: the six words of an interpolant (start, gradient per
    row, gradient per pixel; low half first) from what the attribute is at
    the three vertices.

    `verts` are the six words of the vertex positions, `head` the words 0 to
    18 made of them (`edge_setup_words`), `values` three whole numbers of
    1/65536, at the top, the middle and the bottom vertex; with `half`, half
    a unit (32768) is added to the start.

    Whole numbers only. With a, b, c the vertices and va, vb, vc the values:

        area   = (b.x - a.x) * (c.y - a.y) - (c.x - a.x) * (b.y - a.y)
        across = (vb - va) * (c.y - a.y) - (vc - va) * (b.y - a.y)
        down   = (vc - va) * (b.x - a.x) - (vb - va) * (c.x - a.x)

    across / area is the gradient per sixteenth of a pixel to the right,
    down / area the same downwards. (All three with the other
    sign where area is below 0: the divisions are by a number above 0.)
    Three divisions, each to the nearest, and each done as a multiplication
    by the area's reciprocal (q is `attr_quotient`, with `attr_reciprocal`
    of the area; docs/attribute-reciprocal.md):

        per pixel = q(16 * across)
        per row   = q(16 * down) + step * per pixel
        start     = va + q(across * dx + down * dy)

    with `step` the whole pixels that the long edge moves per row (the
    drawing adds "per row" when the long edge moves by just that: see the
    top), and dx, dy the way from vertex a to the centre of the first row's
    first pixel, in sixteenths. Each of the three is kept as its low 32
    bits."""
    (ax, ay), (bx, by), (cx, cy) = ((signed16(verts[i]), signed16(verts[i + 1])) for i in (0, 2, 4))
    va, vb, vc = values
    area = (bx - ax) * (cy - ay) - (cx - ax) * (by - ay)
    across = (vb - va) * (cy - ay) - (vc - va) * (by - ay)
    down = (vc - va) * (bx - ax) - (vb - va) * (cx - ax)
    left = area < 0                          # the long edge is the right one: the first pixel is the one before it
    if left:
        area, across, down = -area, -across, -down
    dx = 16 * (signed16(head[P_MAJOR]) - left) + 8 - ax
    dy = 16 * head[P_Y] + 8 - ay
    step = (cx - ax) // (cy - ay)            # (head[P_MAJOR + 1] is its low 16 bits: it has 17 for an edge 1/16 of a pixel high)
    inverse, n = attr_reciprocal(area)
    per_px = attr_quotient(16 * across, inverse, n)
    per_row = attr_quotient(16 * down, inverse, n) + step * per_px
    start = va + attr_quotient(across * dx + down * dy, inverse, n) + (0x8000 if half else 0)
    return [word for value in (start, per_row, per_px) for word in (value & M16, (value >> 16) & M16)]


def vtx_last_word(mode):
    """The last word that a vertex in the vertex buffer has in this mode."""
    if two_textures_on(mode):
        return V_V2 + 1
    if mode & MODE_TEXTURE:
        return V_W + 1 if mode & MODE_PERSP else V_V + 1
    if persp_color_on(mode):
        return V_W + 1
    return V_B if mode & MODE_SHADE else V_Z


def vtx_next_word(word, mode):
    """The word of a vertex in the vertex buffer that comes after `word`,
    which is not its last."""
    if word == V_Z and not mode & MODE_SHADE:
        return V_U
    if word == V_B and not mode & MODE_TEXTURE:           # (not the last: colour in perspective)
        return V_W
    if word == V_V + 1 and not mode & MODE_PERSP:
        return V_U2
    return word + 1


def sort_by_y(xys):
    """Three vertex positions in the order they came in, sorted from top to
    bottom by their y, then from left to right by their x (both signed), two
    at the same place in the order they came in; and whether that changes
    the winding (an odd number of pairs has changed places). It is the
    order in which sw/host/raster.py sends a list's vertices."""
    keys = [(signed16(y), signed16(x)) for x, y in xys]
    order = sorted(range(3), key=lambda i: keys[i])
    swaps = sum(order.index(i) > order.index(j) for i in range(3) for j in range(i + 1, 3))
    return order, bool(swaps & 1)


def scaled_q(ws):
    """Q at three vertices from their 1/w: all three moved left by the same
    number of bits, as far as the largest of them stays below 2**31 (and not
    at all if one is 2**30 or more)."""
    most, n = ws[0] | ws[1] | ws[2], 0
    while n < 30 and not (most << n) & 0xC0000000:
        n += 1
    return [(w << n) & M32 for w in ws]


def assemble(vertices, mode):
    """Primitive assembly: the words of a list of per-vertex attributes,
    made of three vertices from the vertex buffer (each its words, as many as
    the mode has or more, in the order their indices came): {place: word}, and whether
    sorting them changed the winding."""
    order, swapped = sort_by_y([(vert[V_X], vert[V_Y]) for vert in vertices])
    vertices = [vertices[i] for i in order]
    words = {}
    both = lambda vert, at: vert[at] | vert[at + 1] << 16  # noqa: E731
    qs = scaled_q([both(vert, V_W) for vert in vertices])
    for k, vert in enumerate(vertices):
        words[2 * k], words[2 * k + 1], words[P_Z + k] = vert[V_X], vert[V_Y], vert[V_Z]
        if persp_color_on(mode):
            parts = {P_R: vert[V_RG] >> 8, P_G: vert[V_RG] & 0xFF, P_B: vert[V_B] & 0xFF}
            if vertex_alpha_on(mode):
                parts[P_A] = vert[V_B] >> 8
            made = {place: (((part << COLOR_UP) * qs[k] + (1 << 27)) >> 28) & M32 for place, part in parts.items()}
            for place, value in {**made, P_Q: qs[k]}.items():
                words[place + 2 * k], words[place + 2 * k + 1] = value & M16, value >> 16
        elif mode & MODE_SHADE:
            words[P_R + 2 * k], words[P_R + 2 * k + 1] = vert[V_RG], vert[V_B]
    if mode & MODE_TEXTURE:
        pairs = [(P_U, V_U), (P_V, V_V)] + ([(P_U2, V_U2), (P_V2, V_V2)] if two_textures_on(mode) else [])
        made = {place: [both(vert, at) for vert in vertices] for place, at in pairs}
        if mode & MODE_PERSP:
            made = {place: [((signed32(part) * q + (1 << 27)) >> 28) & M32 for part, q in zip(parts, qs)] for place, parts in made.items()}
            made[P_Q] = qs
        for place, values in made.items():
            for k, value in enumerate(values):
                words[place + 2 * k], words[place + 2 * k + 1] = value & M16, value >> 16
    return words, swapped


# What is added to 512 * the log2 of a length in `triangle_lod_word`: 16 / 3 (the
# sixteenths of a pixel, and the middle being a third of three vertices), 2**12 (u is
# 4096 * S / Q) and 2**-62 (see "Which mip level"); less 0.086, half of how far the
# log2 of a pixel's Q is out at the most.
LOD_CONSTANT = -24408
# How much log2(1 + f) is above f, in 1/256, by the upper 5 bits of f.
LOG2_MORE = (2, 5, 8, 10, 13, 15, 16, 18, 19, 20, 21, 21, 22, 22, 22, 22,
             22, 21, 21, 20, 19, 18, 17, 15, 14, 12, 11, 9, 7, 5, 3, 1)


def log2_256(x):
    """log2 of a number above 0, in 1/256: the place of its first 1, the 8
    bits below that as the fraction, and what that is too small by."""
    n = x.bit_length() - 1
    f = (x << 8 >> n) & 255
    return 256 * n + f + LOG2_MORE[f >> 3]


def bits_above(numbers, bits):
    """By how many bits to shift all of these to the right so that the
    largest has no more than `bits`, and a sign."""
    return max(max((x if x >= 0 else ~x).bit_length() for x in numbers) - bits, 0)


def triangle_lod_word(verts, stq, nearest, tex_lod):
    """The triangle LOD: the log2 of how many texels a step of one pixel
    crosses at the triangle's middle, to the right or down, whichever is
    more, counted from Q = 2**31; a signed 16-bit word in sixteenths of a
    level.

    `verts` are the six words of the vertex positions, `stq` S, T and Q at
    the three vertices as they are in the list, words of 32 bits (Q is not
    signed; without perspective it is 2**28). `nearest`: pixels take the
    nearest mip level (no trilinear filtering), so half a level is added:
    they round down. `tex_lod`: the register, for its LOD bias.

    Whole numbers only (docs/triangle-lod.md). For vertices i and j

        m = S_i * Q_j - S_j * Q_i        in full, 65 bits

    (and the same with T) is Q_i * Q_j times how far apart they are in the
    texture. One of (Q_i + Q_j + 1) // 2 or less can be all from S and T
    having been rounded, and counts as 0. With (i, j) = (a, b), (b, c), (c, a)

        n = the sum of three m, each times (y_i + y_j - 2 * the third one's y)

    is 3 * area times the change of u (or v) for a step to the right, but
    for a power of 2; with x in place of y, for a step down. Before the products with m, all six m are
    shifted right by the same number of bits so that the largest has 17 and
    a sign; so are the four n before they are squared."""
    (ax, ay), (bx, by), (cx, cy) = ((signed16(verts[i]), signed16(verts[i + 1])) for i in (0, 2, 4))
    area = abs((bx - ax) * (cy - ay) - (cx - ax) * (by - ay))
    pairs = ((0, 1), (1, 2), (2, 0))
    s, t = ([signed32(part) for part in parts] for parts in stq[:2])
    q = [part & M32 for part in stq[2]]
    ms = []
    for part in (s, t):
        for i, j in pairs:
            m = part[i] * q[j] - part[j] * q[i]
            ms.append(0 if abs(m) <= (q[i] + q[j] + 1) >> 1 else m)
    shift = bits_above(ms, 17)
    ms = [m >> shift for m in ms]
    ns = []
    for at in ((ay, by, cy), (ax, bx, cx)):                       # a step to the right; down
        weights = [at[i] + at[j] - 2 * at[3 - i - j] for i, j in pairs]
        ns += [sum(w * m for w, m in zip(weights, some)) for some in (ms[:3], ms[3:])]
    more = bits_above(ns, 17)
    ns = [n >> more for n in ns]
    most = max(ns[0] * ns[0] + ns[1] * ns[1], ns[2] * ns[2] + ns[3] * ns[3])
    if most == 0:
        return 0x8000                # one texel all over: the lowest there is, level 0
    lod = (log2_256(most) + 512 * (shift + more) - 2 * log2_256(area) + LOD_CONSTANT + 16) >> 5
    return (lod + (8 if nearest else 0) + (0 if tex_lod & LOD_FIXED else signed12(tex_lod))) & M16


def signed12(x):
    return ((x & 0xFFF) ^ 0x800) - 0x800


def reciprocal(mantissa):
    """2**31 divided by a 16-bit number whose top bit is set and whose other
    15 bits are `mantissa`, rounded down: 32768 .. 65536."""
    return (1 << 31) // (0x8000 | mantissa)


def leading_zeros(q):
    """How many zero bits a 32-bit number has above its first 1: 31 if it
    has no 1 at all, or only the last."""
    return min(32 - (q & M32).bit_length(), 31)


def mip_lod(q, base, fixed=False):
    """A pixel's LOD, in sixteenths of a mip level, from its Q and the
    triangle LOD `base` (the parameter word): see "Which mip level". With
    `fixed`, `base` is the LOD."""
    if fixed:
        return signed16(base)
    n = leading_zeros(q)
    return signed16(base) + 32 * n - ((((q & M32) << n) >> 26) & 31)


def mip_level(q, base, last, fixed=False):
    """The mip level for a pixel: 0 .. last."""
    return min(max(mip_lod(q, base, fixed) >> 4, 0), last)


def mip_levels(q, base, last, fixed=False):
    """For trilinear filtering: a pixel's own mip level, the next one, and
    how far it is from the first towards the second, in sixteenths. Where
    there is no next one (at the last level, and below level 0) both are
    the same and the distance is 0."""
    lod = mip_lod(q, base, fixed)
    if lod < 0:
        return 0, 0, 0
    if lod >> 4 >= last:
        return last, last, 0
    return lod >> 4, (lod >> 4) + 1, lod & 15


def morton(u, v):
    """The place of texel u, v in a square picture kept in Morton order:
    the bits of u and v in turn, u's lowest bit lowest."""
    at = 0
    for bit in range(12):
        at |= ((u >> bit) & 1) << (2 * bit) | ((v >> bit) & 1) << (2 * bit + 1)
    return at


def place_in(turns, u, v):
    """The place of texel u, v in a picture whose shorter side is
    1 << turns: the lowest `turns` bits of u and v in turn, and above them
    what is left, which only the longer side has. (Both are taken, one on
    top of the other: for a u and a v that both go beyond the shorter side
    the place means nothing.)"""
    low = (1 << turns) - 1
    return morton(u & low, v & low) | ((u | v) >> turns) << (2 * turns)


def level_sides(nu, nv, level):
    """The logarithms of a level's width and height, for a texture of
    1 << nu by 1 << nv: each a level's worth less, but not below 0."""
    return max(nu - level, 0), max(nv - level, 0)


def level_start(nu, nv, level):
    """Where a level begins, counted from the texture's address: after all
    the levels before it. (In bits: the levels' sizes are powers of two,
    each smaller than the one before, so this is a 1 for each of them and no
    sum. For a square texture, a 1 in every other place.)"""
    return sum(1 << sum(level_sides(nu, nv, before)) for before in range(level))


def texel_place(nu, nv, level, u, v):
    """Where texel u, v of a level is, counted from the address of a
    texture of 1 << nu by 1 << nv texels: after all the levels before."""
    ku, kv = level_sides(nu, nv, level)
    return level_start(nu, nv, level) + place_in(min(ku, kv), u, v)


def pyramid_words(nu, nv=None):
    """How many words a texture of 1 << nu by 1 << nv texels (square, if
    only one is given) has with all its levels."""
    nv = nu if nv is None else nv
    return level_start(nu, nv, max(nu, nv) + 1)


def surface_turns(width, height):
    """For a surface in Morton order: how many bits of x and y take
    turns, the logarithm of its shorter side, rounded up: the bits that the
    shorter side's coordinate has."""
    return max(min(width, height) - 1, 0).bit_length()


def perspective(s, t, q):
    """u = S / Q and v = T / Q for one pixel, as the hardware divides (see
    "A pixel's texture coordinates" at the top). Returns each in sixteenths
    of a texel, as a signed number of 20 bits: -8192 to just below 8192
    texels. (Wrapping around looks at the lowest 12 bits of it only.)"""
    q &= M32
    n = leading_zeros(q)
    r = reciprocal(((q << n) >> 16) & 0x7FFF)
    out = []
    for value in (s, t):
        window = ((signed32(value) << n) >> 15) & 0x3FFFF      # 18 bits, signed
        window -= (window & 0x20000) << 1
        wide = ((window * r) >> 16) & 0xFFFFF
        out.append(wide - ((wide & 0x80000) << 1))
    return out


COLOR_UP = 20            # colour in perspective: a colour is c << COLOR_UP times Q / 2**28 (docs/perspective-colour.md says why)


def perspective_colour(c, q):
    """One part of a pixel's colour (or its alpha) from its interpolants C
    and Q: divided as a texture coordinate is, which gives 256ths, to the
    nearest whole number, stopped at 0 and 255. (It leaves those only where
    Q has few bits: beside a vertex very much nearer.)"""
    return min(max((perspective(c, 0, q)[0] + 128) >> 8, 0), 255)


class TextureState:
    """What the registers say of a texture."""

    def __init__(self):
        self.base = 0
        self.nu = self.nv = 0      # it is 1 << nu texels wide and 1 << nv high
        self.levels = False        # its mip levels follow it
        self.format = TEX_RGB565   # what a texel's bits are
        self.clamp = 0             # TEX_CLAMP_U, TEX_CLAMP_V

    def set_size(self, value, tex_bits):
        """A write to TEX_SIZE, or to TEX2_SIZE, as far as the two are the same."""
        self.nu, self.nv = min(value & 0xF, tex_bits), min((value >> 4) & 0xF, tex_bits)
        self.format = (value >> TEX_FORMAT_SHIFT) & 3
        self.clamp = value & (TEX_CLAMP_U | TEX_CLAMP_V)
        self.levels = bool(value & TEX_LEVELS)

    def size_word(self):
        return self.nu | self.nv << 4 | (TEX_LEVELS if self.levels else 0) | self.format << TEX_FORMAT_SHIFT | self.clamp


class RasterModel:
    def __init__(self, mem, depth_words=DEPTH_WORDS, tex_bits=TEX_BITS, two_textures=True, vertex_alpha=True, color_combine=True,
                 texture_mix=True, perspective_color=True):
        """`mem` is indexed by word address, for writing pixels and for
        reading textures (a word that is not there reads as 0).
        `two_textures`: whether the design has a second texture on a pixel;
        `vertex_alpha`: whether its vertices can have an alpha;
        `color_combine`: whether it has the register COMBINE;
        `texture_mix`: whether it can mix two textures by an alpha;
        `perspective_color`: whether it has colour in perspective."""
        self.has_two, self.has_combine = two_textures, color_combine
        self.mode_mask = MODE_MASK & ~(0 if two_textures else MODE_TWO_TEXTURES) & ~(0 if vertex_alpha else MODE_VERTEX_ALPHA) \
            & ~(0 if perspective_color else MODE_PERSP_COLOR)
        self.caps = CAPS_ALL & ~(0 if two_textures else CAP_TWO_TEXTURES | CAP_SECOND_LEVELS) & ~(0 if vertex_alpha else CAP_VERTEX_ALPHA) \
            & ~(0 if color_combine else CAP_COLOR_COMBINE) & ~(0 if texture_mix and two_textures else CAP_TEXTURE_MIX) \
            & ~(0 if perspective_color else CAP_PERSP_COLOR)
        self.tex2_kept = TEX2_FILTER | TEX2_TRILINEAR | (7 if texture_mix else 3) << TEX2_COMBINE_SHIFT
        self.combine = 0                 # COMBINE: modulate, and both alphas are factors of the pixel's
        self.with_alpha = False          # the triangle being drawn has an alpha interpolated from its vertices
        self.persp_color = False         #   and has its colour (and that alpha) in perspective
        self.tex1, self.tex2 = TextureState(), TextureState()      # the texture, and the second one
        self.tex2_bits = 0               # TEX2_FILTER, TEX2_TRILINEAR, and the combine mode
        self.second_lod = LOWEST_LOD     # the triangle LOD for the second texture (it is not in the list)
        self.tex_lod = 0                 # the LOD bias, or a fixed level
        self.mem = mem
        self.rejected = 0                 # triangles rejected by edge setup (no register: for the tests)
        self.culled = 0                  # indexed triangles culled by their winding (the same)
        self.indexed_count = 0                # indexed triangles started: drawn, culled, or rejected
        self.vertices = [[0] * 16 for _ in range(VTX_COUNT)]   # the vertex buffer's words
        self.vtx_addr = self.vtx_word = 0         # where the next word written to VTX_DATA goes
        self.prim = 0
        self._restart()
        self.depth = [0] * depth_words   # as a block RAM is after configuration
        self.tex_bits = tex_bits         # the largest texture is 1 << tex_bits texels a side
        self.dst_base = 0
        self.dst_w, self.dst_h = 320, 240
        self.mode = MODE_DEPTH_TEST | MODE_DEPTH_WRITE
        self.depth_state = DEPTH_RESET
        self.blend_state = BLEND_RESET
        self.alpha_state = ALPHA_RESET
        self.cache_sets = CACHE_SETS     # what LIMITS says of the texture cache (this model has none: the board's)
        self.scissor_min, self.scissor_max = 0, SCISSOR_ALL
        self.dst_reads = []              # addresses read for blending, in order
        self.color = 0
        self.params = [0] * PLACES
        self.count = 0                   # parameter words received
        self.counters = {TRIANGLES: 0, PIXELS: 0, WRITTEN: 0, FETCHED: 0}
        self.fog_color = 0
        self.fog_table = [0] * FOG_ENTRIES

    def _restart(self):
        """A primitive restart: no indices have come yet."""
        self.indices = []                # indices of the vertices that the next triangle is made with
        self.odd = False                 # a strip's every second triangle has the other winding

    def _setup(self, odd=None):
        """Triangle setup. The list has its vertex positions in places 0 to
        5 and then the attributes as they are at the vertices: work out the
        words that the drawing interpolates with, and draw.
        `odd`: for an indexed triangle, whether its vertices have the other
        winding than in the order their indices came."""
        verts = self.params[:6]
        head = edge_setup_words(verts, self.dst_h)
        if head is None:
            self.rejected += 1
            return
        if odd is not None and self.prim & PRIM_CULL:
            others = bool(head[P_FLAGS] & FLAG_DIR) != odd        # in the order the indices came: not clockwise
            if others == bool(self.prim & PRIM_CULL_CCW):
                self.culled += 1              # (none of words 0 to 18 is in the list, as in the hardware:
                return                        #  edge setup stops when it knows the winding)
        self.params[:P_Z] = head
        if self.mode & MODE_TEXTURE and self.mode & MODE_MIP:
            both = lambda at: [self.params[k] | self.params[k + 1] << 16 for k in range(at, at + 6, 2)]  # noqa: E731
            q = both(P_Q) if self.mode & MODE_PERSP else [Q_ONE] * 3
            self.params[P_LOD] = triangle_lod_word(verts, (both(P_U), both(P_V), q), not self.mode & MODE_TRILINEAR, self.tex_lod)
            if two_textures_on(self.mode):
                self.second_lod = triangle_lod_word(verts, (both(P_U2), both(P_V2), q), not self.tex2_bits & TEX2_TRILINEAR,
                                                    self.tex_lod >> 16)
        self.persp_color = odd is not None and persp_color_on(self.mode)         # (indexed triangles only)
        for place, per_vertex, half in vertex_attrs(self.params, self.mode, self.persp_color):
            self.params[place:place + 6] = attr_setup_words(verts, head, per_vertex, half)
        self.with_alpha = vertex_alpha_on(self.mode)
        self._triangle()

    def _draw_indexed(self, indices, odd):
        self.indexed_count += 1
        words, swapped = assemble([self.vertices[n] for n in indices], self.mode)
        for place, word in words.items():
            self.params[place] = word
        self.count = 0
        self._setup(odd != swapped)

    # ---- registers ---------------------------------------------------------
    def write(self, addr, value):
        value &= M32
        size = lambda field: min(field & 0x7FF, MAX_SIZE)  # noqa: E731
        if addr == CTRL:
            self.count = 0               # any write starts the parameter list afresh
            if value & CTRL_CLEAR_DEPTH:
                self.depth = [self.depth_state & M16] * len(self.depth)
            if value & CTRL_ZERO:
                self.counters = dict.fromkeys(self.counters, 0)
        elif addr == DST_BASE:
            self.dst_base = value & MASK
        elif addr == DST_SIZE:
            self.dst_w, self.dst_h = size(value), size(value >> 16)
        elif addr == MODE:
            self.mode = value & self.mode_mask
        elif addr == DEPTH:
            self.depth_state = value & DEPTH_MASK
        elif addr == BLEND:
            self.blend_state = value & BLEND_MASK
        elif addr == ALPHA_TEST:
            self.alpha_state = value & ALPHA_MASK
        elif addr == COLOR:
            self.color = value & M16
        elif addr == FOG_COLOR:
            self.fog_color = value & M16
        elif addr == FOG_TABLE:
            self.fog_table[(value >> 8) % FOG_ENTRIES] = value & 0xFF
        elif addr == TEX_BASE:
            self.tex1.base = value & MASK & -TEX_BLOCK
        elif addr == TEX_SIZE:
            self.tex1.set_size(value, self.tex_bits)
        elif addr == TEX2_BASE and self.has_two:
            self.tex2.base = value & MASK & -TEX_BLOCK
        elif addr == TEX2_SIZE and self.has_two:
            self.tex2.set_size(value, self.tex_bits)
            self.tex2_bits = value & self.tex2_kept
        elif addr == COMBINE and self.has_combine:
            self.combine = value & COMBINE_MASK
        elif addr == TEX_LOD:
            self.tex_lod = value & TEX_LOD_MASK
        elif addr == SCISSOR_MIN:
            self.scissor_min = value & SCISSOR_MASK
        elif addr == SCISSOR_MAX:
            self.scissor_max = value & SCISSOR_MASK
        elif addr == PARAM:
            self.params[self.count] = value & M16
            # (>= and not ==: the mode may have been changed within a list.)
            if self.count >= last_word(self.mode):
                self.count = 0
                if self.mode & MODE_SETUP:
                    self._setup()
                else:
                    self.second_lod = LOWEST_LOD          # (this list has no word for it,
                    self.with_alpha = False               #  and none for alpha,
                    self.persp_color = False              #  and its colours are linear)
                    self._triangle()
            else:
                self.count = next_place(self.count, self.mode)
        elif addr == VTX_ADDR:
            self.vtx_addr, self.vtx_word = value % VTX_COUNT, 0
        elif addr == VTX_DATA:
            self.vertices[self.vtx_addr][self.vtx_word] = value & M16
            # (>= and not ==: the mode may have been changed within a vertex.)
            if self.vtx_word >= vtx_last_word(self.mode):
                self.vtx_addr, self.vtx_word = (self.vtx_addr + 1) % VTX_COUNT, 0
            else:
                self.vtx_word = vtx_next_word(self.vtx_word, self.mode)
        elif addr == PRIM:
            self.prim = value & PRIM_MASK
            self._restart()
        elif addr == INDEX:
            if value & INDEX_RESTART:
                self._restart()
            self.indices.append(value % VTX_COUNT)
            if len(self.indices) < 3:
                return
            triangle = (tuple(self.indices), self.odd)
            kind = self.prim & 3
            if kind == PRIM_STRIP:
                self.indices, self.odd = self.indices[1:], not self.odd
            elif kind == PRIM_FAN:
                self.indices = [self.indices[0], self.indices[2]]
            else:
                self.indices = []
            self._draw_indexed(*triangle)

    def _mem_read(self, addr):
        try:
            return self.mem[addr]
        except (KeyError, IndexError):
            return 0

    def read(self, addr):
        return {
            CTRL: 0,  # never busy: the model finishes each command at once
            DST_BASE: self.dst_base,
            DST_SIZE: self.dst_h << 16 | self.dst_w,
            MODE: self.mode,
            PARAM: self.count,
            VTX_ADDR: self.vtx_word << 8 | self.vtx_addr,
            PRIM: self.prim,
            DEPTH: self.depth_state,
            BLEND: self.blend_state,
            ALPHA_TEST: self.alpha_state,
            COLOR: self.color,
            FOG_COLOR: self.fog_color,
            TEX_BASE: self.tex1.base,
            TEX_SIZE: self.tex1.size_word(),
            TEX2_BASE: self.tex2.base,
            TEX2_SIZE: self.tex2.size_word() | self.tex2_bits,
            TEX_LOD: self.tex_lod,
            COMBINE: self.combine,
            SCISSOR_MIN: self.scissor_min,
            SCISSOR_MAX: self.scissor_max,
            CAPS: VERSION << 24 | self.caps,
            LIMITS: self.tex_bits | self.cache_sets << 4 | (VTX_COUNT.bit_length() - 1) << 8
                    | (TEX_BLOCK.bit_length() - 1) << 12,
            DEPTH_WORDS_REG: len(self.depth),
            **self.counters,
        }.get(addr, 0)

    # ---- drawing -----------------------------------------------------------
    def _triangle(self):
        self.counters[TRIANGLES] += 1
        p = self.params
        shade = bool(self.mode & MODE_SHADE)
        left = bool(p[P_FLAGS] & FLAG_DIR)                # walking to the left
        y, rows1, rows2 = p[P_Y], p[P_ROWS1], p[P_ROWS2]
        x_major, e_major = p[P_MAJOR], p[P_MAJOR + 2]
        x_minor, e_minor = p[P_MINOR1], p[P_MINOR1 + 2]
        minor = P_MINOR1

        # The interpolants: depth; with shading red, green, blue, and with
        # vertex alpha that; with texture S, T and Q. (Those that the mode leaves out are not looked
        # at; without perspective Q is in the list's place 55 all the same,
        # and is not used.) S2 and T2 come before those, so that S, T and Q
        # are always the last three. Without texture, colour in perspective
        # has Q: always the last.
        texture = bool(self.mode & MODE_TEXTURE)
        places = ([P_Z] + ([P_R, P_G, P_B] if shade else []) + ([P_A] if self.with_alpha else [])
                  + ([P_U2, P_V2] if two_textures_on(self.mode) else [])
                  + ([P_U, P_V, P_Q] if texture else [P_Q] if self.persp_color else []))
        value = [p[at] | p[at + 1] << 16 for at in places]          # at the row's first pixel
        per_row = [p[at + 2] | p[at + 3] << 16 for at in places]
        per_px = [p[at + 4] | p[at + 5] << 16 for at in places]

        # Where pixels are drawn: the scissor rectangle, as far as it is on the surface.
        x_from, y_from = self.scissor_min & 0x7FF, self.scissor_min >> 16
        x_to, y_to = min(self.scissor_max & 0x7FF, self.dst_w), min(self.scissor_max >> 16, self.dst_h)

        for i in range(rows1 + rows2):
            if i == rows1:                                           # on to the second minor edge
                minor = P_MINOR2
                x_minor, e_minor = p[minor], p[minor + 2]
            row = signed16(y)
            if y_from <= row < y_to:
                if left:
                    first, count = signed16(x_major) - 1, signed16(x_major) - max(signed16(x_minor), 0)
                else:
                    first, count = signed16(x_major), min(signed16(x_minor), self.dst_w) - signed16(x_major)
                here = list(value)
                for k in range(count):
                    x = first - k if left else first + k
                    if x_from <= x < x_to:         # the others only move the interpolants along
                        self._pixel(x, row, here, shade, texture)
                    here = [(v - s if left else v + s) & M32 for v, s in zip(here, per_px)]
            y = (y + 1) & M16
            x_major, e_major, extra = edge_step(x_major, e_major, p[P_MAJOR + 1], p[P_MAJOR + 3], p[P_MAJOR + 4])
            x_minor, e_minor, _ = edge_step(x_minor, e_minor, p[minor + 1], p[minor + 3], p[minor + 4])
            value = [(v + r + (s if extra else 0)) & M32 for v, r, s in zip(value, per_row, per_px)]

    def _pixel(self, x, row, here, shade, texture):
        # The pixel's number on the surface: its memory address less the
        # surface's, and its place in the depth buffer.
        if self.mode & MODE_MORTON:
            at = place_in(surface_turns(self.dst_w, self.dst_h), x, row)
        else:
            at = row * self.dst_w + x
        self.counters[PIXELS] += 1
        depth = here[0] >> 16
        known = at < len(self.depth)
        if self.mode & MODE_DEPTH_TEST:
            # The depth compare function: a bit for less, for equal, for greater.
            func = self.depth_state >> DEPTH_FUNC_SHIFT
            if not known or not func >> (0 if depth < self.depth[at] else 1 if depth == self.depth[at] else 2) & 1:
                return
        self._visited(here, texture)
        # The vertices' colour and alpha: a part's whole number, or C / Q.
        part_of = (lambda v: perspective_colour(v, here[-1])) if self.persp_color else (lambda v: (v >> 16) & 0xFF)
        own_alpha = part_of(here[4]) if self.with_alpha else 255
        texel = None
        if texture:
            texel = self.texture_colour(here)
            if two_textures_on(self.mode):
                other = self.texture_colour(here, second=True)
                texel = two_as_one(texel, other, own_alpha, self.tex2_bits >> TEX2_COMBINE_SHIFT & 7)
        # The pixel's alpha, and the alpha test: the same three bits, for
        # the alpha against the reference value.
        alpha, ref = self.blend_state & 0xFF, self.alpha_state & 0xFF
        if not self.combine & COMBINE_NO_VTX_ALPHA:
            alpha = (alpha * (own_alpha + 1)) >> 8
        if texel and not self.combine & COMBINE_NO_TEX_ALPHA:
            alpha = (alpha * (texel[3] + 1)) >> 8
        if not self.alpha_state >> ALPHA_FUNC_SHIFT >> (0 if alpha < ref else 1 if alpha == ref else 2) & 1:
            return
        if self.mode & MODE_DEPTH_WRITE and known:
            self.depth[at] = depth
        if self.depth_state & DEPTH_ONLY:
            return
        parts = [part_of(v) for v in here[1:4]] if shade else expand565(self.color)
        if texel:
            parts = lit(texel, parts, self.combine)
        blend_mode = (self.blend_state >> BLEND_MODE_SHIFT) & 3 if self.blend_state & BLEND_ON else None
        if self.mode & MODE_FOG and blend_mode != BLEND_PREMULT:
            weight = fog_weight(self.fog_table, depth)
            parts = [c + (((f - c) * weight) >> 8) for c, f in zip(parts, expand565(self.fog_color))]
        addr = (self.dst_base + at) & MASK
        if self.blend_state & BLEND_ON:
            self.dst_reads.append(addr)
            there = expand565(self._mem_read(addr))
            weight = alpha + (alpha >> 7)
            if blend_mode == BLEND_ADDITIVE:
                parts = [min(255, d + ((c * weight) >> 8)) for c, d in zip(parts, there)]
            elif blend_mode == BLEND_MULTIPLY:
                parts = [(d * (c + (c >> 7))) >> 8 for c, d in zip(parts, there)]
            elif blend_mode == BLEND_PREMULT:
                parts = [min(255, c + d + ((-d * weight) >> 8)) for c, d in zip(parts, there)]
            else:
                parts = [d + (((c - d) * weight) >> 8) for c, d in zip(parts, there)]
        self.mem[addr] = to565(*parts, x, row, bool(self.mode & MODE_DITHER))
        self.counters[WRITTEN] += 1

    def _visited(self, here, texture):
        """A pixel has passed the depth test: for CachedRasterModel."""

    def last_level(self, second=False):
        """The last mip level that the texture (or with `second` the second
        one) is drawn from: 0 without mip levels, or else the one of one texel."""
        tex = self.tex2 if second else self.tex1
        return max(tex.nu, tex.nv) if self.mode & MODE_MIP and tex.levels else 0

    def level_from(self, second=False):
        """What a pixel's LOD is made from, as mip_lod() takes it: the
        triangle LOD and False, or the fixed level and True."""
        settings = self.tex_lod >> 16 if second else self.tex_lod
        if settings & LOD_FIXED:
            return signed12(settings) & M16, True
        return self.second_lod if second else self.params[P_LOD], False

    def two_levels(self, second=False):
        """Whether the texture has trilinear filtering: pixels take its
        colour from two mip levels."""
        on = self.tex2_bits & TEX2_TRILINEAR if second else self.mode & MODE_TRILINEAR
        return bool(on and self.mode & MODE_MIP and (self.tex2 if second else self.tex1).levels)

    def texture_points(self, here, second=False):
        """The texture coordinates that a pixel's colour is taken from, from
        its interpolants, each with its mip level as texel() takes it, in the
        order in which they are asked for: one, or with trilinear filtering
        the pixel's own level and the next. And how far the pixel is from the
        first towards the second, in sixteenths. `second`: in the second
        texture."""
        q = here[-1] if self.mode & MODE_PERSP else Q_ONE
        u, v = perspective(*(here[-5:-3] if second else here[-3:-1]), q)
        base, fixed = self.level_from(second)
        own, smaller, frac = mip_levels(q, base, self.last_level(second), fixed)
        if not self.two_levels(second):
            return [(u, v, own)], 0
        return [(u, v, own), (u, v, smaller)], frac

    def texture_colour(self, here, second=False):
        """A pixel's colour and alpha from the texture, or the second one."""
        points, frac = self.texture_points(here, second)
        colour = self.texel(*points[0], second)
        if len(points) == 2:
            other = self.texel(*points[1], second)
            colour = [own + (((smaller - own) * frac) >> 4) for own, smaller in zip(colour, other)]
        return colour

    def filtered(self, second=False):
        """Whether the texture (or with `second` the second one) has bilinear
        filtering."""
        return bool(self.tex2_bits & TEX2_FILTER if second else self.mode & MODE_FILTER)

    def texels_around(self, u, v, level=0, second=False):
        """The memory addresses of the texels that make the texture's colour
        at u, v (which count in sixteenths of a texel of level 0, as
        perspective() gives them) in the given level: upper left, upper right, lower left,
        lower right; and the fractions to weight them by. Without filtering
        only the upper left one counts, and the others are not given.
        `second`: of the second texture."""
        tex, filtered = self.tex2 if second else self.tex1, self.filtered(second)
        ku, kv = level_sides(tex.nu, tex.nv, level)     # the level is 1 << ku by 1 << kv texels
        across, down = (1 << ku) - 1, (1 << kv) - 1
        u, v = u >> level, v >> level              # in sixteenths of this level's texels (as long as
        fu = fv = 0                                # it still has more than one that way)
        if filtered:
            u, v = u - 8, v - 8                    # from the texels' corners to their centres
            fu, fv = u & 15, v & 15
        u0, v0 = u >> 4, v >> 4
        # Clamped: a whole number beyond either edge becomes the edge's, and
        # at the far edge that one itself too; the fraction becomes 0.
        if tex.clamp & TEX_CLAMP_U and not 0 <= u0 < across:
            u0, fu = (0 if u0 < 0 else across), 0
        if tex.clamp & TEX_CLAMP_V and not 0 <= v0 < down:
            v0, fv = (0 if v0 < 0 else down), 0
        u0, v0 = u0 & across, v0 & down
        u1, v1 = (u0 + 1) & across, (v0 + 1) & down
        around = ((v0, u0), (v0, u1), (v1, u0), (v1, u1)) if filtered else ((v0, u0),)
        return [(tex.base + texel_place(tex.nu, tex.nv, level, x, y)) & MASK for y, x in around], fu, fv

    def texel(self, u, v, level=0, second=False):
        """The texture's red, green, blue and alpha (8 bits each; 255 for a
        texture without alpha) at u, v, which count in sixteenths of a texel
        of level 0, taken from the given level; with `second` the second
        texture's."""
        where, fu, fv = self.texels_around(u, v, level, second)
        tex_format = (self.tex2 if second else self.tex1).format
        if len(where) == 1:
            return list(texel_parts(self._mem_read(where[0]), tex_format))
        t00, t01, t10, t11 = (texel_parts(self._mem_read(addr), tex_format) for addr in where)
        out = []
        for part in range(4):
            upper = t00[part] * 16 + (t01[part] - t00[part]) * fu     # sixteenths
            lower = t10[part] * 16 + (t11[part] - t10[part]) * fu
            out.append((upper * 16 + (lower - upper) * fv + 128) >> 8)
        return out


# ---- which blocks the hardware fetches -------------------------------------------
# What is drawn does not depend on the hardware's texture cache
# (rtl/rast/rast_cache.sv), but which words it reads from the memory, and
# when, does. This part plays the cache: it says which blocks are fetched,
# in order. The tests compare the hardware's reads with it, and it can count
# the fetches of a scene for a cache of another size or kind
# (sim/models/cache_study.py).
CACHE_SETS = 10          # the board's cache has 1 << CACHE_SETS places, one block in each


class BlockCache:
    """Which blocks a cache keeps: (1 << sets) places of `ways` blocks each;
    a block's place is its number's lowest bits. With more than one way, the
    block that goes is the one of its place that was used longest ago. (The
    hardware has one way.)

    While pixels have two textures it is split in two halves, one for each:
    a place's top bit then says which (`half`: 0 the texture's, 1 the second
    one's), and the block's number gives the bits below. What is kept is
    known by its whole number, so nothing has to go when the one way
    changes to the other."""

    def __init__(self, sets=CACHE_SETS, ways=1):
        self.sets, self.ways = sets, ways
        self.kept = {}           # place: its blocks, the one used last at the end

    def flush(self):
        self.kept = {}

    def place(self, block, half=None):
        if half is None:
            return block % (1 << self.sets)
        return half << (self.sets - 1) | block % (1 << (self.sets - 1))

    def use(self, block, half=None):
        """Use a block; True if it has to be fetched for that."""
        there = self.kept.setdefault(self.place(block, half), [])
        if block in there:
            there.remove(block)
            there.append(block)
            return False
        if len(there) == self.ways:
            del there[0]
        there.append(block)
        return True


class CachedRasterModel(RasterModel):
    """The model, and with it the blocks of TEX_BLOCK words that the
    hardware fetches. A pixel of a textured triangle asks for its texels if
    it passes the depth test (which comes first), whether the alpha test then lets it pass or not; the
    cache looks for them in the order of their addresses' lowest two bits.
    With a second texture it asks for that one's after its own."""

    def __init__(self, mem, depth_words=DEPTH_WORDS, tex_bits=TEX_BITS, sets=CACHE_SETS, ways=1, two_textures=True,
                 vertex_alpha=True, color_combine=True, texture_mix=True, perspective_color=True):
        super().__init__(mem, depth_words, tex_bits, two_textures, vertex_alpha, color_combine, texture_mix, perspective_color)
        self.cache_sets = sets
        self.cache = BlockCache(sets, ways)
        self.fetched = []        # numbers of the blocks fetched, in order
        self.since_flush = 0     # what TEX_FETCHES reads

    def write(self, addr, value):
        if addr == CTRL and value & CTRL_FLUSH_TEX:
            self.cache.flush()
            self.since_flush = 0
        super().write(addr, value)

    def read(self, addr):
        return self.since_flush if addr == TEX_FETCHES else super().read(addr)

    def _visited(self, here, texture):
        if texture:
            two = two_textures_on(self.mode)
            for point in self.texture_points(here)[0]:
                self.looked_up(self._blocks(self.texels_around(*point)[0]), 0 if two else None)
            for point in self.texture_points(here, second=True)[0] if two else ():
                self.looked_up(self._blocks(self.texels_around(*point, second=True)[0]), 1)

    @staticmethod
    def _blocks(where):
        return [addr // TEX_BLOCK for addr in sorted(set(where), key=lambda addr: addr & 3)]

    def looked_up(self, blocks, half=None):
        """The blocks of a pixel's one visit to the texture unit, in the order
        the cache looks for them. `half`: with two textures, whose visit it
        is (0 the texture's, 1 the second one's)."""
        for block in blocks:
            if self.cache.use(block, half):
                self.fetched.append(block)
                self.since_flush += 1
                self.counters[FETCHED] += 1

    def reads(self):
        """The memory reads that the fetches are."""
        return [block * TEX_BLOCK + n for block in self.fetched for n in range(TEX_BLOCK)]
