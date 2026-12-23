"""cocotb test for the whole system: rtl/vgafpga_core.sv driven over its
serial line, with the SDRAM model behind the pin registers (sim/cocotb/tb_core.sv).

The test is the PC. It checks that the register blocks answer at their
addresses, that memory accesses work through the extra register stages of the
board's pins, and that the memory self-test passes on a good memory, reports a
broken data line correctly, and keeps the PC's own accesses waiting meanwhile.
It also plays the monitor: with a picture in the SDRAM it compares whole lines
of the video output with the memory contents, while the PC and the self-test
use the memory at the same time. And it draws with the 2D accelerator through
the PC-side library, and compares memory and screen with the reference model.
Every test ends by checking that the SDRAM model saw no rule broken.
"""

import random
from pathlib import Path

import cocotb
import cocotb.utils
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, RisingEdge, Timer
from cocotb_tools.runner import get_runner

from serial_pc import SerialPc
from test_blit_model import Memory  # also puts the model and gfx on the path
import blit_model
import gfx
import raster
import raster_model

ROOT = Path(__file__).resolve().parents[2]

CLK_HZ = 100_000_000
CLK_NS = 10
PIX_NS = 40
BIT_NS = 333      # 3 Mbaud, as on the board
H_ACTIVE, V_ACTIVE = 640, 480
FB_W, FB_H = 320, 240

ID, SCRATCH, BUTTONS, FRAMES = 0x0000, 0x0004, 0x000C, 0x0010
STATUS = 0x0014   # [0]: a byte from the PC was lost
MEM_ADDR, MEM_DATA, MEM_STATUS = 0x0100, 0x0104, 0x0108
BIST_CTRL, BIST_END, BIST_SEED, BIST_ERRORS, BIST_ADDR, BIST_DATA = (
    0x0200, 0x0204, 0x0208, 0x020C, 0x0210, 0x0214)
FB_CTRL, FB_BASE, FB_STATUS, FB_SIZE = 0x0300, 0x0304, 0x0308, 0x030C
ID_VALUE = 0x5647_0001
RUNNING, FINISHED, FAILED = 1, 2, 4


def lfsr_next(v):
    """One step of the self-test's sequence, as in rtl/mem/mem_bist.sv."""
    return (v >> 1) ^ (0xB400 if v & 1 else 0)


def sequence(seed, count):
    out, v = [], seed
    for _ in range(count):
        out.append(v)
        v = lfsr_next(v)
    return out


async def start(dut):
    cocotb.start_soon(Clock(dut.clk, CLK_NS, unit="ns").start())
    cocotb.start_soon(Clock(dut.clk_pix, PIX_NS, unit="ns").start())
    dut.rst.value = 1
    dut.rst_pix.value = 1
    dut.buttons.value = 0
    dut.fault_stuck0.value = 0
    pc = SerialPc(dut.uart_rxd, dut.uart_txd, BIT_NS)
    pc.start_receiver()
    await ClockCycles(dut.clk_pix, 3)
    await FallingEdge(dut.clk)
    dut.rst.value = 0
    dut.rst_pix.value = 0
    await Timer(3, unit="ns")  # serial bits at an odd phase to the clock

    # The SDRAM takes 200 us to start up.
    for _ in range(10):
        if await pc.read(MEM_STATUS) & 1:
            break
    else:
        raise AssertionError("memory never became ready")
    return pc


async def mem_write(pc, addr, words):
    await pc.write(MEM_ADDR, addr)
    for w in words:
        await pc.write(MEM_DATA, w)


async def mem_read(pc, addr, count):
    await pc.write(MEM_ADDR, addr)
    return [await pc.read(MEM_DATA) for _ in range(count)]


async def run_bist(pc, end, seed):
    """Run the self-test and return its final BIST_CTRL value."""
    await pc.write(BIST_END, end)
    await pc.write(BIST_SEED, seed)
    await pc.write(BIST_CTRL, 1)
    seen_running = False
    for _ in range(200):
        ctrl = await pc.read(BIST_CTRL)
        if ctrl & RUNNING:
            seen_running = True
            assert not ctrl & FINISHED
        else:
            assert ctrl & FINISHED
            assert seen_running, "the run was over before the first look"
            return ctrl
    raise AssertionError("self-test never finished")


