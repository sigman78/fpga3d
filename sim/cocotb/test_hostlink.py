"""Test for the PC side of the host port, sw/host/hostlink.py, without a board.

What matters here is the rule that keeps the FPGA's input FIFO from running
over (hostlink.py, UNANSWERED_MAX): the FPGA cannot tell the PC to wait, so
the PC must never have more bytes on their way than the FIFO holds. The
serial port is replaced by the worst board there could be: one that takes
nothing of what it is sent until the PC stops and waits for a reply, as a
board would that is busy drawing all the time. Whatever the PC sends, the
bytes that this board has not taken must fit into the FIFO.

Over the FT232H (sw/host/ft232h.py) that rule is not needed, and other things
matter: short writes are gathered and still arrive, nothing is lost when the
port is closed, and an FT232H that hangs is reset without a word lost in
silence. There the chip is replaced, with a board behind it.
"""

import random
import struct
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "sw" / "host"))

import ft232h  # noqa: E402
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

    def flush(self):
        pass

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


def test_answers_that_are_fetched_later(link):
    """ask() does not wait; what is sent and read before its values are looked at gets its own answers, and several can be on their way."""
    board, rng = link.ser, random.Random(5)
    regs, waiting = {}, []
    for _ in range(600):
        kind = rng.random()
        if kind < 0.6:
            pairs = [(rng.randrange(0x300, 0x400, 4), rng.getrandbits(32)) for _ in range(rng.choice([1, 1, 20, 300]))]
            link.write_many(pairs)
            regs.update(pairs)
        elif kind < 0.8:
            addrs = [rng.randrange(0x300, 0x400, 4) for _ in range(rng.choice([1, 7, hostlink.READ_BATCH]))]
            waiting.append((link.ask(addrs), [regs.get(addr, 0) for addr in addrs]))
        elif kind < 0.9 and waiting:
            values, right = waiting.pop(rng.randrange(len(waiting)))
            assert values() == right == values()
        elif kind < 0.95:
            addr = rng.randrange(0x300, 0x400, 4)
            assert link.read(addr) == regs.get(addr, 0)
        else:
            assert link.read_block(0x200, 3) == [0x200, 0x201, 0x202]
    assert all(values() == right for values, right in waiting)
    assert board.most <= hostlink.UNANSWERED_MAX + 3 and not board.replies
    values, sent = link.ask([0x300]), link.sent
    link.write_many([(0x304, 1)] * 20)
    values()
    assert link._answered == sent < link.sent                                   # what came after it may still be in the FIFO
    for count in (0, hostlink.READ_BATCH + 1):
        with pytest.raises(ValueError):
            link.ask([0x300] * count)


def test_an_answer_that_is_lost(link, monkeypatch):
    """A later answer that comes short, or that the link threw away getting in step again: an error for whoever asked, and the link goes on."""
    board = link.ser
    link.write(0x300, 0x11223344)
    answer, values = board.read, link.ask([0x300])
    monkeypatch.setattr(board, "read", lambda count: answer(2))
    with pytest.raises(hostlink.HostLinkError):
        values()
    monkeypatch.setattr(board, "read", answer)
    assert link.read(0x300) == 0x11223344
    values = link.ask([0x300])
    link.sync()
    with pytest.raises(hostlink.HostLinkError):
        values()
    assert link.ask([0x300])() == [0x11223344]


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
    monkeypatch.setattr(hostlink.shutil, "which", lambda name: "/somewhere/" + name)
    hostlink.ask_for_the_board(ft232h.URL)
    assert len(asked) == 3


# ---- over the FT232H -----------------------------------------------------------------

