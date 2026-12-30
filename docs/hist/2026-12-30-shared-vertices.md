# Shared vertices: one way from a draw call to the FPGA

*2026-12-30, the evening of the day the design was settled (`../draw-calls.md`, order of work 2 to 4). On the model and the RTL; on the board later that night, see `../draw-calls.md`, "On the board".*

## What was built

`mesh.py` (polygons, weld, optimize), `Raster.send_batch`, and a new way through `gpu.py` and `gpu_pass.py`. A knot of 12,000 triangles went from 24.3 ms a frame to 19.1, a terrain from 14.0 to 11.1, the heaviest view of the Quake level from 27.5 to 24.6. The PC takes less than half the time it took for the general workloads (but for the terrain in random order: a quarter more), and a fifth to a quarter less for the Quake level,
since the vertex stage works on vertices and not on the corners of triangles.

## What came up

- **The upper end of 1/w.** Primitive assembly moves a triangle's three values of 1/w left until the largest is at least 2**30, so any common shift of a batch falls out. All but one: at exactly 2**31 it does not move them, and the triangle looks different from one whose largest is 2**30. The old library put
  every nearest vertex there. Now a value is rounded to 20 bits first, and then the batch's largest is kept below 2**31.
- **One function cuts twice.** The design had two: cutting a mesh into meshlets, and packing what is left of them into batches. Both are "as many polygons in a row as have 256 different vertices together". The trick that makes it fast in numpy: write each corner's position to its vertex's place, backwards, and what stays there is the
  first use.
- **A strip is not given up for a cut triangle.** A convex polygon can be a strip too, if it goes to and fro between its sides: 0, 1, n-1, 2, n-2 ...
- **A register that depended on the view.** If all vertices sent had one colour, it went into a register instead. Which vertices were sent depends on what is culled. So the same box was drawn in two ways, a step of colour apart. It was found by comparing the words sent of old and new, not the pictures.

## What looked like a fault and was none

- **Terrain and shuffled were one picture and are not any more.** Coordinates of a texture are moved by whole textures to stay near 0, for each meshlet, and the meshlets are others. On a texture of pure noise, moving a triangle by any number of whole textures changes 30% of its pixels, by up to 6 steps, as much for 16 texels as for 512. It is how the FPGA
  rounds to a sixteenth of a texel, and it was so before; only that before, each triangle was moved by itself.
- **The knot has no texture and still changed, by 15 pixels.** Its colours are in perspective, so it has a 1/w as well.

## Deliberate faults

40 in the new code. 35 were found by the tests as first written. The other five each asked for a case that was missing: a strip that crosses from one meshlet to the next within a batch, draws with and without indices in one pass, a bias by slope on triangles with common vertices, a vertex exactly at the eye, and draws that
share nothing before ones that do.

## Still to do

`walk.py` and the demos give polygons and old topologies; they are ported next, and what they use goes. Then the board.

## For a write-up

"Your index buffer is lying to you": a `draw_indexed` that looked up its indices and shared nothing, and what it takes to share: a vertex must not know its neighbours.