def no_model_errors(dut):
    assert int(dut.model_errors.value) == 0, "the SDRAM model saw a rule broken"


@cocotb.test()
async def registers_answer(dut):
    pc = await start(dut)
    assert await pc.read(ID) == ID_VALUE
    await pc.write(SCRATCH, 0x1234ABCD)
    assert await pc.read(SCRATCH) == 0x1234ABCD
    assert await pc.read(0x0500) == 0  # nothing there

    dut.buttons.value = 0b0100101
    assert await pc.read(BUTTONS) == 0b0100101

    # The frame counter counts the vsync pulses of the video output, which
    # come from the pixel clock. Two of them are 16.7 ms apart.
    before = await pc.read(FRAMES)
    await RisingEdge(dut.video_vsync)
    await RisingEdge(dut.video_vsync)
    await Timer(100, unit="us")
    assert await pc.read(FRAMES) == before + 2

    # Framebuffer registers after reset: off, at address 0, nothing late.
    assert await pc.read(FB_CTRL) == 0
    assert await pc.read(FB_BASE) == 0
    assert await pc.read(FB_STATUS) == 0
    assert await pc.read(FB_SIZE) == (FB_H << 16) | FB_W

    # Self-test registers before any run.
    assert await pc.read(BIST_CTRL) == 0
    assert await pc.read(BIST_END) == 1 << 24
    assert await pc.read(BIST_SEED) == 0xACE1
    no_model_errors(dut)


@cocotb.test()
async def memory_through_pin_registers(dut):
    pc = await start(dut)
    cells = {0x000000: 0x1111, 0x000001: 0x2222, 0x0001FF: 0x3333, 0x000200: 0x4444,
             0x3FFFFF: 0x5555, 0x400000: 0x6666, 0xFFFFFF: 0xA5C3, 0xABCDEF: 0x0F1E}
    for addr, value in cells.items():
        await mem_write(pc, addr, [value])
    for addr, value in cells.items():
        assert await mem_read(pc, addr, 1) == [value], f"address {addr:#08x}"

    block = [(0x9E37 * (i + 1)) & 0xFFFF for i in range(12)]
    await mem_write(pc, 0x123450, block)
    assert await mem_read(pc, 0x123450, len(block)) == block
    no_model_errors(dut)


@cocotb.test()
async def memory_in_blocks(dut):
    """Block commands on the memory data register: one memory word per value."""
    pc = await start(dut)
    block = [(0x6C8F * (i + 3)) & 0xFFFF for i in range(40)]
    await pc.write(MEM_ADDR, 0x0FFFF0)  # crosses a row boundary
    await pc.write_block(MEM_DATA, block)
    assert await pc.read(MEM_ADDR) == 0x0FFFF0 + len(block)

    await pc.write(MEM_ADDR, 0x0FFFF0)
    assert await pc.read_block(MEM_DATA, len(block)) == block
    # Word by word gives the same, and the blocks touched nothing around them.
    assert await mem_read(pc, 0x0FFFF0 + 7, 2) == block[7:9]
    await mem_write(pc, 0x0FFFF0 - 1, [0x1234])
    await mem_write(pc, 0x0FFFF0 + len(block), [0x5678])
    await pc.write(MEM_ADDR, 0x0FFFF0 - 1)
    assert await pc.read_block(MEM_DATA, len(block) + 2) == [0x1234] + block + [0x5678]
    no_model_errors(dut)


@cocotb.test()
async def self_test_passes(dut):
    pc = await start(dut)
    end, seed = 12000, 0xBEEF   # about 0.25 ms: long enough to be seen running
    ctrl = await run_bist(pc, end, seed)
    assert ctrl == FINISHED
    assert await pc.read(BIST_ERRORS) == 0

    # The memory now holds the sequence, and nothing beyond its end was touched.
    want = sequence(seed, end)
    assert await mem_read(pc, 0, 6) == want[:6]
    assert await mem_read(pc, end - 3, 3) == want[-3:]
    await mem_write(pc, end, [0x7777])
    ctrl = await run_bist(pc, end, 0x0001)
    assert ctrl == FINISHED
    assert await mem_read(pc, end, 1) == [0x7777]
    assert await mem_read(pc, end - 1, 1) == [sequence(0x0001, end)[-1]]
    no_model_errors(dut)