class Chip:
    """Stands in for ft232h.Ft232h, with a board behind it that takes
    everything at once and has a memory. `board` outlives a reset, as the
    real one does. With `hang_after` bytes more the chip hangs in the middle
    of a write (or, at 0, in the next read), and only a reset helps."""

    board = None

    def __init__(self, _url):
        self.alive = True
        self.open = True
        self.deaf = Chip.board.killed       # what is sent first is lost
        Chip.board.opened += 1

    def write(self, data):
        board = Chip.board
        assert self.open
        if not self.alive:
            raise ft232h.Hung("Input/Output Error")
        board.usb_writes += 1
        if self.deaf:
            return
        if board.hang_after is not None and len(data) > board.hang_after:
            board.take(data[:board.hang_after])
            board.hang_after, self.alive = None, False
            raise ft232h.Hung("Input/Output Error")
        if board.hang_after is not None:
            board.hang_after -= len(data)
        board.take(data)

    def read(self, count):
        board = Chip.board
        if board.hang_after == 0:
            board.hang_after, self.alive = None, False
        if not self.alive:
            raise ft232h.Hung("No such device")
        out = bytes(board.replies[:min(count, board.packet)])
        del board.replies[:len(out)]
        return out

    def wake(self):
        self.write(b"\0")
        self.deaf = False

    def reset_usb(self):
        self.open = False
        Chip.board.resets += 1
        Chip.board.fifo.clear()        # the bridge drops half a command after 100 ms
        Chip.board.replies.clear()

    def close(self):
        assert self.open
        self.open = False
        Chip.board.closed += 1


class Board:
    def __init__(self):
        self.fifo, self.replies = bytearray(), bytearray()
        self.regs, self.mem = {hostlink.LINKS: 1}, {}
        self.packet = 510
        self.hang_after = None
        self.killed = False
        self.opened = self.closed = self.resets = self.usb_writes = 0

    def take(self, data):
        fifo = self.fifo
        fifo += data
        while fifo:
            if fifo[0] == 0:         # not a command: ignored
                del fifo[:1]
                continue
            size = {ord("W"): 7, ord("R"): 3, 0x77: 5, 0x72: 5}[fifo[0]]
            if len(fifo) < size:
                return
            addr = int.from_bytes(fifo[1:3], "little")
            if fifo[0] == 0x77:
                size += 2 * int.from_bytes(fifo[3:5], "little") + 2
                if len(fifo) < size:
                    return
                for value in struct.unpack(f"<{(size - 5) // 2}H", fifo[5:size]):
                    self.access(addr, value)
            elif fifo[0] == 0x72:
                for _ in range(int.from_bytes(fifo[3:5], "little") + 1):
                    self.replies += struct.pack("<H", self.access(addr) & 0xFFFF)
            elif fifo[0] == ord("W"):
                self.access(addr, int.from_bytes(fifo[3:7], "little"))
            else:
                self.replies += struct.pack("<I", self.access(addr))
            del fifo[:size]

    def access(self, addr, value=None):
        if addr == hostlink.MEM_DATA:
            at = self.regs[hostlink.MEM_ADDR]
            self.regs[hostlink.MEM_ADDR] = at + 1
            if value is None:
                return self.mem.get(at, 0)
            self.mem[at] = value
        elif value is None:
            return self.regs.get(addr, 0)
        else:
            self.regs[addr] = value


@pytest.fixture
def board(monkeypatch):
    Chip.board = Board()
    real = ft232h.Ft232hPort
    monkeypatch.setattr(ft232h, "Ft232hPort", lambda: real(chip=Chip))
    monkeypatch.setattr(hostlink, "QUIET_S", 0)
    monkeypatch.setattr(hostlink, "ask_for_the_board", lambda port: None)
    return Chip.board


def test_ft245_same_commands_and_never_a_question(board):
    rng = random.Random(3)
    with hostlink.HostLink(link="ft245") as link:
        regs, mem = {}, {}
        for _ in range(400):
            kind = rng.random()
            if kind < 0.6:
                pairs = [(rng.randrange(0x300, 0x400, 4), rng.getrandbits(32)) for _ in range(rng.choice([1, 1, 20, 1500]))]
                link.write_many(pairs)
                regs.update(pairs)
            elif kind < 0.8:
                at, words = rng.randrange(1 << 16), [rng.getrandbits(16) for _ in range(rng.choice([1, 30, 9000]))]
                link.mem_write(at, words)
                mem.update(enumerate(words, at))
            elif kind < 0.9:
                addrs = [rng.randrange(0x300, 0x400, 4) for _ in range(rng.choice([1, 600]))]
                assert link.read_many(addrs) == [regs.get(addr, 0) for addr in addrs]
            else:
                at, count = rng.randrange(1 << 16), rng.choice([1, 20000])
                assert link.mem_read(at, count) == [mem.get(at + n, 0) for n in range(count)]
        assert link.catch_ups == link.resets == 0
    assert board.mem == mem and board.closed == 1


