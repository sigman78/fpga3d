# The rasteriser

How a triangle becomes pixels in the FPGA, `rtl/rast/rasteriser.sv`: which pixels it has, their depth, and the pipeline that they go through. What comes before is in [triangle-setup.md](triangle-setup.md): from three
vertices to the parameter list, a short list of 16-bit numbers that is all the drawing goes by. What the pipeline works out is in [texturing.md](texturing.md) and [colour-and-alpha.md](colour-and-alpha.md).

Setup does what needs a division for each triangle. What happens here for each row and each pixel is additions, and one division a pixel for textures. Setup goes on while the triangle before is drawn.

![Inside the rasteriser](diagrams/raster.svg)

## Triangles and pixels

**What a triangle is to the hardware.** One long edge, from the top vertex to the bottom one,
and on its other side two short edges, one after the other. Row by row, the pixels between the
long edge and the short edge of the moment are drawn, walking away from the long edge: to the
right if it is the left edge, to the left if it is the right one. The parameter list has the
first row, the number of rows along each short edge, the three edges, and then the attributes that
are interpolated across the triangle, each as: the value at the first pixel, what is added per row, what is added per pixel.
Starting every row at the same edge is what makes one set of numbers do for the whole triangle:
along one straight edge the value changes by the same amount every row.

**Which pixels.** Those whose centre is inside the triangle. A centre exactly on an edge counts
for a left edge or a horizontal top edge and not otherwise, so two triangles that share an edge
never draw a pixel twice and never leave one out. Vertex positions are rounded
to sixteenths of a pixel once, and from there on nothing is rounded: an edge's position is a whole
pixel plus a remainder in units of 1/d pixel, and a step adds a whole number and n/d
(`rtl/rast/rast_edge.sv`, proven in `formal/rast_edge_check.sv`). The tests check the result against edge
equations in exact arithmetic for every pixel, and draw sheets of triangles in which every pixel of
the surface must be written exactly once (`sim/cocotb/test_raster_model.py`).

So which pixels a triangle has is laid down to the last bit, and the values in them to a tolerance, as in graphics hardware in general.

**Depth.** 16 bits per pixel in block RAM, one word for each framebuffer pixel
(`rtl/rast/rast_depth.sv`): 75 block RAMs of 1024 words. Clearing writes the same address of all
75 at once, so it takes 1024 clocks, not 76,800. Across a triangle the depth is a plane: the PC derives it from 1/z, which
changes evenly across the screen, so a constant gradient is exact for perspective too. Depth test and depth write are two mode bits; `RAST_DEPTH` has the compare function
(less, equal, greater, a bit each), the clear value, and "depth only", for a pass that lays down depths first.

**Scissor rectangle.** Triangles draw only inside a rectangle of the surface (`RAST_SCISSOR_MIN`, `RAST_SCISSOR_MAX`). It costs nothing in the pipeline: the walk over a triangle's rows steps over
rows and pixels that are off the surface anyway. The depth clear and the 2D unit take no notice of it.

## Inside the engine

`rtl/rast/rast_engine.sv`. Per row, four clocks of preparation, in which the edges
step on. Then one pixel per clock goes to the **depth test**: ask the depth buffer (three clocks), compare. What does not pass ends there: a hidden pixel costs one clock, no
texel and no memory access. What passes goes into a FIFO of 16 pixels with its interpolants, and from that into a pipeline of 43 stages,
once for each visit to the texture unit:

| Stages | |
| --- | --- |
| 0 to 20 | divide for u and v, and choose the mip level; beside it, the vertices' colour |
| 21 to 24 | split u and v into texel numbers and fractions; the queue in which pixels wait for the cache |
| 25 to 29 | where the four texels are in the memory; ask the cache |
| 30 to 33 | widen the texels to 8 bits a part, bilinear filter, trilinear mix |
| 34 to 36 | combine two textures |
| 37 to 39 | combine with the vertices' colour, and the alphas |
| 40, 41 | alpha test, fog |
| 42 | write the depth, and hand the pixel to `rast_blend.sv`, which blends, dithers, cuts to 16 bits and writes |

- **The stages cannot wait,** so the engine counts the pixels between the start of the pipeline and the exit of the FIFO behind it, and starts no other while that count
  equals the FIFO's size (64: more than the pipeline is long, or it would stop with the FIFO empty). The walk goes on meanwhile until the FIFO behind the depth test is full: hidden pixels and the
  preparation of rows cost nothing while pixels in front of them take two clocks or more.
- **The depth is read early and written late,** which is allowed because no two pixels of one place are ever in the engine together.
- **What a pixel has from the start and needs again after the division** (depth, address, dithering number: 41 bits) waits in a small memory, `rtl/common/delay_line.sv`: written in every clock, read at
  the place written so many clocks ago. Only the bit "there is a pixel" goes from stage to stage.
- **A pixel without a texture** goes the same way and asks the cache for nothing. One without perspective divides by a power of two.

**When a texel is not in the cache**, the pixels behind it must wait, and they must stay in
order (two triangles' pixels at the same place must be written in the order they were drawn).
There is one place in the pipeline where pixels can wait: a queue between the division and the
cache (`rtl/rast/rast_queue.sv`). It gives a pixel out to the cache but keeps it until the
cache has answered; if the answer is "not here", the pixel and the few behind it that are
already on their way are dropped from the stages, the cache fetches the block, and the queue
gives the same pixels again, from the one that missed. Nothing overtakes anything, so nothing
has to be put back in order afterwards. Meanwhile the walk and the division go on and fill the
queue (it has room for the same 64 pixels), and the pixels drawn before the miss wait in the
FIFO: the fetch has the memory to itself for its 64 reads, and the writes then leave in one go.

**Blending** reads what is in the memory, in batches: up to 56 pixels are read, then all are written, because the SDRAM loses clocks at every change between the two. The memory's answers carry no
name and two units read, this one and the texture cache, so `rasteriser.sv` never lets both have reads on the way.

**The next triangle** is set up while this one is drawn. The engine takes a copy of what it needs
of the parameter list when it starts, and from then on the list belongs to the next triangle. That one,
once set up, waits in the list until everything of this one is in the memory. And while it is set up or waits, primitive
assembly makes the words of the one after it, in the other half of the small memories that setup reads them from.
So three triangles can be on their way. The render state never changes under a triangle, since a write to it waits for all three, and nothing of it has to be kept twice.

**Counters.** Six registers count triangles, pixels that the walk sent off, pixels written, blocks of texture fetched, clocks busy, and of those the clocks spent waiting for the
cache. `Raster.stats()` reads them. The first four are exact and the reference model has them too, so the tests compare them.
