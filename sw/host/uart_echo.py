"""Check the UART echo bitstream: send random bytes, expect the same bytes back.

    python sw/host/uart_echo.py [--port /dev/ttyUSB0] [--baud 1000000] [--bytes 4096]

Sends single bytes first, then bursts of growing length, and reports the first
mismatch if there is one. Exit status is 0 only if everything came back intact.

The PC and the FPGA time their bits from separate oscillators, so in an
unbroken burst the echo slowly falls behind (about one byte in 7000 at 1 Mbaud).
The FPGA buffers the backlog in a 1024-byte FIFO, which is enough for bursts of
several megabytes; beyond that a byte will eventually be lost.
"""

import argparse
import random
import sys
import threading
import time

import serial


def exchange(port, data, timeout_s):
    """Write data, read back the same number of bytes (or fewer on timeout).

    Writing happens on a second thread so the echo is read as it arrives. The
    kernel holds only 4 kB of unread serial input; anything beyond that is lost
    in the USB adapter, which would look like a fault in the FPGA.
    """
    writer = threading.Thread(target=port.write, args=(data,))
    writer.start()
    received = bytearray()
    deadline = time.monotonic() + timeout_s
    while len(received) < len(data) and time.monotonic() < deadline:
        received += port.read(len(data) - len(received))
    writer.join()
    return bytes(received)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", default="/dev/ttyUSB0")
    parser.add_argument("--baud", type=int, default=1_000_000)
    parser.add_argument("--bytes", type=int, default=4096, help="size of the longest burst")
    args = parser.parse_args()

    rng = random.Random(5)
    byte_time = 10 / args.baud

    with serial.Serial(args.port, args.baud, timeout=0.05) as port:
        time.sleep(0.1)
        port.reset_input_buffer()

        ok = True
        for value in (0x00, 0xFF, 0x55, 0xAA, 0x0A, 0x0D):
            got = exchange(port, bytes([value]), 0.5)
            if got != bytes([value]):
                print(f"single byte {value:#04x}: got {got.hex() or 'nothing'}")
                ok = False
        if ok:
            print("single bytes: ok")

        size = 16
        while size <= args.bytes:
            data = bytes(rng.randrange(256) for _ in range(size))
            start = time.monotonic()
            got = exchange(port, data, 1.0 + 3 * size * byte_time)
            elapsed = time.monotonic() - start
            if got == data:
                print(f"burst of {size:6d}: ok, {size / elapsed / 1000:.1f} kB/s")
            else:
                ok = False
                first = next((i for i, (a, b) in enumerate(zip(data, got)) if a != b), len(got))
                print(f"burst of {size:6d}: FAIL, {len(got)} bytes back, first difference at {first}")
                time.sleep(0.2)
                port.reset_input_buffer()
            size *= 4

    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
