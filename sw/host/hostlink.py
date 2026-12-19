"""PC side of the host port: read and write the design's registers over USB serial.

As a library:

    from hostlink import HostLink, SCRATCH
    with HostLink() as link:
        link.write(SCRATCH, 0x12345678)
        print(hex(link.read(SCRATCH)))

From the shell (after `source scripts/env.sh`):

    python sw/host/hostlink.py info
    python sw/host/hostlink.py read 0x0004
    python sw/host/hostlink.py write 0x0008 0x1ff
    python sw/host/hostlink.py test

The wire format is in rtl/host/host_bridge.sv and the register table in
rtl/host/sys_regs.sv; the addresses below must stay in step with that table.
"""

import argparse
import random
import sys
import time

import serial

ID = 0x0000
SCRATCH = 0x0004
LED = 0x0008
BUTTONS = 0x000C
FRAMES = 0x0010
STATUS = 0x0014

ID_VALUE = 0x5647_0001
LED_OVERRIDE = 0x100
BUTTON_NAMES = ["PWR", "FIRE1", "FIRE2", "UP", "DOWN", "LEFT", "RIGHT"]

# The bridge abandons a half-received command after 100 ms of silence.
QUIET_S = 0.15

# Reads sent without waiting for replies pile up in the FPGA's 1024-byte
# FIFO at about one byte per read. One batch of this many fits in it whole.
READ_BATCH = 256


class HostLinkError(Exception):
    pass


class HostLink:
    def __init__(self, port="/dev/ttyUSB0", baud=1_000_000):
        self.ser = serial.Serial(port, baud, timeout=1.0)
        try:
            # Without this the USB serial chip holds replies back for up to
            # 16 ms waiting for more bytes to send in the same USB packet.
            self.ser.set_low_latency_mode(True)
            self.low_latency = True
        except (AttributeError, OSError, ValueError):
            self.low_latency = False
        self.sync()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.ser.close()

    def sync(self):
        """Get in step with the bridge: wait until nothing has arrived for
        longer than its timeout, and discard what did arrive. Returns the
        number of bytes discarded."""
        discarded = 0
        self.ser.timeout = QUIET_S
        while chunk := self.ser.read(4096):
            discarded += len(chunk)
        self.ser.timeout = 1.0
        return discarded

    def write(self, addr, value):
        self.write_many([(addr, value)])

    def write_many(self, pairs):
        self.ser.write(b"".join(_write_cmd(addr, value) for addr, value in pairs))

    def read(self, addr):
        return self.read_many([addr])[0]

    def read_many(self, addrs):
        values = []
        for i in range(0, len(addrs), READ_BATCH):
            batch = addrs[i : i + READ_BATCH]
            self.ser.write(b"".join(_read_cmd(addr) for addr in batch))
            reply = self.ser.read(4 * len(batch))
            if len(reply) != 4 * len(batch):
                raise HostLinkError(f"expected {4 * len(batch)} reply bytes, got {len(reply)}")
            values += [int.from_bytes(reply[j : j + 4], "little") for j in range(0, len(reply), 4)]
        return values


def _write_cmd(addr, value):
    return b"W" + addr.to_bytes(2, "little") + value.to_bytes(4, "little")


def _read_cmd(addr):
    return b"R" + addr.to_bytes(2, "little")


def cmd_info(link, _args):
    ident, scratch, led, buttons, frames, status = link.read_many([ID, SCRATCH, LED, BUTTONS, FRAMES, STATUS])
    # PWR is wired active low; the others read 1 while pressed.
    pressed = [name for bit, name in enumerate(BUTTON_NAMES) if ((buttons >> bit) & 1) != (bit == 0)]
    print(f"ID       0x{ident:08x}  {'ok' if ident == ID_VALUE else 'UNEXPECTED, wanted 0x%08x' % ID_VALUE}")
    print(f"SCRATCH  0x{scratch:08x}")
    print(f"LED      0x{led:03x}       {'driven by the PC' if led & LED_OVERRIDE else 'counting'}")
    print(f"BUTTONS  0b{buttons:07b}   pressed: {', '.join(pressed) or 'none'}")
    print(f"FRAMES   {frames}  ({frames / 59.52 / 60:.1f} min of video since reset)")
    print(f"STATUS   0x{status:x}         {'a received byte was dropped' if status & 1 else 'ok'}")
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
    print(f"low-latency mode: {'on' if link.low_latency else 'not available'}")

    ident = link.read(ID)
    check("ID register", ident == ID_VALUE, f"0x{ident:08x}")
    link.write(STATUS, 1)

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

    # A light runs across the LEDs and back, then they return to counting.
    for bit in list(range(8)) + list(range(6, -1, -1)):
        link.write(LED, LED_OVERRIDE | (1 << bit))
        time.sleep(0.04)
    led = link.read(LED)
    link.write(LED, 0)
    check("LED register", led == (LED_OVERRIDE | 1) and link.read(LED) == 0, "did a light run across the LEDs?")

    # Half a command, then silence: the bridge must drop it and stay in step.
    link.ser.write(_write_cmd(SCRATCH, 0xDEADBEEF)[:5])
    link.sync()
    check("half a command is abandoned", link.read(ID) == ID_VALUE and link.read(SCRATCH) == values[-1])

    status = link.read(STATUS)
    check("no bytes dropped so far", status == 0, f"STATUS 0x{status:x}")

    # Now overflow the FPGA's FIFO on purpose: thousands of reads with nobody
    # waiting for replies. Every byte is 'R', so however the stream is cut up
    # it only ever reads the unmapped address 0x5252.
    link.ser.write(b"R" * 9000)
    link.ser.flush()
    discarded = link.sync()
    status = link.read(STATUS)
    link.write(STATUS, 1)
    check("deliberate overflow is flagged", status == 1 and discarded < 12000, f"{discarded} of 12000 reply bytes came back")
    check("flag clears, link back in step", link.read(STATUS) == 0 and link.read(ID) == ID_VALUE)

    print("FAILED: " + ", ".join(failures) if failures else "all ok")
    return 1 if failures else 0


def main():
    number = lambda text: int(text, 0)  # accepts 0x.. as well as decimal
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", default="/dev/ttyUSB0")
    parser.add_argument("--baud", type=int, default=1_000_000)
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

    args = parser.parse_args()
    try:
        with HostLink(args.port, args.baud) as link:
            return args.func(link, args)
    except (HostLinkError, serial.SerialException) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
