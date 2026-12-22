# A hook for nextpnr (--pre-place): where the block RAMs of the two large
# memories go.
#
# The depth buffer is 75 block RAMs and the texture cache's words are 64, of
# the chip's 208. Each memory reads through groups of four RAMs
# (rtl/rast/rast_depth.sv, rtl/rast/rast_texram.sv): the choice among a
# group's four is made before the first register, so that only a quarter of
# the wires go far. That only works if a group's four RAMs stand side by
# side, and the placer does not put them so by itself (left alone, a group's
# RAMs were 51 tiles apart in the middle case, and no seed met the clock).
#
# The ECP5-85 has four rows of 52 RAM sites, at y = 22, 46, 70 and 82. Here
# a group takes four sites next to each other in a row; the cache's groups
# fill the two upper rows from the right, the depth buffer's the two lower
# ones. Every other RAM (seventeen small ones: FIFOs, the vertex buffer, line
# buffers) is left to the placer, and sites are left free for them where the
# logic is: KEEP_FREE at the right end of each row, and one after every
# FREE_EVERY groups along it. Each of those RAMs has a register to reach in
# the clock its word comes out, and has to stand near it. With every site at
# the logic's end taken, no seed met the clock; with four free there only,
# one seed in sixteen put the UART's FIFO too far; and giving that FIFO two
# of the four made the blender's FIFO the one that was too far, in six.
#
# The RAMs are found by their names in the design. If the names change and
# none is found for one of the memories, the run is stopped here: a design
# placed without its RAMs in groups does not meet the clock, and says so only
# after ten minutes.
import os
import re
import sys

rows = {}
for bel in ctx.getBels():
    if ctx.getBelType(bel) == "DP16KD":
        loc = ctx.getBelLocation(bel)
        rows.setdefault(loc.y, []).append((loc.x, bel))
ys = sorted(rows)
for y in ys:
    rows[y] = [bel for _x, bel in sorted(rows[y], reverse=True)]    # from the right

groups = {"cache": {}, "depth": {}}
for name, cell in ctx.cells:
    if cell.type != "DP16KD":
        continue
    m = re.search(r"u_depth\.g_bank\[(\d+)\]", name)
    if m:
        bank = int(m.group(1))
        groups["depth"].setdefault(bank // 4, []).append((bank, cell))
        continue
    m = re.search(r"u_cache\.g_quarter\[(\d+)\]\.u_words\.g_block\[(\d+)\]", name)
    if m:
        quarter, block = int(m.group(1)), int(m.group(2))
        groups["cache"].setdefault(quarter * 64 + block // 4, []).append((block, cell))

KEEP_FREE = 4      # sites left free at the right end of each row
FREE_EVERY = 2     # and one more after every so many groups along the row
placed = 0
for what, pair in (("cache", ys[:2]), ("depth", ys[2:])):
    for at, key in enumerate(sorted(groups[what])):
        row = rows[pair[at % 2]]
        nth = at // 2                              # the group's number in its row
        first = KEEP_FREE + 4 * nth + nth // FREE_EVERY
        for k, (_number, cell) in enumerate(sorted(groups[what][key], key=lambda e: e[0])):
            cell.setAttr("BEL", row[first + k])
            placed += 1

print(f"ram_floorplan: {placed} block RAMs given their sites "
      f"({len(groups['cache'])} groups of the cache, {len(groups['depth'])} of the depth buffer)")
for what in groups:
    if not groups[what]:
        print(f"ram_floorplan: no block RAMs of the {what} found by name; "
              "see the patterns in scripts/ram_floorplan.py", file=sys.stderr)
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(1)
