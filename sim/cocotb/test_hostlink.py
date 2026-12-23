"""Test for the PC side of the host port, sw/host/hostlink.py, without a board.

What matters here is the rule that keeps the FPGA's input FIFO from running
over (hostlink.py, UNANSWERED_MAX): the FPGA cannot tell the PC to wait, so
the PC must never have more bytes on their way than the FIFO holds. The
serial port is replaced by the worst board there could be: one that takes
nothing of what it is sent until the PC stops and waits for a reply, as a
board would that is busy drawing all the time. Whatever the PC sends, the
bytes that this board has not taken must fit into the FIFO.
"""

import random
import struct
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "sw" / "host"))

import hostlink  # noqa: E402


class SlowBoard:
    """Stands in for serial.Serial. Bytes written wait in `fifo`; they are
    taken, in order, only when the PC reads. The one exception is the one
    the real board has too: a block of memory words that arrives when
    nothing is waiting is taken as it comes."""

    def __init__(self, *_args, **_kwargs):
        self.fifo = bytearray()
        self.most = 0            # the most bytes that ever waited
        self.replies = bytearray()
        self.regs = {}
        self.taken = []          # what was done, in order
        self.timeout = 1.0

    def set_low_latency_mode(self, _on):
        pass

    def close(self):
        pass

    def write(self, data):
        if not self.fifo and data[:1] == b"\x77":
            self.fifo += data
            self._take(only_one=True)
        else:
            self.fifo += data
        self.most = max(self.most, len(self.fifo))

    def read(self, count):
        self._take()
        out = bytes(self.replies[:count])
        del self.replies[:count]
        return out

    def _take(self, only_one=False):
        fifo = self.fifo
        while fifo:
            command = fifo[0]
            if command == ord("W"):
                addr, value = struct.unpack("<HI", fifo[1:7])
                self.regs[addr] = value
                self.taken.append(("write", addr, value))
                del fifo[:7]
            elif command == ord("R"):
                addr, = struct.unpack("<H", fifo[1:3])
                self.replies += struct.pack("<I", self.regs.get(addr, 0))
                self.taken.append(("read", addr))
                del fifo[:3]
            elif command == 0x77:
                addr, count = struct.unpack("<HH", fifo[1:5])
                values = struct.unpack(f"<{count + 1}H", fifo[5:7 + 2 * count])
                self.taken.append(("block", addr, list(values)))
                del fifo[:7 + 2 * count]
            elif command == 0x72:
                addr, count = struct.unpack("<HH", fifo[1:5])
                self.replies += struct.pack(f"<{count + 1}H", *[(addr + n) & 0xFFFF for n in range(count + 1)])
                self.taken.append(("read block", addr, count + 1))
                del fifo[:5]
            else:
                raise AssertionError(f"not a command: {command:#x}")
            if only_one:
                break


@pytest.fixture
def link(monkeypatch):
    monkeypatch.setattr(hostlink.serial, "Serial", SlowBoard)
    monkeypatch.setattr(hostlink, "QUIET_S", 0)
    monkeypatch.setattr(hostlink, "ask_for_the_board", lambda port: None)      # (no board: nobody is asked for it)
    return hostlink.HostLink()


def test_never_more_on_the_way_than_the_fifo_holds(link):
    """Random writes, reads and blocks of every size: the board gets all of
    it in order, and what waits in its FIFO always fits."""
    rng = random.Random(1)
    board, expected, regs = link.ser, [], {}
    for _ in range(3000):
        kind = rng.random()
        if kind < 0.75:
            pairs = [(rng.randrange(0, 0x400, 4), rng.getrandbits(32)) for _ in range(rng.choice([1, 1, 1, 20, 62, 700, 1500]))]
            if len(pairs) == 1:
                link.write(*pairs[0])
            else:
                link.write_many(pairs)
            expected += [("write", addr, value) for addr, value in pairs]
            regs.update(pairs)
        elif kind < 0.9:
            values = [rng.getrandbits(16) for _ in range(rng.choice([1, 30, 62, 1900, 2100, 9000]))]
            link.write_block(hostlink.MEM_DATA, values)
            expected.append(("block", hostlink.MEM_DATA, values))
        elif kind < 0.97:
            addrs = [rng.randrange(4, 0x400, 4) for _ in range(rng.choice([1, 1, 5, 600]))]   # not ID: see below
            assert link.read_many(addrs) == [regs.get(addr, 0) for addr in addrs]
            expected += [("read", addr) for addr in addrs]
        else:
            count = rng.choice([1, 100, 5000])
            assert link.read_block(0x200, count) == [(0x200 + n) & 0xFFFF for n in range(count)]
            expected.append(("read block", 0x200, count))
    link.read(hostlink.ID)
    expected.append(("read", hostlink.ID))
    # The link's own questions are reads of ID; all but the last one here.
    asked = [n for n, what in enumerate(board.taken) if what == ("read", hostlink.ID)]
    theirs = set(asked[:-1])
    assert [what for n, what in enumerate(board.taken) if n not in theirs] == expected
    assert board.most <= hostlink.FIFO_BYTES, f"{board.most} bytes waited"
    assert board.most > hostlink.FIFO_BYTES - 500             # and the room is used
    assert link.catch_ups == len(asked) - 1 > 100


