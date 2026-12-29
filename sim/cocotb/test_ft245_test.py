"""Test of the board's test program, sw/host/ft245_test.py, without a board.

The FT232H and the loopback design are replaced by one object that loops
bytes back through buffers of a real size and stops the writer when they are
full, so a program that writes without reading would hang here as it would on
the board. Then the same object damages bytes in every way the real link
could, and the program has to notice and to say where.
"""

import sys
import threading
import time
import zlib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "sw" / "host"))

import ft245_test  # noqa: E402
from ft245_test import FT_CLOCK, FT_CRC, FT_CTRL, FT_GIVEN, FT_ID, FT_TAKEN  # noqa: E402

BUFFERS = 2 * 1024 + 2 * 2048     # the FT232H's and the FPGA's


class Loop:
    """Both ends in one: `port` (write, read, purge) and `regs` (write, read)."""

    def __init__(self):
        self.lock = threading.Condition()
        self.inside = bytearray()
        self.there = self.back = lambda at, byte: bytes([byte])   # what becomes of byte number `at`
        self.ticks = 75000
        self._zero(0)

    def _zero(self, ctrl):
        self.taken = self.given = self.crc = 0
        self.drop = bool(ctrl & ft245_test.CTRL_DROP)

    # the FT232H
    def write(self, data):
        for at in range(0, len(data), 512):
            part = data[at:at + 512]
            if self.there is not self.back:
                part = b"".join(self.there(self.taken + i, byte) for i, byte in enumerate(part))
            with self.lock:
                if not self.lock.wait_for(lambda: len(self.inside) < BUFFERS, timeout=2.0):
                    raise TimeoutError("USB write timed out")
                self.crc = zlib.crc32(part, self.crc)
                self.taken += len(part)
                if not self.drop:
                    if self.there is not self.back:
                        part = b"".join(self.back(self.given + i, byte) for i, byte in enumerate(part))
                    self.given += len(part)
                    self.inside += part

    def read(self, addr=None):
        if addr is not None:
            return {FT_ID: ft245_test.FT_ID_VALUE, FT_CLOCK: self.ticks, FT_TAKEN: self.taken, FT_GIVEN: self.given,
                    FT_CRC: self.crc}[addr]
        with self.lock:
            out = bytes(self.inside)
            self.inside.clear()
            self.lock.notify()
        if not out:
            time.sleep(0.0005)
        return out

    def purge(self):
        with self.lock:
            self.inside.clear()


class Regs:
    def __init__(self, loop):
        self.loop = loop

    def read(self, addr):
        return self.loop.read(addr)

    def write(self, addr, value):
        assert addr == FT_CTRL
        if value & ft245_test.CTRL_CLEAR:
            self.loop.purge()
            self.loop._zero(value)


@pytest.fixture
def loop(monkeypatch):
    monkeypatch.setattr(ft245_test, "SILENCE_S", 0.2)
    return Loop()


def test_a_good_link_passes_everything(loop, capsys):
    assert ft245_test.Test(loop, Regs(loop), mb=3).run()
    out = capsys.readouterr().out
    assert out.count(" ok ") == len(ft245_test.Test.ORDER), out
    assert "60.000 MHz" in out


def run_loop(loop, capsys, there=None, back=None):
    keep = lambda at, byte: bytes([byte])  # noqa: E731
    loop.there, loop.back = there or keep, back or (lambda at, byte: bytes([byte]))
    assert not ft245_test.Test(loop, Regs(loop), mb=0.3).run("loop")
    return capsys.readouterr().out


def test_a_bit_wrong_on_the_way_there(loop, capsys):
    out = run_loop(loop, capsys, there=lambda at, byte: bytes([byte ^ 4]) if at == 100_000 else bytes([byte]))
    assert "wrong 1" in out and "first wrong byte at 100000" in out and "0b00000100" in out and "the way there" in out


def test_a_bit_wrong_on_the_way_back(loop, capsys):
    out = run_loop(loop, capsys, back=lambda at, byte: bytes([byte ^ 0x80]) if at == 7 else bytes([byte]))
    assert "wrong 1" in out and "first wrong byte at 7:" in out and "the way back" in out


