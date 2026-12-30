"""PC side of the host ports: read and write the design's registers over USB
serial, or over the FT232H link (docs/ft232h-link.md), some 45 times as fast.

As a library:

    from hostlink import HostLink, SCRATCH
    with HostLink() as link:
        link.write(SCRATCH, 0x12345678)
        print(hex(link.read(SCRATCH)))
    with HostLink(link="ft245") as link:     # over the FT232H
        ...

From the shell (after `source scripts/env.sh`):

    python sw/host/hostlink.py info
    python sw/host/hostlink.py read 0x0004
    python sw/host/hostlink.py write 0x0008 0x1ff
    python sw/host/hostlink.py test
    python sw/host/hostlink.py memtest
    python sw/host/hostlink.py bist
    python sw/host/hostlink.py fb pattern        # a test picture in the framebuffer
    python sw/host/hostlink.py fb image cat.png  # any picture Pillow can open
    python sw/host/hostlink.py fb scroll         # move the picture with FB_BASE
    python sw/host/hostlink.py fb off            # the built-in test pattern, which needs no memory
    python sw/host/hostlink.py --link ft245 test # any of them over the FT232H

Drawing with the 2D accelerator is in sw/host/gfx.py, on top of this.

The wire format is in rtl/host/host_bridge.sv and the register tables in
rtl/host/sys_regs.sv, rtl/mem/mem_regs.sv, rtl/mem/mem_bist.sv and
rtl/video/fb_regs.sv; the addresses below must stay in step with those tables.
"""

import argparse
import collections
import random
import shutil
import struct
import subprocess
import sys
import time
import types

import serial

import ft232h

ID = 0x0000
SCRATCH = 0x0004
LED = 0x0008
BUTTONS = 0x000C
FRAMES = 0x0010
STATUS = 0x0014
LINKS = 0x0018       # bit 0: the design has the FT232H link
FT_TAKEN = 0x001C    # bytes that came over it since reset, and
FT_GIVEN = 0x0020    #   bytes that went back, modulo 2^32

MEM_ADDR = 0x0100
MEM_DATA = 0x0104
MEM_STATUS = 0x0108
MEM_WORDS = 1 << 24  # 16-bit words in the SDRAM

BIST_CTRL = 0x0200
BIST_END = 0x0204
BIST_SEED = 0x0208
BIST_ERRORS = 0x020C
BIST_ADDR = 0x0210
BIST_DATA = 0x0214
BIST_RUNNING, BIST_FINISHED, BIST_FAILED = 1, 2, 4

FB_CTRL = 0x0300
FB_BASE = 0x0304
FB_STATUS = 0x0308
FB_SIZE = 0x030C

ID_VALUE = 0x5647_0001
BUTTON_NAMES = ["PWR", "FIRE1", "FIRE2", "UP", "DOWN", "LEFT", "RIGHT"]

# The bridge abandons a half-received command after 100 ms of silence.
QUIET_S = 0.15

# The serial line: 3 Mbaud is the most the board's USB chip does. The FPGA
# counts 28 of its 83.33 MHz clocks for a bit, which makes 2.976 Mbaud, near
# enough (its receiver takes 6 % slow to 4 % fast). The bitstream has the rate
# built in (UART_BAUD in the Makefile); both ends must agree.
BAUD = 3_000_000

# Over the serial line the FPGA cannot tell the PC to wait. What it has not got to yet (a write to
# one of the drawing units waits for the drawing before it, for as long as
# that takes) is kept in a FIFO of this many bytes, and a byte that finds it
# full is lost. But the FIFO cannot hold more than has been sent since the
# last reply came back: a reply means that the FPGA has taken everything
# before it. So the link never has more than UNANSWERED_MAX bytes out without
# one, and asks for one when it would (HostLink._send). No guess of how long
# anything takes is needed.
# (Over the FT232H it can: a write there waits until there is room, and none
# of this is needed.)
FIFO_BYTES = 4096
UNANSWERED_MAX = FIFO_BYTES - 96

# Reads sent without waiting for replies pile up in the FPGA's FIFO at about
# one byte per read. One batch of this many fits in it whole.
READ_BATCH = 256
# Most values in one block command, and in one block read. A read of this many
# takes a ninth of a second to arrive, well inside the serial timeout.
BLOCK_MAX = 65536
BLOCK_READ_MAX = 16384


LINK_NAMES = ("uart", "ft245")