def test_ft245_short_writes_are_gathered(board):
    """A thousand commands of 7 bytes are a few writes to the USB, not a
    thousand; flush() and a read send what is there."""
    with hostlink.HostLink(link="ft245") as link:
        before = board.usb_writes
        for n in range(5000):
            link.write(0x300, n)
        assert board.usb_writes - before == 8      # 35,000 bytes, 4,096 at a time
        assert board.regs[0x300] < 4999
        link.flush()
        assert board.regs[0x300] == 4999
        link.write(0x304, 7)
        assert link.read(0x304) == 7


def test_ft245_the_last_writes_arrive_before_it_closes(board, monkeypatch):
    seen = []
    monkeypatch.setattr(Chip, "close", lambda self: seen.append(dict(board.regs)))
    with hostlink.HostLink(link="ft245") as link:
        link.write(0x300, 5)
        assert 0x300 not in board.regs
    assert seen[0][0x300] == 5 and link.sent == link._answered
    # After an error nothing more is asked.
    with pytest.raises(KeyError):
        with hostlink.HostLink(link="ft245") as link:
            link.write(0x300, 6)
            raise KeyError
    assert seen[1][0x300] == 5


@pytest.mark.parametrize("hang_after", [0, 3, 20, 30000])
def test_ft245_hangs_in_a_memory_block(board, hang_after):
    """Everything before had been answered: the block is done again, whole."""
    words = [(7 * n) & 0xFFFF for n in range(40000)]
    with hostlink.HostLink(link="ft245") as link:
        link.write(0x300, 1)
        link.read(0x300)
        board.hang_after = hang_after
        link.mem_write(1000, words)
        assert link.mem_read(1000, len(words)) == words
        assert link.resets == board.resets == 1 and board.opened == 2
    assert board.regs[0x300] == 1


def test_ft245_an_answer_that_is_fetched_later(board):
    """ask() sends at once what had been gathered; closing the link with an answer on its way loses nothing."""
    with hostlink.HostLink(link="ft245") as link:
        link.write(0x300, 5)
        values = link.ask([0x300])
        assert board.regs[0x300] == 5
        link.write(0x300, 6)
        assert values() == [5] and link.read(0x300) == 6
        link.ask([0x300])
        link.write(0x304, 9)
    assert board.regs[0x304] == 9


def test_ft245_hangs_with_commands_on_their_way(board):
    """Commands sent before may be lost with the block: the caller is told,
    and the link works again."""
    with hostlink.HostLink(link="ft245") as link:
        link.write(0x300, 1)
        board.hang_after = 3
        with pytest.raises(hostlink.LinkWasReset):
            link.mem_write(1000, [1] * 40000)
        assert 0x300 not in board.regs
        assert link.read(hostlink.LINKS) == 1
        link.mem_write(1000, [1, 2, 3])
        assert link.mem_read(1000, 3) == [1, 2, 3]
        assert link.resets == 1


def test_ft245_hangs_and_hangs_again(board, monkeypatch):
    """The second hang in a row is an error."""
    with hostlink.HostLink(link="ft245") as link:
        board.hang_after = 100
        real = Chip.reset_usb

        def again(self):
            real(self)
            board.hang_after = 100
        monkeypatch.setattr(Chip, "reset_usb", again)
        with pytest.raises(hostlink.LinkWasReset):
            link.mem_write(0, [1] * 40000)
        assert link.resets == 2
        board.hang_after = None


