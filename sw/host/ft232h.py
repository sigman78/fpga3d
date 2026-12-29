"""The FT232H breakout from the PC: in synchronous FIFO mode, through pyftdi.

Two classes: Ft232h, the chip (used by ft245_test.py for the loopback design), and
Ft232hPort, which behaves as a serial.Serial does, for hostlink.py. How it is
wired and set up is in docs/ft232h-link.md.
"""

import time

URL = "ftdi://ftdi:232h/1"     # as pyftdi names it; the ULX3S's own USB chip is another type
CHUNK = 65536
WRITE_TIMEOUT_MS = 5000        # nothing taken for this long: nobody takes it


class Hung(Exception):
    """The FT232H does not answer on the USB any more. Only a USB reset helps."""


class NotTaken(Exception):
    """The FT232H is well, but full, and the FPGA does not empty it."""


class Ft232h:
    """The FT232H in synchronous FIFO mode, through pyftdi: write(data) and
    read(). One thread may write while another reads."""

    def __init__(self, url=URL):
        from pyftdi.ftdi import Ftdi
        self.url = url
        self.ftdi = ftdi = Ftdi()
        try:
            ftdi.open_from_url(url)
            ftdi.set_bitmode(0xFF, Ftdi.BitMode.RESET)
        except Exception:  # noqa: BLE001 (hung since an earlier program: it says so in many ways)
            self.reset_usb()
            self.ftdi = ftdi = Ftdi()
            ftdi.open_from_url(url)
            ftdi.set_bitmode(0xFF, Ftdi.BitMode.RESET)
        time.sleep(0.01)
        ftdi.set_bitmode(0xFF, Ftdi.BitMode.SYNCFF)     # the clock runs from here on
        # AN_130's settings, but for the latency.
        ftdi.set_latency_timer(1)       # ms; a register read takes this long
        ftdi.read_data_set_chunksize(16384)
        ftdi.write_data_set_chunksize(CHUNK)
        ftdi.set_flowctrl("hw")
        ftdi.timeouts = (WRITE_TIMEOUT_MS, WRITE_TIMEOUT_MS)
        self.purge()

    def reset_usb(self):
        """Bring a hung FT232H back: a USB reset, which is as good as pulling
        its plug. This object is of no use afterwards; make a new one."""
        import usb.core
        try:
            self.ftdi.close()
        except Exception:  # noqa: BLE001 (it is hung)
            pass
        device = usb.core.find(idVendor=0x0403, idProduct=0x6014)
        if device is None:
            raise RuntimeError("no FT232H on the USB: pull its plug and put it back")
        device.reset()
        time.sleep(1.5)

    @staticmethod
    def _usb(call, *args):
        try:
            return call(*args)
        except OSError as error:       # pyftdi's and pyusb's errors are both of this kind
            raise Hung(f"{type(error).__name__}: {error}") from error

    def purge(self):
        self._usb(self.ftdi.purge_buffers)

    def write(self, data):
        """Returns when the FT232H has all of it. NotTaken if nothing at all
        goes any more for WRITE_TIMEOUT_MS though the chip answers."""
        import usb.core
        try:
            self.ftdi.write_data(data)
        except OSError as error:
            # pyftdi makes its own error of pyusb's; the first is its context.
            if isinstance(error.__context__, usb.core.USBTimeoutError) and self._answers():
                raise NotTaken(f"nothing taken for {WRITE_TIMEOUT_MS / 1000:.0f} s") from error
            raise Hung(f"{type(error).__name__}: {error}") from error

    def _answers(self):
        try:
            self.ftdi.poll_modem_status()
            return True
        except OSError:
            return False

    def read(self, count=CHUNK):
        """What has arrived, maybe nothing, `count` bytes at most; does not
        wait longer than the latency timer."""
        return bytes(self._usb(self.ftdi.read_data, count))

    def wake(self):
        """Send one zero byte and wait a little. After a program was killed while
        it was sending, what the next one sends first is lost, in more than
        half of the cases: everything of the first milliseconds, and nothing after
        that. (Measured; why is not known. Purging and switching the
        mode off and on do not help, and the USB's packet numbers are not it.) So the first thing
        sent must be something that does not matter."""
        self.write(b"\0")
        time.sleep(0.01)

    def close(self):
        from pyftdi.ftdi import Ftdi
        self.ftdi.set_bitmode(0xFF, Ftdi.BitMode.RESET)  # the clock stops
        self.ftdi.close()


class Ft232hPort:
    """The part of serial.Serial that hostlink.py uses, over an Ft232h.

    What is written is gathered here and goes out when something is read, at
    flush(), or when GATHER bytes have come together: every write to the USB
    costs about an eighth of a millisecond, however short, and the drawing
    libraries send a command at a time. (The kernel does this for a serial
    port.)"""

    GATHER = 4096           # not more: the FPGA is to begin with a frame while the PC still works on the rest of it

    def __init__(self, url=URL, chip=Ft232h):
        self.url, self._open = url, chip
        self.chip = chip(url)
        self.timeout = 1.0
        self.gathered = bytearray()

    def write(self, data):
        self.gathered += data
        if len(self.gathered) >= self.GATHER:
            self.flush()

    def flush(self):
        # Taken out first: what a failed write leaves is not sent again, since
        # nobody knows how much of it went.
        data, self.gathered = bytes(self.gathered), bytearray()
        if data:
            self.chip.write(data)

    def read(self, count):
        """`count` bytes; fewer if they have not come within `timeout`."""
        self.flush()
        got = bytearray()
        until = time.monotonic() + self.timeout
        while len(got) < count:
            part = self.chip.read(count - len(got))
            got += part
            if not part and time.monotonic() > until:
                break
        return bytes(got)

    def wake(self):
        self.chip.wake()

    def reset(self):
        """After Hung: a USB reset and the mode on again. What was on its way is lost."""
        self.gathered.clear()
        self.chip.reset_usb()
        self.chip = self._open(self.url)

    def close(self):
        try:
            self.chip.close()
        except Exception:  # noqa: BLE001 (it is gone: the error that said so must not be hidden by this one)
            pass