class HostLinkError(Exception):
    pass


class LinkWasReset(HostLinkError):
    """The FT232H had hung and was reset. The link works again, but what was on
    its way is lost, and nobody knows how much that is: commands sent since
    the last read may or may not have been carried out. Start again from a
    known state (HostLink.mem_write and mem_read do so by themselves where
    they can)."""


def ask_for_the_board(port):
    """The one board is shared with other projects: `fpga-lease` (~/.local/bin,
    `fpga-lease --help`) knows who has it. HostLinkError if somebody else does;
    if nobody has, it is taken for five minutes. Where there is no such
    command, or no real port, nobody is asked."""
    if str(port).startswith(("/dev/tty", "/dev/serial", "ftdi:")) and shutil.which("fpga-lease"):
        answer = subprocess.run(["fpga-lease", "guard"], capture_output=True, text=True)
        if answer.returncode:
            raise HostLinkError(answer.stderr.strip() or "fpga-lease guard failed")


class HostLink:
    """`link`: which of the two ways to the board, "uart" (`port`, `baud`) or
    "ft245". They reach the same registers with the same commands."""

    takes_arrays = True     # write_block's values may be a numpy array of 16-bit words: it goes out as it is

    def __init__(self, port="/dev/ttyUSB0", baud=BAUD, link="uart"):
        assert link in LINK_NAMES, link
        self.kind = link
        self._waits = link == "ft245"     # a write waits while the FPGA is busy: no counting of unanswered bytes
        ask_for_the_board(ft232h.URL if self._waits else port)
        self.ser = self._open_ft245() if self._waits else serial.Serial(port, baud, timeout=1.0)
        self.sent = 0        # bytes sent so far,
        self._answered = 0   #   and when the last reply had come back
        self.catch_ups = 0   # times the link has had to stop and ask
        self.resets = 0      # times the FT232H hung and was reset
        self._asked = collections.deque()     # reads whose replies nobody has fetched yet: see ask()
        self._midway = False # a read or a write was cut short: see _send
        try:
            # Without this the USB serial chip holds replies back for up to
            # 16 ms waiting for more bytes to send in the same USB packet.
            self.ser.set_low_latency_mode(True)
            self.low_latency = True
        except (AttributeError, OSError, ValueError):
            self.low_latency = False
        self.sync()
        if self._waits:
            try:
                self._usb(self.ser.wake)
                self.read(LINKS)
            except LinkWasReset:
                pass        # found hung, and well again
            except HostLinkError as error:
                self.ser.close()
                raise HostLinkError(f"nobody answers on the FT232H link ({error}): is a design with the link on the board (make prog), "
                                    "and the breakout on J1? Over the serial line, `hostlink.py info` says whether the design has it") from error

    @staticmethod
    def _open_ft245():
        try:
            return ft232h.Ft232hPort()
        except Exception as error:  # noqa: BLE001 (pyftdi's, pyusb's: not there, not allowed, no answer)
            raise HostLinkError(f"cannot open the FT232H: {error} (docs/ft232h-link.md, step 1)") from error

    def __enter__(self):
        return self

    def __exit__(self, kind, *_more):
        try:
            # Closing the FT232H stops its clock, and what is still in it would
            # be lost: wait for a reply first, which comes after everything
            # else has been taken. (Not after an error: that one matters.)
            if self._waits and kind is None and self.sent != self._answered:
                self.read(ID)
        finally:
            self.ser.close()

    def _usb(self, call, *args):
        """A call to the port. If the FT232H turns out to have hung, it is reset
        and the link is in step again when LinkWasReset is raised."""
        try:
            return call(*args)
        except ft232h.NotTaken as error:
            raise HostLinkError(f"the FPGA does not take what is sent: {error}") from error
        except ft232h.Hung as error:
            try:
                self.ser.reset()
                self._drain()       # (the bridge is waiting for a command now, and ignores a zero there)
                self.ser.wake()
            except Exception as again:  # noqa: BLE001
                raise HostLinkError(f"the FT232H hung ({error}) and a USB reset did not bring it back: {again}") from again
            self._answered, self._midway = self.sent, False
            self._asked.clear()
            self.resets += 1
            raise LinkWasReset(f"the FT232H hung ({error}) and has been reset; what was on its way is lost") from error

    def flush(self):
        """Send what was written now. For before a pause: over the FT232H,
        short writes are gathered until something is read."""
        self._midway = True
        self._usb(self.ser.flush)
        self._midway = False

    def sync(self):
        """Get in step with the bridge: wait until nothing has arrived for
        longer than its timeout, and discard what did arrive. Returns the
        number of bytes discarded."""
        discarded = self._usb(self._drain)
        self._midway = False
        self._asked.clear()
        return discarded

    def _drain(self):
        discarded = 0
        self.ser.timeout = QUIET_S
        while chunk := self.ser.read(4096):
            discarded += len(chunk)
        self.ser.timeout = 1.0
        return discarded

    def write(self, addr, value):
        self.write_many([(addr, value)])

    def _send(self, data):
        """Send whole commands. If that would make more bytes without a
        reply than the FPGA can hold, ask for a reply first and wait for it.
        (One command longer than that goes out whole all the same: such are
        blocks of memory words, which the FPGA takes as fast as they come.)

        A read or a write that did not finish (Ctrl-C while waiting for a
        reply, or a reply that came short) leaves the two ends out of step:
        the reply is still on its way, and the next read would get it in
        place of its own. So the link notes that it is midway, and gets in
        step again here before it sends anything more."""
        if self._midway:
            self.sync()
        if not self._waits and self.sent - self._answered + len(data) > UNANSWERED_MAX:
            self.catch_ups += 1
            self._put(_read_cmd(ID))
            if len(self._get(4)) != 4:
                raise HostLinkError("no reply: the FPGA is not taking what was sent")
            self._answered = self.sent
        self._put(data)

    def _put(self, data):
        self._midway = True
        self.sent += len(data)
        self._usb(self.ser.write, data)
        self._midway = False

    def _get(self, count):
        """Up to `count` bytes of reply; fewer if they do not come in time."""
        while self._asked:
            self._fetch()
        return self._receive(count)

    def _receive(self, count):
        self._midway = True
        reply = self._usb(self.ser.read, count)
        self._midway = len(reply) != count
        return reply

    def write_many(self, pairs):
        commands = [_write_cmd(addr, value) for addr, value in pairs]
        per_send = UNANSWERED_MAX // 7
        for i in range(0, len(commands), per_send):
            self._send(b"".join(commands[i : i + per_send]))

    def ask(self, addrs):
        """Read registers without waiting: the reads are sent, at most READ_BATCH of them, and answered when the FPGA has done everything before
        them. Returns a function that waits for the values and gives them, a list. Meanwhile one can send, and read: that fetches these first."""
        if not 0 < len(addrs) <= READ_BATCH:
            raise ValueError(f"1 to {READ_BATCH} registers at once")
        self._send(b"".join(_read_cmd(addr) for addr in addrs))
        self.flush()
        asked = types.SimpleNamespace(count=len(addrs), sent=self.sent, values=None)
        self._asked.append(asked)

        def values():
            while asked.values is None:
                if not any(other is asked for other in self._asked):
                    raise HostLinkError("the reply was lost: the link had to get in step again")
                self._fetch()
            return asked.values
        return values

    def _fetch(self):
        """The replies to the oldest ask()."""
        asked = self._asked.popleft()
        reply = self._receive(4 * asked.count)
        if len(reply) != 4 * asked.count:
            raise HostLinkError(f"expected {4 * asked.count} reply bytes, got {len(reply)}")
        self._answered = asked.sent
        asked.values = [int.from_bytes(reply[at:at + 4], "little") for at in range(0, len(reply), 4)]

    def read(self, addr):
        return self.read_many([addr])[0]

    def read_many(self, addrs):
        values = []
        for i in range(0, len(addrs), READ_BATCH):
            batch = addrs[i : i + READ_BATCH]
            self._send(b"".join(_read_cmd(addr) for addr in batch))
            reply = self._get(4 * len(batch))
            if len(reply) != 4 * len(batch):
                raise HostLinkError(f"expected {4 * len(batch)} reply bytes, got {len(reply)}")
            self._answered = self.sent
            values += [int.from_bytes(reply[j : j + 4], "little") for j in range(0, len(reply), 4)]
        return values


    def write_block(self, addr, values):
        """Write each of the 16-bit values to the same register, in order: for
        registers that step on every access, such as MEM_DATA. Two bytes per
        value on the wire instead of seven. (A flat numpy array of them goes many times as fast.)"""
        for i in range(0, len(values), BLOCK_MAX):
            chunk = values[i : i + BLOCK_MAX]
            words = chunk.astype("<u2").tobytes() if hasattr(chunk, "astype") else struct.pack(f"<{len(chunk)}H", *chunk)
            self._send(struct.pack("<BHH", 0x77, addr, len(chunk) - 1) + words)

    def read_block(self, addr, count):
        """Read the same register count times; returns the low 16 bits of each."""
        values = []
        while len(values) < count:
            n = min(count - len(values), BLOCK_READ_MAX)
            self._send(struct.pack("<BHH", 0x72, addr, n - 1))
            reply = self._get(2 * n)
            if len(reply) != 2 * n:
                raise HostLinkError(f"expected {2 * n} reply bytes, got {len(reply)}")
            self._answered = self.sent
            values += struct.unpack(f"<{n}H", reply)
        return values

    def mem_write(self, addr, words):
        """Write 16-bit words to the SDRAM, starting at word address addr."""
        def write():
            self.write(MEM_ADDR, addr)
            self.write_block(MEM_DATA, words)
        self._again_after_reset(write)

    def mem_read(self, addr, count):
        """Read count 16-bit words from the SDRAM, starting at word address addr."""
        def read():
            self.write(MEM_ADDR, addr)
            return self.read_block(MEM_DATA, count)
        return self._again_after_reset(read)

    def _again_after_reset(self, action):
        """Do `action`, which can be done twice, and once more if the FT232H
        hung in it. Only if a reply had shown before it that everything
        earlier was done: else that may be what was lost, and the caller
        has to know."""
        nothing_before = self.sent == self._answered
        try:
            return action()
        except LinkWasReset:
            if not nothing_before:
                raise
            return action()


    def fb_size(self):
        """(width, height) of the framebuffer in pixels."""
        size = self.read(FB_SIZE)
        return size & 0xFFFF, size >> 16

    def fb_load(self, image, base=0):
        """Write a Pillow image into the SDRAM at word address `base`, one
        RGB565 word per pixel, line after line. Returns the seconds it took."""
        pixels = image.convert("RGB").tobytes()
        words = [((pixels[i] >> 3) << 11) | ((pixels[i + 1] >> 2) << 5) | (pixels[i + 2] >> 3)
                 for i in range(0, len(pixels), 3)]
        started = time.perf_counter()
        self.mem_write(base, words)
        self.read(ID)  # the reply comes once everything before it has been done
        return time.perf_counter() - started

    def fb_show(self, base=0, on=True):
        """Show the framebuffer at `base` (from the next frame), or the test pattern."""
        self.write(FB_BASE, base)
        self.write(FB_CTRL, int(on))

    def bist(self, words=MEM_WORDS, seed=0xACE1, timeout=30.0):
        """Run the in-FPGA memory self-test over the first `words` words.
        Returns (errors, seconds, first) where `first` is None or the first
        wrong word as (address, expected, read)."""
        self.write(BIST_END, words)
        self.write(BIST_SEED, seed)
        started = time.monotonic()
        self.write(BIST_CTRL, 1)
        while True:
            ctrl = self.read(BIST_CTRL)
            if not ctrl & BIST_RUNNING:
                break
            if time.monotonic() - started > timeout:
                raise HostLinkError(f"self-test still running after {timeout:.0f} s")
            time.sleep(0.02)
        seconds = time.monotonic() - started
        if not ctrl & BIST_FINISHED:
            raise HostLinkError("self-test did not start")
        errors, addr, data = self.read_many([BIST_ERRORS, BIST_ADDR, BIST_DATA])
        first = (addr, data >> 16, data & 0xFFFF) if errors else None
        return errors, seconds, first