def test_ft245_a_reset_that_does_not_help(board, monkeypatch):
    """The error says so, and closing what is not there does not hide it. The
    same if it shows only at the end, when the last writes are to be confirmed."""
    def in_vain(self):
        self.open = False
        raise RuntimeError("no FT232H on the USB")
    monkeypatch.setattr(Chip, "reset_usb", in_vain)
    for last in (lambda link: link.read(0x300), lambda link: link.write(0x300, 1)):
        with pytest.raises(hostlink.HostLinkError, match="did not bring it back"):
            with hostlink.HostLink(link="ft245") as link:
                board.hang_after = 0
                last(link)
    assert board.closed == 0


@pytest.mark.parametrize("hangs_too", [False, True])
def test_ft245_after_a_killed_program(board, hangs_too):
    """What is sent first is lost then, on the board too: it must be nothing
    that matters. The same after a reset."""
    board.killed = True
    with hostlink.HostLink(link="ft245") as link:
        if hangs_too:
            link.read(hostlink.ID)
            board.hang_after = 1000
        link.mem_write(0, [1, 2, 3] * 10000)
        assert link.mem_read(0, 3) == [1, 2, 3]
        assert link.resets == hangs_too


def test_ft245_not_there(board, monkeypatch):
    """A design without the link: said at once, and the port is closed again."""
    monkeypatch.setattr(Board, "take", lambda self, data: None)
    monkeypatch.setattr(hostlink.HostLink, "_drain", lambda self: setattr(self.ser, "timeout", 0) or 0)
    with pytest.raises(hostlink.HostLinkError, match="nobody answers"):
        hostlink.HostLink(link="ft245")
    assert board.closed == 1 and board.resets == 0

    def none():
        raise OSError("no such device")
    monkeypatch.setattr(ft232h, "Ft232hPort", none)
    with pytest.raises(hostlink.HostLinkError, match="cannot open the FT232H"):
        hostlink.HostLink(link="ft245")


def test_ft245_an_fpga_that_does_not_take_is_no_hang(board, monkeypatch):
    with pytest.raises(hostlink.HostLinkError, match="does not take") as caught:
        with hostlink.HostLink(link="ft245") as link:
            def full(self, data):
                raise ft232h.NotTaken("nothing taken for 5 s")
            monkeypatch.setattr(Chip, "write", full)
            link.write_block(hostlink.MEM_DATA, [0] * 40000)
    assert not isinstance(caught.value, hostlink.LinkWasReset) and board.resets == 0


def test_a_write_timeout_and_a_hang_are_told_apart():
    """pyftdi turns every USB error into one of its own; only one in which
    nothing was taken, from a chip that still answers, is not a hang."""
    usb = pytest.importorskip("usb.core")
    from pyftdi.ftdi import FtdiError

    class Ftdi:
        def __init__(self, error, answers): self.error, self.answers = error, answers

        def write_data(self, _data):
            try:
                raise self.error
            except usb.USBError as error:
                raise FtdiError(f"UsbError: {error}") from None

        def poll_modem_status(self):
            if not self.answers:
                raise FtdiError("gone")

    chip = ft232h.Ft232h.__new__(ft232h.Ft232h)
    for error, answers, kind in [(usb.USBTimeoutError("timed out"), True, ft232h.NotTaken),
                                 (usb.USBTimeoutError("timed out"), False, ft232h.Hung),
                                 (usb.USBError("Input/Output Error"), True, ft232h.Hung)]:
        chip.ftdi = Ftdi(error, answers)
        with pytest.raises(kind):
            chip.write(b"abc")


def test_a_block_may_be_a_numpy_array(link):
    """The same bytes as from a list, also for one cut into several commands."""
    np = pytest.importorskip("numpy")
    values = np.random.default_rng(1).integers(0, 65536, hostlink.BLOCK_MAX + 100)
    sent = []
    link._send = sent.append
    link.write_block(hostlink.MEM_DATA, values.tolist())
    as_list, sent[:] = list(sent), []
    link.write_block(hostlink.MEM_DATA, values)
    link.write_block(hostlink.MEM_DATA, values.astype(np.uint16))
    assert len(as_list) == 2 and sent == as_list * 2
