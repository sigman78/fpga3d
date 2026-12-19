"""The PC end of the host link for cocotb tests, at the level of serial bits.

Sends command bytes on the design's receive line and decodes what comes back
on its transmit line. The protocol is described in rtl/host/host_bridge.sv.
"""

import cocotb
from cocotb.triggers import FallingEdge, Timer


class SerialPc:
    def __init__(self, rxd, txd, bit_ns=1000):
        self.rxd = rxd          # the design's serial input: we drive it
        self.txd = txd          # the design's serial output: we decode it
        self.bit_ns = bit_ns
        self.received = []

    def start_receiver(self):
        self.rxd.value = 1
        cocotb.start_soon(self._receive())

    async def _receive(self):
        txd, bit_ns = self.txd, self.bit_ns
        while True:
            await FallingEdge(txd)
            await Timer(bit_ns // 2, unit="ns")
            assert int(txd.value) == 0, "start bit"
            byte = 0
            for i in range(8):
                await Timer(bit_ns, unit="ns")
                byte |= int(txd.value) << i
            await Timer(bit_ns, unit="ns")
            assert int(txd.value) == 1, "stop bit"
            self.received.append(byte)

    async def send(self, data):
        for byte in data:
            for level in [0] + [(byte >> i) & 1 for i in range(8)] + [1]:
                self.rxd.value = level
                await Timer(self.bit_ns, unit="ns")

    async def write(self, addr, value):
        await self.send(bytes([0x57]) + addr.to_bytes(2, "little") + value.to_bytes(4, "little"))

    async def read(self, addr, timeout_us=100):
        """Read a register; give up if the 4 reply bytes are not all there
        `timeout_us` microseconds after the command went out. (The design
        takes its time in clocks, whatever the baud rate, so the wait is in
        time and not in bits.)"""
        self.received.clear()
        await self.send(bytes([0x52]) + addr.to_bytes(2, "little"))
        for _ in range(timeout_us * 1000 // self.bit_ns + 1):
            if len(self.received) >= 4:
                break
            await Timer(self.bit_ns, unit="ns")
        assert len(self.received) == 4, f"reply was {len(self.received)} bytes"
        return int.from_bytes(bytes(self.received), "little")

    async def write_block(self, addr, values):
        await self.send(bytes([0x77]) + addr.to_bytes(2, "little") + (len(values) - 1).to_bytes(2, "little")
                        + b"".join(v.to_bytes(2, "little") for v in values))

    async def read_block(self, addr, count, timeout_us=100):
        """Read one register `count` times; returns the low 16 bits of each."""
        self.received.clear()
        await self.send(bytes([0x72]) + addr.to_bytes(2, "little") + (count - 1).to_bytes(2, "little"))
        for _ in range(timeout_us * 1000 // self.bit_ns + 20 * count):
            if len(self.received) >= 2 * count:
                break
            await Timer(self.bit_ns, unit="ns")
        assert len(self.received) == 2 * count, f"reply was {len(self.received)} bytes"
        raw = bytes(self.received)
        return [int.from_bytes(raw[i : i + 2], "little") for i in range(0, len(raw), 2)]

    async def wait_quiet(self, quiet_ns):
        """What the PC does after an error: wait until nothing has come back
        for `quiet_ns`, and discard what did come back. Returns the number of
        bytes discarded."""
        while True:
            before = len(self.received)
            await Timer(quiet_ns, unit="ns")
            if len(self.received) == before:
                break
        self.received.clear()
        return before