def _write_cmd(addr, value):
    return b"W" + addr.to_bytes(2, "little") + value.to_bytes(4, "little")


def _read_cmd(addr):
    return b"R" + addr.to_bytes(2, "little")


def add_link_options(parser):
    """The options that say how to reach the board, the same for every program."""
    parser.add_argument("--link", choices=LINK_NAMES, default="uart",
                        help="the ULX3S's own USB serial port, or the FT232H breakout on J1 (docs/ft232h-link.md)")
    parser.add_argument("--port", default="/dev/ttyUSB0", help="the serial port, for --link uart")
    parser.add_argument("--baud", type=int, default=BAUD,
                        help="for --link uart, as the bitstream was built: UART_BAUD in the Makefile")


def open_link(args):
    return HostLink(args.port, args.baud, args.link)


def cmd_info(link, _args):
    ident, scratch, led, buttons, frames, status = link.read_many([ID, SCRATCH, LED, BUTTONS, FRAMES, STATUS])
    # PWR is wired active low; the others read 1 while pressed.
    pressed = [name for bit, name in enumerate(BUTTON_NAMES) if ((buttons >> bit) & 1) != (bit == 0)]
    print(f"ID       0x{ident:08x}  {'ok' if ident == ID_VALUE else 'UNEXPECTED, wanted 0x%08x' % ID_VALUE}")
    print(f"SCRATCH  0x{scratch:08x}")
    print(f"LED      0b{led:08b}")
    print(f"BUTTONS  0b{buttons:07b}   pressed: {', '.join(pressed) or 'none'}")
    print(f"FRAMES   {frames}  ({frames / 59.52 / 60:.1f} min of video since reset)")
    print(f"STATUS   0x{status:x}         {'a received byte was dropped' if status & 1 else 'ok'}")
    links, taken, given = link.read_many([LINKS, FT_TAKEN, FT_GIVEN])
    print(f"LINKS    0x{links:x}         " + (f"serial line and FT232H; {taken} bytes came over the FT232H, {given} went back"
                                       if links & 1 else "serial line only") + f"; this is over the {'FT232H' if link.kind == 'ft245' else 'serial line'}")
    return 0 if ident == ID_VALUE else 1