@cocotb.test()
async def self_test_finds_a_broken_data_line(dut):
    pc = await start(dut)
    end, seed, line = 12000, 0xACE1, 5
    dut.fault_stuck0.value = 1 << line
    ctrl = await run_bist(pc, end, seed)
    assert ctrl == FINISHED | FAILED

    want = sequence(seed, end)
    wrong = [i for i, v in enumerate(want) if v & (1 << line)]
    assert await pc.read(BIST_ERRORS) == len(wrong)
    assert await pc.read(BIST_ADDR) == wrong[0]
    expected = want[wrong[0]]
    assert await pc.read(BIST_DATA) == (expected << 16) | (expected & ~(1 << line))

    # Repaired, the next run is clean and the old report is gone.
    dut.fault_stuck0.value = 0
    ctrl = await run_bist(pc, end, seed)
    assert ctrl == FINISHED
    assert await pc.read(BIST_ERRORS) == 0
    no_model_errors(dut)


@cocotb.test()
async def pc_access_waits_for_self_test(dut):
    pc = await start(dut)
    end = 96000  # about 2 ms: 96000 words written and read at a little over a clock each
    await pc.write(BIST_END, end)
    await pc.write(BIST_CTRL, 1)

    # Settings cannot be changed and a second start is ignored during a run.
    await pc.write(BIST_END, 5)
    await pc.write(BIST_CTRL, 1)

    # A memory access from the PC is held until the run is over, then done.
    # The commands sent behind it wait in the host port's FIFO, so the answer
    # to the next read comes about 2 ms later instead of at once.
    await mem_write(pc, end + 100, [0xC0DE])
    sent_at = cocotb.utils.get_sim_time("ns")
    assert await pc.read(BIST_CTRL, timeout_us=4000) == FINISHED
    waited_ns = cocotb.utils.get_sim_time("ns") - sent_at
    assert 1_000_000 < waited_ns < 2_500_000, f"waited {waited_ns} ns"
    assert await pc.read(BIST_ERRORS) == 0
    assert await pc.read(BIST_END) == end
    assert await mem_read(pc, end + 100, 1) == [0xC0DE]
    assert await mem_read(pc, end - 1, 1) == [sequence(0xACE1, end)[-1]]
    no_model_errors(dut)


def rgb565_to_888(word):
    r5, g6, b5 = word >> 11, (word >> 5) & 0x3F, word & 0x1F
    return (r5 << 3) | (r5 >> 2), (g6 << 2) | (g6 >> 4), (b5 << 3) | (b5 >> 2)


async def capture_lines(dut, lines, wait_for_vsync=True):
    """Play the monitor for one frame: return {display line: [640 x (r, g, b)]}
    for the display lines asked for, starting at the next top of picture.
    With wait_for_vsync=False the caller has seen this frame's vsync already."""
    if wait_for_vsync:
        await RisingEdge(dut.video_vsync)
    got = {}
    for line in range(max(lines) + 1):
        await RisingEdge(dut.video_de)
        if line in lines:
            pixels = []
            for _ in range(H_ACTIVE):
                await FallingEdge(dut.clk_pix)
                assert int(dut.video_de.value) == 1
                pixels.append((int(dut.video_r.value), int(dut.video_g.value), int(dut.video_b.value)))
            await FallingEdge(dut.clk_pix)
            assert int(dut.video_de.value) == 0, "line longer than 640 pixels"
            got[line] = pixels
    return got


