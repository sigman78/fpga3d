"""The start screen, as rtl/video/start_screen.sv writes it into the framebuffer after a reset.

    python sim/models/start_screen.py [FILE.png]      the picture as a file, each pixel doubled as on the monitor

On black: a dotted line of single pixels along the four sides; in the middle the
project's name in letters of 8 by 8 cells, each cell 4 by 4 pixels, from white at the top to a
light blue; under it a bar in seven slanted sections, one a letter, in the colours that a ZX
Spectrum has, each in four steps from dark to bright.
"""

import sys

WIDTH, HEIGHT = 320, 240
NAME = "vgafpga"
LEFT, TOP = 48, 96                 # the upper left corner of the first letter's 32 x 32 pixels
BAR, BAR_HEIGHT = 136, 8           # the bar's first row, and how many it has
LETTERS = {
    "v": ("........", "........", ".##..##.", ".##..##.", ".##..##.", "..####..", "...##...", "........"),
    "g": ("........", "........", "..#####.", ".##..##.", ".##..##.", "..#####.", ".....##.", "..####.."),
    "a": ("........", "........", "..####..", ".....##.", "..#####.", ".##..##.", "..#####.", "........"),
    "f": ("........", "...####.", "..##....", ".######.", "..##....", "..##....", "..##....", "........"),
    "p": ("........", "........", ".#####..", ".##..##.", ".##..##.", ".#####..", ".##.....", ".##....."),
}
# The sections' colours as the Spectrum numbers them: 1 is blue, 2 red, 4 green, and 7 is white.
SECTIONS = (2, 6, 4, 5, 1, 3, 7)
DOTS = (15, 31, 15)


def pixel(x, y):
    """Red (0 to 31), green (0 to 63) and blue (0 to 31) of a pixel of the framebuffer."""
    # The dots begin in all four corners, so they are mirrored in the middle.
    from_side, from_top = min(x, WIDTH - 1 - x), min(y, HEIGHT - 1 - y)
    if (from_side == 0 and from_top % 2 == 0) or (from_top == 0 and from_side % 2 == 0):
        return DOTS
    if 0 <= x - LEFT < 32 * len(NAME) and 0 <= y - TOP < 32:
        letter, at = divmod(x - LEFT, 32)
        if LETTERS[NAME[letter]][(y - TOP) // 4][at // 4] == "#":
            darker = (y - TOP) // 2
            return 31 - darker, 63 - darker, 31
    along = x - LEFT + (y - BAR) - 3                  # slanted: a row further down is a pixel further left
    if 0 <= y - BAR < BAR_HEIGHT and 0 <= along < 32 * len(SECTIONS):
        colour, level = SECTIONS[along // 32], 13 + 6 * (along % 32 // 8)
        return (colour >> 1 & 1) * level, (colour >> 2 & 1) * (2 * level + level // 16), (colour & 1) * level
    return 0, 0, 0


def words():
    """The picture as it is in the memory: RGB565, line after line."""
    return [red << 11 | green << 5 | blue for red, green, blue in (pixel(x, y) for y in range(HEIGHT) for x in range(WIDTH))]


def main():
    from PIL import Image

    wide = [(red << 3 | red >> 2, green << 2 | green >> 4, blue << 3 | blue >> 2) for red, green, blue in
            (pixel(x, y) for y in range(HEIGHT) for x in range(WIDTH))]
    picture = Image.new("RGB", (WIDTH, HEIGHT))
    picture.putdata(wide)
    picture.resize((2 * WIDTH, 2 * HEIGHT), Image.NEAREST).save(sys.argv[1] if len(sys.argv) > 1 else "start-screen.png", optimize=True)


if __name__ == "__main__":
    main()
