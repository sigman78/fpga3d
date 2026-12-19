"""cocotb test for the framebuffer scan-out (rtl/video/fb_scanout.sv and the
modules inside it), in the tiny video mode of sim/cocotb/tb_fb.sv: 40x12
visible pixels, a 20x6 framebuffer.

The test runs the two clocks with no fixed relation (the pixel clock period is
varied, so its edges slide past the system clock's), plays the memory, and
records every visible pixel that comes out. Whole frames are then compared
with the picture the memory contents should give.
"""

from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge
from cocotb_tools.runner import get_runner

ROOT = Path(__file__).resolve().parents[2]

H_ACTIVE, H_TOTAL = 40, 48
V_ACTIVE, V_TOTAL = 12, 17
FB_W, FB_H = H_ACTIVE // 2, V_ACTIVE // 2


def memory_word(addr):
    """Contents of the test's memory: a different word at every address."""
    return ((addr * 0x9E37 + 0x1234) ^ (addr >> 5)) & 0xFFFF


def rgb565_to_888(word):
    r5, g6, b5 = word >> 11, (word >> 5) & 0x3F, word & 0x1F
    return (r5 << 3) | (r5 >> 2), (g6 << 2) | (g6 >> 4), (b5 << 3) | (b5 >> 2)


def framebuffer_picture(base):
    """The frame on screen for a framebuffer at `base`: every pixel doubled."""
    return [[rgb565_to_888(memory_word(base + (y // 2) * FB_W + x // 2)) for x in range(H_ACTIVE)]
            for y in range(V_ACTIVE)]


def alternative_picture():
    return [[(x, y, x ^ 0xFF) for x in range(H_ACTIVE)] for y in range(V_ACTIVE)]


class Bench:
    def __init__(self, dut, pix_period_ns=40, access_clocks=8):
        self.dut = dut
        self.pix_period_ns = pix_period_ns
        self.access_clocks = access_clocks  # system clocks the memory takes per read
        self.reads = []      # addresses read, in order
        self.frames = []     # completed frames: [y][x] = (r, g, b)
        self.overruns = 0
        self.errors = []

    async def start(self, show, base):
        dut = self.dut
        cocotb.start_soon(Clock(dut.clk_sys, 10, unit="ns").start())
        cocotb.start_soon(Clock(dut.clk_pix, self.pix_period_ns, unit="ns").start())
        dut.rst_sys.value = 1
        dut.rst_pix.value = 1
        dut.show.value = show
        dut.base.value = base
        dut.req_ready.value = 0
        dut.rsp_valid.value = 0
        dut.rsp_rdata.value = 0
        await ClockCycles(dut.clk_pix, 3)
        await FallingEdge(dut.clk_sys)
        dut.rst_sys.value = 0
        await FallingEdge(dut.clk_pix)
        dut.rst_pix.value = 0
        cocotb.start_soon(self._memory())
        cocotb.start_soon(self._watch_overrun())
        cocotb.start_soon(self._capture())

    async def _memory(self):
        """The memory as the scan-out sees it behind the arbiter: a request is
        taken while the one before is still being worked on (one can wait),
        and answers come in order, access_clocks apart. Data is random except
        in the clock of an answer.

        Inputs are set at falling edges for the rising edge that follows:
        req_valid seen here together with the req_ready set here means that
        edge takes the request."""
        dut = self.dut
        pending, countdown = [], 0   # addresses taken and not yet answered, oldest first
        while True:
            await FallingEdge(dut.clk_sys)
            dut.rsp_valid.value = 0
            dut.rsp_rdata.value = 0xDEAD
            if pending:
                countdown -= 1
                if countdown == 0:
                    dut.rsp_valid.value = 1
                    dut.rsp_rdata.value = memory_word(pending.pop(0))
                    countdown = self.access_clocks
            ready = len(pending) < 2
            dut.req_ready.value = int(ready)
            if ready and int(dut.req_valid.value):
                addr = int(dut.req_addr.value)
                self.reads.append(addr)
                if not pending:
                    countdown = self.access_clocks
                pending.append(addr)

    async def _watch_overrun(self):
        dut = self.dut
        while True:
            await FallingEdge(dut.clk_sys)
            self.overruns += int(dut.overrun.value)

    async def _capture(self):
        """Record the picture. Outputs are one pixel clock later than x, y, de."""
        dut = self.dut
        frame = [[None] * H_ACTIVE for _ in range(V_ACTIVE)]
        prev = None
        while True:
            await FallingEdge(dut.clk_pix)
            if prev is not None:
                x, y, de, hsync, vsync = prev
                if (int(dut.de_out.value), int(dut.hsync_out.value), int(dut.vsync_out.value)) != (de, hsync, vsync):
                    self.errors.append(f"de/sync not delayed by one clock at x={x} y={y}")
                rgb = (int(dut.r.value), int(dut.g.value), int(dut.b.value))
                if de:
                    frame[y][x] = rgb
                    if (x, y) == (H_ACTIVE - 1, V_ACTIVE - 1):
                        self.frames.append(frame)
                        frame = [[None] * H_ACTIVE for _ in range(V_ACTIVE)]
                elif rgb != (0, 0, 0):
                    self.errors.append(f"colour outside the picture at x={x} y={y}")
            prev = (int(dut.x.value), int(dut.y.value), int(dut.de.value),
                    int(dut.hsync.value), int(dut.vsync.value))

    async def frames_done(self, count):
        """Wait until `count` more frames are complete; return them."""
        first = len(self.frames)
        while len(self.frames) < first + count:
            await ClockCycles(self.dut.clk_pix, H_TOTAL)
        return self.frames[first : first + count]

    async def wait_for_line(self, line):
        dut = self.dut
        while True:
            await FallingEdge(dut.clk_pix)
            if int(dut.y.value) == line and int(dut.x.value) == 3:
                return


def first_difference(got, want):
    for y in range(V_ACTIVE):
        for x in range(H_ACTIVE):
            if got[y][x] != want[y][x]:
                return f"x={x} y={y}: got {got[y][x]}, want {want[y][x]}"
    return None


@cocotb.test()
async def off_shows_the_alternative_and_reads_nothing(dut):
    bench = Bench(dut)
    await bench.start(show=0, base=0x1000)
    await bench.frames_done(1)   # the frame cut short by reset
    for frame in await bench.frames_done(2):
        assert first_difference(frame, alternative_picture()) is None
    assert bench.reads == []
    assert bench.errors == [] and bench.overruns == 0


@cocotb.test()
@cocotb.parametrize(pix_period_ns=[40, 41, 37], access_clocks=[3, 8, 15])
async def shows_the_framebuffer(dut, pix_period_ns, access_clocks):
    bench = Bench(dut, pix_period_ns, access_clocks)
    base = 0x012340
    await bench.start(show=1, base=base)
    await bench.frames_done(2)   # reset, then the first whole frame
    bench.reads.clear()
    want = framebuffer_picture(base)
    for frame in await bench.frames_done(4):
        assert (diff := first_difference(frame, want)) is None, diff
    assert bench.errors == [] and bench.overruns == 0

    # Every line was read once per frame, each word once, in order.
    one_frame = [base + i for i in range(FB_W * FB_H)]
    reads = bench.reads
    start = reads.index(base)
    whole_frames = (len(reads) - start) // len(one_frame)
    assert whole_frames >= 3
    assert reads[start : start + whole_frames * len(one_frame)] == one_frame * whole_frames


@cocotb.test()
@cocotb.parametrize(pix_period_ns=[40, 43])
async def base_changes_between_frames(dut, pix_period_ns):
    """A new base written in the middle of a frame shows from the next frame
    on: the frame in progress is finished from the old one."""
    bench = Bench(dut, pix_period_ns)
    bases = [0x000100, 0x7FFFF0, 0x000180, 0xFFFF00, 0x000100]
    await bench.start(show=1, base=bases[0])
    await bench.frames_done(2)
    for n, (old, new) in enumerate(zip(bases, bases[1:])):
        await bench.wait_for_line(2 + 3 * n)   # a different point of the frame each time
        dut.base.value = new
        in_progress, following = await bench.frames_done(2)
        assert (diff := first_difference(in_progress, framebuffer_picture(old))) is None, diff
        assert (diff := first_difference(following, framebuffer_picture(new))) is None, diff
    assert bench.errors == [] and bench.overruns == 0


@cocotb.test()
async def slow_memory_is_reported_and_picture_recovers(dut):
    bench = Bench(dut, access_clocks=30)   # 20 reads take 600 clocks; two lines are 384
    base = 0x0400
    await bench.start(show=1, base=base)
    await bench.frames_done(3)
    assert bench.overruns > 0
    assert bench.errors == []

    bench.access_clocks = 8
    await bench.frames_done(2)
    before = bench.overruns
    for frame in await bench.frames_done(2):
        assert (diff := first_difference(frame, framebuffer_picture(base))) is None, diff
    assert bench.overruns == before


@cocotb.test()
async def switching_off_and_on(dut):
    bench = Bench(dut)
    base = 0x2000
    await bench.start(show=1, base=base)
    await bench.frames_done(2)

    await bench.wait_for_line(7)
    dut.show.value = 0
    await bench.frames_done(1)                 # the frame in which it was switched
    bench.reads.clear()
    for frame in await bench.frames_done(2):
        assert first_difference(frame, alternative_picture()) is None
    assert bench.reads == []

    await bench.wait_for_line(4)
    dut.show.value = 1
    await bench.frames_done(2)                 # the first whole frame may start from stale lines
    for frame in await bench.frames_done(2):
        assert (diff := first_difference(frame, framebuffer_picture(base))) is None, diff
    assert bench.errors == [] and bench.overruns == 0


def test_fb_scanout():
    build_dir = ROOT / "build" / "cocotb" / "fb_scanout"
    rtl = ROOT / "rtl"
    runner = get_runner("verilator")
    runner.build(
        sources=[
            ROOT / "sim" / "cocotb" / "tb_fb.sv",
            rtl / "video" / "video_timing.sv",
            rtl / "video" / "fb_scanout.sv",
            rtl / "video" / "fb_display.sv",
            rtl / "video" / "fb_fetch.sv",
            rtl / "common" / "cdc_event.sv",
            rtl / "common" / "ram_dual_clock.sv",
            rtl / "common" / "sync_ff.sv",
        ],
        hdl_toplevel="tb_fb",
        build_args=["-Wall"],
        build_dir=build_dir,
        always=True,
    )
    runner.test(
        hdl_toplevel="tb_fb",
        test_module="test_fb_scanout",
        build_dir=build_dir,
        test_dir=build_dir,
    )