def test_a_byte_lost_and_a_byte_twice(loop, capsys):
    out = run_loop(loop, capsys, back=lambda at, byte: b"" if at == 5000 else bytes([byte]))
    assert "came back 299999" in out and "first wrong byte at 500" in out
    out = run_loop(loop, capsys, back=lambda at, byte: bytes([byte, byte]) if at == 299_990 else bytes([byte]))
    assert "FAIL" in out


def test_a_byte_too_many_at_the_very_end(loop, capsys):
    out = run_loop(loop, capsys, back=lambda at, byte: bytes([byte, 0]) if at == 299_999 else bytes([byte]))
    assert "more bytes came back" in out


def test_a_dead_link_does_not_hang(loop, capsys):
    out = run_loop(loop, capsys, back=lambda at, byte: b"")
    assert "came back 0" in out


def test_no_clock(loop, capsys):
    loop.ticks = 0
    assert not ft245_test.Test(loop, Regs(loop)).run()
    assert "no clock" in capsys.readouterr().out


def test_one_way_notices_a_wrong_byte(loop, capsys):
    loop.there = lambda at, byte: bytes([byte ^ 1]) if at == 12345 else bytes([byte])
    loop.back = lambda at, byte: bytes([byte])
    assert not ft245_test.Test(loop, Regs(loop), mb=0.3).run("one_way")
    assert "FAIL" in capsys.readouterr().out


def test_the_patterns_notice_a_lost_byte(loop, capsys):
    """A byte lost among equal ones would not show without the random ones in between."""
    keep = lambda at, byte: bytes([byte])  # noqa: E731
    loop.there, loop.back = (lambda at, byte: b"" if at == 5000 else bytes([byte])), keep
    assert not ft245_test.Test(loop, Regs(loop), mb=0.5).run("patterns")
    out = capsys.readouterr().out
    assert "pattern 00ff" in out and "came back 99999" in out


def test_the_pattern_is_the_same_each_time_and_in_any_length():
    pattern = bytes.fromhex("ff000f")
    whole = b"".join(ft245_test.pattern_blocks(600_001, pattern))
    assert len(whole) == 600_001 and whole == b"".join(ft245_test.pattern_blocks(600_001, pattern))
    assert whole[8:64] == (pattern * 22)[8:64]
    assert len(set(whole[at:at + 8] for at in range(0, 64_000, 64))) == 1000


@pytest.mark.parametrize("run, broken", [("loop", "read"), ("loop", "write"), ("one_way", "write"), ("loop", "program")])
def test_a_hung_ft232h_is_reported_and_reset(loop, capsys, monkeypatch, run, broken):
    """A hang shows in reading or in writing, whichever comes first: the program says so and resets the chip, once.
    An error of any other kind is not taken for one."""
    events = []

    class Broken:
        def __init__(self, url): pass
        def purge(self): pass
        def wake(self): pass
        def close(self): events.append("close")
        def reset_usb(self): events.append("reset")

        def write(self, data):
            if broken == "write":
                raise ft245_test.Hung("Operation timed out")

        def read(self):
            if broken == "read" and self.reading:
                raise ft245_test.Hung("Input/Output Error")
            if broken == "program" and self.reading:
                raise KeyError("a fault in the program")
            return b""

        reading = False

    class Link(Regs):
        def __init__(self, port): super().__init__(loop)
        def __enter__(self): return self
        def __exit__(self, *_): pass

        def write(self, addr, value):
            super().write(addr, value)
            Broken.reading = True

    monkeypatch.setattr(ft245_test, "Ft232h", Broken)
    monkeypatch.setattr(ft245_test.hostlink, "HostLink", Link)
    args = ["--only", run, "--mb", "0.1"]
    if broken == "program":
        with pytest.raises(KeyError):
            ft245_test.main(args)
        assert events == ["close"]
    else:
        assert ft245_test.main(args) == 1
        assert events == ["reset"]
        assert "hung" in capsys.readouterr().out


def test_usb_errors_become_hung():
    def fails():
        raise OSError(110, "Operation timed out")
    with pytest.raises(ft245_test.Hung, match="timed out"):
        ft245_test.Ft232h._usb(fails)
    assert ft245_test.Ft232h._usb(len, b"abc") == 3