@cocotb.test()
async def framebuffer_on_screen(dut):
    pc = await start(dut)

    # A picture without sending 76800 words down the serial line: the
    # self-test's sequence, which it leaves behind in the memory.
    base, seed = 0x000400, 0x5EED
    assert await run_bist(pc, base + FB_W * FB_H, seed) == FINISHED
    words = sequence(seed, base + FB_W * FB_H)

    def picture_line(display_line, at=base):
        row = at + (display_line // 2) * FB_W
        return [rgb565_to_888(words[row + x // 2]) for x in range(H_ACTIVE)]

    # Off: the test pattern, whose outline is white.
    lines = [0, 1, 2, 3, 240, 241, 477, 478, 479]
    off = await capture_lines(dut, [0, 5])
    assert off[0] == [(255, 255, 255)] * H_ACTIVE
    assert off[5][0] == (255, 255, 255) and off[5][-1] == (255, 255, 255)
    assert len(set(off[5])) == 8, "eight colour bars"

    await pc.write(FB_BASE, base)
    await pc.write(FB_CTRL, 1)
    await RisingEdge(dut.video_vsync)   # let a whole frame start with it on
    got = await capture_lines(dut, lines)
    for line in lines:
        assert got[line] == picture_line(line), f"display line {line}"

    # The PC uses the memory while the picture is shown.
    await mem_write(pc, 0x200000, [0x1357, 0x2468])
    assert await mem_read(pc, 0x200000, 2) == [0x1357, 0x2468]

    # So does the self-test, for a whole frame: started right after a vsync,
    # a run with the same seed over 880,000 words (18 ms; it writes the same
    # values over the picture again) is still going when the last line is
    # shown; its writing pass covers the upper part of the picture and its
    # reading pass the lower part. Display and self-test each get their own
    # answers: the picture is right and the self-test finds no error.
    await pc.write(BIST_END, 880_000)
    await RisingEdge(dut.video_vsync)
    await pc.write(BIST_CTRL, 1)
    got = await capture_lines(dut, lines, wait_for_vsync=False)
    assert await pc.read(BIST_CTRL) == RUNNING, "the self-test should outlast the frame"
    for line in lines:
        assert got[line] == picture_line(line), f"display line {line}, self-test running"
    for _ in range(2000):
        if await pc.read(BIST_CTRL) != RUNNING:
            break
    assert await pc.read(BIST_CTRL) == FINISHED
    assert await pc.read(BIST_ERRORS) == 0

    # A new base shows a different part of the memory from the next frame on.
    shifted = base - 3 * FB_W - 7
    await pc.write(FB_BASE, shifted)
    await RisingEdge(dut.video_vsync)
    got = await capture_lines(dut, [8, 9, 479])
    for line in [8, 9, 479]:
        assert got[line] == picture_line(line, shifted), f"display line {line}, moved"

    assert await pc.read(FB_STATUS) == 0, "a line arrived too late"
    no_model_errors(dut)


class DrawLink:
    """What sw/host/gfx.py and raster.py draw through in this test: register
    writes go to the reference models at once, and are kept to be sent down
    the serial line. `units` are (first register address, model) pairs."""

    def __init__(self, *units):
        self.units = units
        self.unsent = []

    def _model(self, addr, value):
        for first, model in self.units:
            if first <= addr < first + 0x100:
                model.write(addr - first, value)

    def write(self, addr, value):
        self.unsent.append((addr, value))
        self._model(addr, value)

    def write_block(self, addr, values):
        self.unsent.append((addr, list(values)))
        for value in values:
            self._model(addr, value)

    def read(self, addr):
        """The library reads to wait for the drawing: wait there in send() too."""
        self.unsent.append((addr, None))
        return 0

    async def send(self, pc):
        for addr, value in self.unsent:
            if value is None:
                await pc.read(addr, timeout_us=3000)
            elif isinstance(value, list):
                await pc.write_block(addr, value)
            else:
                await pc.write(addr, value)
        self.unsent.clear()


@cocotb.test()
async def accelerator_draws(dut):
    pc = await start(dut)
    mem = Memory()
    link = DrawLink((gfx.BLT, blit_model.BlitModel(mem)))
    g = gfx.Gfx(link)                      # the 320x240 framebuffer at address 0
    await pc.write(FB_CTRL, 1)

    # A clear takes about 0.8 ms, a dozen times longer than it takes the PC to
    # ask for the last pixel. The answer waits for the clear.
    g.clear(0x1234)
    await link.send(pc)
    await pc.write(MEM_ADDR, FB_W * FB_H - 1)
    assert await pc.read(MEM_DATA, timeout_us=2000) == 0x1234
    assert await pc.read(gfx.BLT_CTRL) == 0

    # A 3x2 sprite written by the PC and copied right away, once with its key
    # colour left out and once hanging over the corner of the screen.
    KEY, sprite_at = 0xF81F, 0x020000
    sprite = [0x1111, KEY, 0x3333, KEY, 0x5555, 0x6666]
    for i, word in enumerate(sprite):
        mem[sprite_at + i] = word
    await mem_write(pc, sprite_at, sprite)
    g.source(sprite_at, 3)
    g.copy(0, 0, 3, 2, 10, 5, key=KEY)
    g.copy(0, 0, 3, 2, -1, -1)
    # An outline around the screen, a filled rectangle, and a copy of it that
    # overlaps it.
    g.box(0, 0, FB_W, FB_H, 0xFFE0)
    g.fill(100, 50, 60, 40, 0x07FF)
    g.fill(110, 55, 5, 5, 0xF800)
    g.source(0, FB_W)
    g.copy(100, 50, 60, 40, 130, 60)
    g.wait()
    await link.send(pc)

    # The memory, read back at once.
    for x, y, count in [(0, 0, 16), (8, 5, 8), (8, 6, 8), (96, 60, 100), (300, 239, 20), (316, 120, 8)]:
        at = y * FB_W + x
        await pc.write(MEM_ADDR, at)
        assert await pc.read_block(MEM_DATA, count) == [mem[at + i] for i in range(count)], f"row {y} from {x}"

    # The screen.
    lines = [0, 1, 11, 12, 120, 121, 199, 479]
    got = await capture_lines(dut, lines)
    for line in lines:
        row = (line // 2) * FB_W
        assert got[line] == [rgb565_to_888(mem[row + x // 2]) for x in range(H_ACTIVE)], f"display line {line}"

    assert await pc.read(FB_STATUS) == 0, "a line arrived too late"
    no_model_errors(dut)


@cocotb.test()
async def triangles_and_rectangles(dut):
    """Both drawing units on the framebuffer. Twice a command for one unit is
    sent while the other unit is still drawing: it must wait, or the picture
    comes out in the wrong order.

    This test bench's input buffer holds 64 bytes, a sixteenth of the
    board's, and a triangle is 55 bytes as edge parameters and gradients, as
    the first two are sent. So the test waits for the drawing (sync) after
    most commands, where on the board the library would send a few hundred
    triangles first."""
    pc = await start(dut)
    mem = Memory()
    link = DrawLink((gfx.BLT, blit_model.BlitModel(mem)), (raster.RAST, raster_model.RasterModel(mem)))
    g, r = gfx.Gfx(link), raster.Raster(link, fmt="pc_setup")
    await pc.write(FB_CTRL, 1)
    r.clear_depth()
    r.sync()

    g.clear(0x0010)
    g.sync()

    # A triangle whose parameter list is cut in two by a command for the 2D
    # accelerator: a copy of the upper half of the screen onto the lower half
    # (0.8 ms), which works its way up from the bottom row. The second part
    # of the list arrives half way through the copy and must wait, word by
    # word: taken then, the triangle would be drawn at once, in between the
    # copy's own accesses, and the copy would go over it when it gets there.
    words = raster.triangle_words((40 * 16, 125 * 16, 100), (280 * 16, 125 * 16, 100), (160 * 16, 165 * 16, 100))
    link.write(raster.RAST_COLOR, 0xF81F)
    link.write_block(raster.RAST_PARAM, words[:5])
    g.copy(0, 0, FB_W, FB_H // 2, 0, FB_H // 2)
    link.write_block(raster.RAST_PARAM, words[5:])
    r.sync()

    r.triangle((-20, 0, 3000), (200, 0, 3000), (30, 150, 3000), color=0xF800)
    r.sync()

    # From here on a triangle is sent as its three vertices, and the
    # rasteriser does the triangle setup (rtl/rast/rast_edge_setup.sv,
    # rtl/rast/rast_attr_setup.sv).
    r.send_as("unindexed")

    # A second triangle through the first: nearer at its right end, further
    # away at its left.
    r.triangle((10, 40, 6000), (310, 20, 500), (250, 230, 500), color=0x07E0)
    r.sync()

    # A triangle behind (in depth) both, which shows only where
    # none of them is.
    r.triangle((0, 239.5, 60000), (320, 100, 60000), (320, 240, 60000), color=0x001F)
    r.sync()

    # A rectangle; over it a triangle that takes 0.1 ms and reaches the
    # rectangle's rows last; and the same rectangle again, which is a single
    # register write that arrives while the triangle is being drawn. Drawn
    # then, the triangle's last rows would go over it.
    g.fill(160, 170, 50, 25, 0xFFFF)
    r.depth(test=False, write=False)
    r.triangle((150, 50, 0), (150, 200, 0), (300, 200, 0), color=0x8410)
    g.fill(160, 170, 50, 25, 0xFFFF)
    g.sync()

    # A triangle with a colour per vertex, dithered.
    r.dither()
    r.triangle((200, 5, 10), (315, 5, 10), (315, 60, 10), colors=[(255, 0, 0), (0, 255, 0), (0, 0, 255)])
    r.dither(False)
    r.sync()

    # A texture: 16 x 16 words put into the memory beyond the framebuffer
    # (in the order the rasteriser wants them), and drawn enlarged and
    # filtered, lit by a colour per vertex. The rasteriser fetches the
    # texture's four blocks of 64 words when the first pixels need them.
    # (As edge parameters and gradients each triangle was 89 bytes, more
    # than this test bench's input buffer of 64 holds; as vertices with
    # their attributes it is 59. Each still finds the rasteriser idle, so
    # that its words are taken as they come.)
    await link.send(pc)
    rng = random.Random(11)
    texture_at = 0x030000
    texels = raster.texture_words([rng.getrandbits(16) for _ in range(256)], 16, levels=False)
    await mem_write(pc, texture_at, texels)
    for i, word in enumerate(texels):
        mem[texture_at + i] = word
    r.textures_changed()
    r.texture(texture_at, 16, filter=True)
    r.sync()
    # The rectangle's four vertices are written into the rasteriser's vertex
    # buffer once, and its two triangles are drawn by their indices, as a
    # fan (rtl/rast/rast_prim_assembly.sv; docs/vertex-buffer.md).
    lights = [(255, 255, 255), (255, 128, 0), (255, 255, 255), (0, 128, 255)]
    r.load_vertices(254, [(262, 182, 5), (318, 182, 5), (318, 234, 5), (262, 234, 5)],          # indices 254, 255, 0, 1
           colors=lights, uvs=[(0, 0), (16, 0), (16, 16), (0, 16)])
    r.sync()
    assert r.draw_indexed([254, 255, 0, 1], "fan") == 2
    r.sync()

    await link.send(pc)
    assert r.triangles == 7

    # A large triangle whose last row has pixel (100, 237), and a read of
    # that pixel sent right behind it: the read waits for the drawing.
    r.triangle((2, 30, 0), (2, 238, 0), (150, 238, 0), color=0x2104)
    await link.send(pc)
    await pc.write(MEM_ADDR, 237 * FB_W + 100)
    assert await pc.read(MEM_DATA, timeout_us=3000) == 0x2104

    # The memory, read back at once.
    for x, y, count in [(0, 0, 64), (0, 30, 320), (0, 45, 320), (0, 120, 320), (0, 125, 320), (0, 126, 320), (0, 150, 320),
                        (140, 180, 120), (250, 200, 70), (0, 236, 320)]:
        at = y * FB_W + x
        await pc.write(MEM_ADDR, at)
        got, want = await pc.read_block(MEM_DATA, count), [mem[at + i] for i in range(count)]
        wrong = [(x + i, hex(a), hex(b)) for i, (a, b) in enumerate(zip(got, want)) if a != b]
        assert not wrong, f"row {y}: {len(wrong)} pixels differ; (x, hardware, model): {wrong[:6]}"
    colours = {mem[at] for at in range(FB_W * FB_H)}
    assert colours >= {0x0010, 0xF81F, 0xF800, 0x07E0, 0xFFFF, 0x001F, 0x8410, 0x2104}   # every one shows somewhere
    assert len(colours) > 300                                                            # and the shaded triangle's
    assert mem[180 * FB_W + 185] == 0xFFFF and mem[180 * FB_W + 215] == 0x8410   # the rectangle, over the triangle

    # The screen.
    lines = [0, 1, 90, 91, 240, 241, 360, 361, 479]
    got = await capture_lines(dut, lines)
    for line in lines:
        row = (line // 2) * FB_W
        assert got[line] == [rgb565_to_888(mem[row + x // 2]) for x in range(H_ACTIVE)], f"display line {line}"

    # The rasteriser's own registers answer, not a neighbour's.
    await pc.write_block(raster.RAST_PARAM, [0, 0, 0])
    assert await pc.read(raster.RAST_PARAM) == 3
    await pc.write(raster.RAST_CTRL, 0)
    assert await pc.read(raster.RAST_PARAM) == 0
    # (The library writes mode bit 12 too, which is not kept.)
    assert await pc.read(raster.RAST_MODE) == raster.MODE_FILTER | raster_model.MODE_SETUP
    assert await pc.read(raster.RAST_COLOR) == 0x2104
    assert await pc.read(raster.RAST_PRIM) == raster.PRIMS["fan"] and await pc.read(raster.RAST_VTX_ADDR) == 2
    assert await pc.read(raster.RAST_TEX_BASE) == texture_at and await pc.read(raster.RAST_TEX_SIZE) == 0x44
    assert await pc.read(raster.RAST_TEX_FETCHES) == 4
    assert await pc.read(raster.RAST_CTRL) == 0
    assert await pc.read(STATUS) == 0, "bytes were lost: the PC sent faster than the drawing went"
    assert await pc.read(FB_STATUS) == 0, "a line arrived too late"
    no_model_errors(dut)


def test_core():
    build_dir = ROOT / "build" / "cocotb" / "core"
    rtl = ROOT / "rtl"
    runner = get_runner("verilator")
    runner.build(
        sources=[
            ROOT / "sim" / "cocotb" / "tb_core.sv",
            ROOT / "sim" / "models" / "sdram_model.sv",
            rtl / "vgafpga_core.sv",
            rtl / "host" / "host_uart.sv",
            rtl / "host" / "host_bridge.sv",
            rtl / "host" / "sys_regs.sv",
            rtl / "uart" / "uart_rx.sv",
            rtl / "uart" / "uart_tx.sv",
            rtl / "common" / "fifo_sync.sv",
            rtl / "common" / "pipe_reg.sv",
            rtl / "common" / "promise.sv",
            rtl / "common" / "delay_line.sv",
            rtl / "common" / "sync_ff.sv",
            rtl / "common" / "cdc_event.sv",
            rtl / "common" / "ram_dual_clock.sv",
            rtl / "mem" / "mem_regs.sv",
            rtl / "mem" / "mem_bist.sv",
            rtl / "mem" / "mem_arbiter.sv",
            rtl / "mem" / "sdram_ctrl.sv",
            rtl / "mem" / "mem_same_row.sv",
            rtl / "video" / "video_timing.sv",
            rtl / "video" / "test_pattern.sv",
            rtl / "video" / "fb_regs.sv",
            rtl / "video" / "fb_scanout.sv",
            rtl / "video" / "fb_display.sv",
            rtl / "video" / "fb_fetch.sv",
            rtl / "blit" / "blitter.sv",
            rtl / "blit" / "blit_regs.sv",
            rtl / "blit" / "blit_engine.sv",
            rtl / "blit" / "blit_clip.sv",
            rtl / "rast" / "rasteriser.sv",
            rtl / "rast" / "rast_regs.sv",
            rtl / "rast" / "rast_edge_setup.sv",
            rtl / "rast" / "rast_attr_setup.sv",
            rtl / "rast" / "rast_attr_recip.sv",
            rtl / "rast" / "rast_triangle_lod.sv",
            rtl / "rast" / "rast_prim_assembly.sv",
            rtl / "common" / "div_serial.sv",
            rtl / "rast" / "rast_engine.sv",
            rtl / "rast" / "rast_edge.sv",
            rtl / "rast" / "rast_attr.sv",
            rtl / "rast" / "rast_persp.sv",
            rtl / "rast" / "rast_persp_color.sv",
            rtl / "rast" / "rast_fog.sv",
            rtl / "rast" / "rast_blend.sv",
            rtl / "rast" / "rast_recip.sv",
            rtl / "rast" / "rast_cache.sv",
            rtl / "rast" / "rast_queue.sv",
            rtl / "rast" / "rast_texram.sv",
            rtl / "rast" / "rast_depth.sv",
        ],
        hdl_toplevel="tb_core",
        build_args=["-Wall"],
        build_dir=build_dir,
        always=True,
        timescale=("1ns", "1ps"),
    )
    runner.test(
        hdl_toplevel="tb_core",
        test_module="test_core",
        build_dir=build_dir,
        test_dir=build_dir,
    )