def test_asks_only_when_it_must(link):
    """Short commands, as drawing sends them: a question to the board for
    every 4000 bytes or so and no more, and none at all when the program
    reads something often enough anyway."""
    for n in range(4000):
        link.write(0x300, n)
    sent = 7 * 4000
    assert sent // hostlink.FIFO_BYTES <= link.catch_ups <= sent // (hostlink.UNANSWERED_MAX - 7)
    assert link.ser.most <= hostlink.UNANSWERED_MAX + 3 <= hostlink.FIFO_BYTES

    before = link.catch_ups
    for n in range(4000):
        link.write(0x300, n)
        if n % 500 == 0:
            assert link.read(0x300) == n
    assert link.catch_ups == before
    for n in range(1000):
        link.read_block(0x200, 3)
        link.write_block(0x300, [n] * 40)
    assert link.catch_ups == before


def test_a_board_that_does_not_answer(link, monkeypatch):
    """No reply to the question: an error, and not a wait for ever."""
    monkeypatch.setattr(link.ser, "read", lambda count: b"")
    with pytest.raises(hostlink.HostLinkError):
        for n in range(1000):
            link.write(0x300, n)


def test_a_read_that_is_interrupted(link, monkeypatch):
    """Ctrl-C while the link waits for a reply (the demo is stopped that
    way, and waits for the frame most of the time): the reply is still on
    its way. The next read must get its own answer, not that one."""
    board = link.ser
    link.write(0x300, 111)
    link.write(0x304, 222)
    answer = board.read

    def stopped(_count):
        raise KeyboardInterrupt

    monkeypatch.setattr(board, "read", stopped)
    with pytest.raises(KeyboardInterrupt):
        link.read(0x300)
    monkeypatch.setattr(board, "read", answer)
    assert link.read(0x304) == 222
    assert link.read_many([0x300, 0x304]) == [111, 222]
    assert board.taken[-4:] == [("read", 0x300), ("read", 0x304), ("read", 0x300), ("read", 0x304)]


def test_a_reply_that_comes_short(link, monkeypatch):
    """Half a reply in time and the rest late: an error for that read, and
    the late half must not be taken for the start of the next reply."""
    board = link.ser
    link.write(0x300, 0x11223344)
    link.write(0x304, 0x55667788)
    answer = board.read
    monkeypatch.setattr(board, "read", lambda count: answer(2))
    with pytest.raises(hostlink.HostLinkError):
        link.read(0x300)
    monkeypatch.setattr(board, "read", answer)
    assert link.read(0x304) == 0x55667788
    assert link.read_block(0x200, 3) == [0x200, 0x201, 0x202]


def test_the_board_is_asked_for(monkeypatch):
    """`fpga-lease guard` before a real port is opened: what it says if
    somebody else has the board; and nobody is asked for another port, or
    where there is no such command."""
    asked = []

    def run(command, **_more):
        asked.append(command)
        return hostlink.subprocess.CompletedProcess(command, answer, "", "the board is in use by somebody\n")
    monkeypatch.setattr(hostlink.subprocess, "run", run)
    monkeypatch.setattr(hostlink.shutil, "which", lambda name: "/somewhere/" + name)
    monkeypatch.setattr(hostlink.serial, "Serial", lambda *_args, **_more: pytest.fail("the port was opened"))
    answer = 1
    with pytest.raises(hostlink.HostLinkError, match="in use by somebody"):
        hostlink.HostLink()
    answer = 0
    hostlink.ask_for_the_board("/dev/ttyUSB0")
    assert asked == [["fpga-lease", "guard"]] * 2
    hostlink.ask_for_the_board("socket://localhost:1")
    monkeypatch.setattr(hostlink.shutil, "which", lambda name: None)
    hostlink.ask_for_the_board("/dev/ttyUSB0")
    assert len(asked) == 2