def cmd_read(link, args):
    for i in range(args.count):
        addr = args.addr + 4 * i
        print(f"0x{addr:04x}: 0x{link.read(addr):08x}")
    return 0


def cmd_write(link, args):
    link.write(args.addr, args.value)
    return 0


def cmd_test(link, args):
    failures = []

    def check(name, ok, detail=""):
        print(f"{name:<34s} {'ok' if ok else 'FAIL'}{'  ' + detail if detail else ''}")
        if not ok:
            failures.append(name)

    rng = random.Random(args.seed)
    if link.kind == "uart":
        print(f"low-latency mode: {'on' if link.low_latency else 'not available'}")
    else:
        taken, sent_before = link.read(FT_TAKEN), link.sent

    ident = link.read(ID)
    check("ID register", ident == ID_VALUE, f"0x{ident:08x}")
    link.write(STATUS, 1)

    # Block commands on a plain register: every value is written, the last
    # one stays, with zeros in the upper half; a block read returns it each time.
    link.write(SCRATCH, 0xFFFFFFFF)
    link.write_block(SCRATCH, [0x1111, 0x2222, 0xA5C3])
    whole, parts = link.read(SCRATCH), link.read_block(SCRATCH, 3)
    check("block write and read", whole == 0x0000A5C3 and parts == [0xA5C3] * 3,
          f"0x{whole:08x}, {[hex(v) for v in parts]}")

    # One write and one read at a time, each waiting for its reply.
    values = [rng.getrandbits(32) for _ in range(args.count)]
    start = time.perf_counter()
    back = []
    for value in values:
        link.write(SCRATCH, value)
        back.append(link.read(SCRATCH))
    took = time.perf_counter() - start
    check(f"{args.count} write/read round trips", back == values, f"{1000 * took / args.count:.2f} ms each")

    # Many commands per USB packet: writes in one go, then reads in batches.
    count = 20 * args.count
    values = [rng.getrandbits(32) for _ in range(count)]
    start = time.perf_counter()
    link.write_many((SCRATCH, value) for value in values)
    last = link.read(SCRATCH)
    took = time.perf_counter() - start
    check(f"{count} writes in one burst", last == values[-1], f"{count / took / 1000:.1f} k writes/s")

    start = time.perf_counter()
    back = link.read_many([SCRATCH, ID] * (count // 2))
    took = time.perf_counter() - start
    check(f"{count} reads in batches", back == [values[-1], ID_VALUE] * (count // 2), f"{count / took / 1000:.1f} k reads/s")

    # The frame counter against the PC's clock: 25 MHz / (800 x 525) = 59.52 Hz.
    t0, f0 = time.perf_counter(), link.read(FRAMES)
    time.sleep(2.0)
    t1, f1 = time.perf_counter(), link.read(FRAMES)
    rate = (f1 - f0) / (t1 - t0)
    check("video frame rate", abs(rate - 59.52) < 0.5, f"{rate:.2f} frames/s")

    # A light runs across the LEDs and back, then they go dark again.
    for bit in list(range(8)) + list(range(6, -1, -1)):
        link.write(LED, 1 << bit)
        link.flush()
        time.sleep(0.04)
    led = link.read(LED)
    link.write(LED, 0)
    check("LED register", led == 1 and link.read(LED) == 0, "did a light run across the LEDs?")

    # Half a command, then silence: the bridge must drop it and stay in step.
    link._put(_write_cmd(SCRATCH, 0xDEADBEEF)[:5])
    link.sync()
    check("half a command is abandoned", link.read(ID) == ID_VALUE and link.read(SCRATCH) == values[-1])

    status = link.read(STATUS)
    check("no bytes dropped so far", status == 0, f"STATUS 0x{status:x}")

    # Over the FT232H nothing can overflow, but a byte could be lost or doubled
    # on the wires: the FPGA counts them. (Read again, it counts its own command.)
    if link.kind == "ft245":
        came = (link.read(FT_TAKEN) - taken) & 0xFFFFFFFF
        check("as many bytes arrived as were sent", came == link.sent - sent_before, f"{came} of {link.sent - sent_before}")
        print("FAILED: " + ", ".join(failures) if failures else "all ok")
        return 1 if failures else 0

    # Now overflow the FPGA's FIFO on purpose: thousands of reads with nobody
    # waiting for replies. Every byte is 'R', so however the stream is cut up
    # it only ever reads the unmapped address 0x5252.
    # (A read is 3 bytes in and 4 out, so one byte in four stays behind: the
    # FIFO's 4096 are full after 16,000 or so.)
    link.ser.write(b"R" * 36000)
    link.ser.flush()
    discarded = link.sync()
    status = link.read(STATUS)
    link.write(STATUS, 1)
    check("deliberate overflow is flagged", status == 1 and discarded < 48000, f"{discarded} of 48000 reply bytes came back")
    check("flag clears, link back in step", link.read(STATUS) == 0 and link.read(ID) == ID_VALUE)

    print("FAILED: " + ", ".join(failures) if failures else "all ok")
    return 1 if failures else 0


def cmd_memtest(link, args):
    failures = []

    def check(name, ok, detail=""):
        print(f"{name:<34s} {'ok' if ok else 'FAIL'}{'  ' + detail if detail else ''}")
        if not ok:
            failures.append(name)

    def first_difference(want, got):
        for i, (a, b) in enumerate(zip(want, got)):
            if a != b:
                return f"first difference at +{i}: wrote 0x{a:04x}, read 0x{b:04x}"
        return ""

    rng = random.Random(args.seed)
    check("SDRAM start-up finished", link.read(MEM_STATUS) == 1)
    taken, sent_before = link.read(FT_TAKEN), link.sent

    # Data lines: one bit set, then one bit clear, in a single word.
    patterns = [1 << bit for bit in range(16)] + [0xFFFF ^ (1 << bit) for bit in range(16)] + [0x0000, 0xFFFF]
    back = []
    for pattern in patterns:
        link.mem_write(0x000000, [pattern])
        back += link.mem_read(0x000000, 1)
    check("data lines (walking bit)", back == patterns, first_difference(patterns, back))

    # Address lines: a different value at address 0 and at each address with a
    # single bit set. A stuck or shorted line makes two of them the same cell.
    addrs = [0] + [1 << bit for bit in range(24)]
    values = [rng.getrandbits(16) for _ in addrs]
    for addr, value in zip(addrs, values):
        link.mem_write(addr, [value])
    back = [link.mem_read(addr, 1)[0] for addr in addrs]
    check("address lines (bank, row, column)", back == values, first_difference(values, back))

    # A block of random words across a row boundary and a bank boundary.
    base = (1 << 22) - args.words // 2
    block = [rng.getrandbits(16) for _ in range(args.words)]
    start = time.perf_counter()
    link.mem_write(base, block)
    wrote = time.perf_counter() - start
    start = time.perf_counter()
    back = link.mem_read(base, args.words)
    took = time.perf_counter() - start
    check(f"block of {args.words} words", back == block,
          first_difference(block, back) or f"{args.words / wrote / 1000:.1f} k words/s written, {args.words / took / 1000:.1f} k read")

    # Single words at random addresses all over the memory (but not inside
    # the block, which is read again further down).
    scattered = {}
    while len(scattered) < min(args.words // 8, 2048):
        addr = rng.randrange(MEM_WORDS)
        if not base <= addr < base + args.words:
            scattered[addr] = rng.getrandbits(16)
    for addr, value in scattered.items():
        link.mem_write(addr, [value])
    back = [link.mem_read(addr, 1)[0] for addr in scattered]
    check(f"{len(scattered)} words at random addresses", back == list(scattered.values()),
          first_difference(list(scattered.values()), back))

    # Leave everything alone for a while, then read it all again. Without
    # refresh an SDRAM starts losing data within about a second.
    print(f"waiting {args.wait:.0f} s ...", flush=True)
    time.sleep(args.wait)
    back = link.mem_read(base, args.words)
    check(f"block still intact after {args.wait:.0f} s", back == block, first_difference(block, back))
    back = [link.mem_read(addr, 1)[0] for addr in scattered]
    check(f"random words intact after {args.wait:.0f} s", back == list(scattered.values()))

    if link.kind == "ft245":
        # Memory writes wait while the self-test runs: far more of them than
        # all buffers hold, so that the PC's write has to wait too.
        link.write(BIST_END, 1 << 22)
        link.write(BIST_CTRL, 1)
        start = time.perf_counter()
        link.mem_write(base, block)
        back = link.mem_read(base, args.words)
        took = time.perf_counter() - start
        ctrl = link.read(BIST_CTRL)
        check("block sent while the FPGA is busy", back == block and ctrl == BIST_FINISHED,
              first_difference(block, back) or f"{took:.2f} s, self-test {'ok' if ctrl == BIST_FINISHED else f'0x{ctrl:x}'}")
        came = (link.read(FT_TAKEN) - taken) & 0xFFFFFFFF
        check("as many bytes arrived as were sent", came == link.sent - sent_before, f"{came} of {link.sent - sent_before}")

    status = link.read(STATUS)
    check("no bytes dropped on the link", status == 0, f"STATUS 0x{status:x}")
    print("FAILED: " + ", ".join(failures) if failures else "all ok")
    return 1 if failures else 0


def cmd_bist(link, args):
    if link.read(MEM_STATUS) != 1:
        print("SDRAM start-up has not finished")
        return 1
    rng = random.Random(args.seed)
    total = 0
    for n in range(args.passes):
        seed = rng.randrange(1, 1 << 16)
        errors, seconds, first = link.bist(args.words, seed)
        total += errors
        rate = 2 * args.words / seconds / 1e6
        line = f"pass {n + 1}: {args.words} words, seed 0x{seed:04x}, {seconds:.2f} s ({rate:.1f} M accesses/s): "
        if errors:
            addr, expected, got = first
            line += (f"{errors} wrong ({100 * errors / args.words:.3g}%), first at 0x{addr:06x}: "
                     f"expected 0x{expected:04x}, read 0x{got:04x} (bits 0x{expected ^ got:04x})")
        else:
            line += "ok"
        print(line)
    print("all ok" if total == 0 else "FAILED")
    return 1 if total else 0


def test_picture(width, height):
    """A picture that shows at a glance whether every pixel is where it should
    be: a white outline one pixel wide, colour ramps, colour bars, a patch of
    single-pixel checkerboard, and a marker in the top left corner."""
    from PIL import Image, ImageDraw

    image = Image.new("RGB", (width, height))
    px = image.load()
    for y in range(height):
        for x in range(width):
            px[x, y] = (255 * x // (width - 1), 255 * y // (height - 1), 255 - 255 * (x + y) // (width + height - 2))
    draw = ImageDraw.Draw(image)
    bars = [(255, 255, 255), (255, 255, 0), (0, 255, 255), (0, 255, 0),
            (255, 0, 255), (255, 0, 0), (0, 0, 255), (0, 0, 0)]
    top, bar_w = height * 3 // 4, width // len(bars)
    for i, colour in enumerate(bars):
        draw.rectangle([i * bar_w, top, (i + 1) * bar_w - 1, height - 1], fill=colour)
    for y in range(64):          # one framebuffer pixel = 2x2 on screen
        for x in range(64):
            px[width // 2 - 32 + x, height // 2 - 48 + y] = (255, 255, 255) if (x ^ y) & 1 else (0, 0, 0)
    draw.rectangle([0, 0, width - 1, height - 1], outline=(255, 255, 255))
    draw.rectangle([4, 4, 19, 11], fill=(255, 0, 0))   # top left: red, then green, then blue
    draw.rectangle([20, 4, 35, 11], fill=(0, 255, 0))
    draw.rectangle([36, 4, 51, 11], fill=(0, 0, 255))
    draw.text((8, 16), f"vgafpga framebuffer {width}x{height} RGB565", fill=(255, 255, 255))
    return image


def cmd_fb(link, args):
    width, height = link.fb_size()
    if (width, height) == (0, 0):
        print("this bitstream has no framebuffer")
        return 1

    if args.action == "off":
        link.fb_show(on=False)
    elif args.action == "on":
        link.fb_show(args.base)
    elif args.action == "fill":
        from PIL import Image
        colour = ((args.colour >> 16) & 0xFF, (args.colour >> 8) & 0xFF, args.colour & 0xFF)
        seconds = link.fb_load(Image.new("RGB", (width, height), colour), args.base)
        link.fb_show(args.base)
        print(f"{width}x{height} filled in {seconds:.2f} s")
    elif args.action in ("pattern", "image"):
        if args.action == "pattern":
            image = test_picture(width, height)
        else:
            from PIL import Image, ImageOps
            image = ImageOps.pad(Image.open(args.file).convert("RGB"), (width, height))
        seconds = link.fb_load(image, args.base)
        link.fb_show(args.base)
        print(f"{width}x{height} picture loaded in {seconds:.2f} s ({width * height / seconds / 1000:.1f} k pixels/s)")
    elif args.action == "scroll":
        # Two copies of the picture one above the other; moving FB_BASE down a
        # line at a time rolls it. Each change takes effect between frames.
        image = test_picture(width, height)
        link.fb_load(image, args.base)
        link.fb_load(image, args.base + width * height)
        link.write(FB_STATUS, 1)
        frames_before = link.read(FRAMES)
        started = time.perf_counter()
        for step in range(args.frames):
            link.fb_show(args.base + (step % height) * width)
            link.flush()
            time.sleep(max(0.0, started + (step + 1) / 60 - time.perf_counter()))
        link.fb_show(args.base)
        print(f"{args.frames} base changes over {link.read(FRAMES) - frames_before} frames")

    late = link.read(FB_STATUS) & 1
    print(f"framebuffer {'shown' if link.read(FB_CTRL) & 1 else 'off (test pattern)'}, "
          f"base 0x{link.read(FB_BASE):06x}, {'a line arrived too late' if late else 'no late lines'}")
    return 1 if late else 0


def main():
    number = lambda text: int(text, 0)  # accepts 0x.. as well as decimal
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    add_link_options(parser)
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("info", help="show all system registers").set_defaults(func=cmd_info)

    p = sub.add_parser("read", help="read one or more registers")
    p.add_argument("addr", type=number)
    p.add_argument("count", type=int, nargs="?", default=1)
    p.set_defaults(func=cmd_read)

    p = sub.add_parser("write", help="write one register")
    p.add_argument("addr", type=number)
    p.add_argument("value", type=number)
    p.set_defaults(func=cmd_write)

    p = sub.add_parser("test", help="exercise the link and the system registers")
    p.add_argument("--count", type=int, default=200)
    p.add_argument("--seed", type=int, default=1)
    p.set_defaults(func=cmd_test)

    p = sub.add_parser("memtest", help="test the SDRAM through the memory registers")
    p.add_argument("--words", type=int, default=131072)
    p.add_argument("--wait", type=float, default=10.0)
    p.add_argument("--seed", type=int, default=1)
    p.set_defaults(func=cmd_memtest)

    p = sub.add_parser("bist", help="run the in-FPGA self-test over the SDRAM")
    p.add_argument("--words", type=number, default=MEM_WORDS)
    p.add_argument("--passes", type=int, default=2)
    p.add_argument("--seed", type=int, default=1)
    p.set_defaults(func=cmd_bist)

    p = sub.add_parser("fb", help="framebuffer: load and show a picture")
    p.add_argument("action", choices=["pattern", "image", "fill", "scroll", "on", "off"])
    p.add_argument("file", nargs="?", help="picture file, for `image`")
    p.add_argument("--base", type=number, default=0, help="memory word address of the picture")
    p.add_argument("--colour", type=number, default=0x204080, help="0xRRGGBB, for `fill`")
    p.add_argument("--frames", type=int, default=480, help="steps, for `scroll`")
    p.set_defaults(func=cmd_fb)

    args = parser.parse_args()
    try:
        with open_link(args) as link:
            return args.func(link, args)
    except (HostLinkError, serial.SerialException) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
