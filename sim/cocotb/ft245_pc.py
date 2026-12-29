"""The PC end of the FT232H link for cocotb tests: the same commands as over
the serial line (serial_pc.py), as bytes offered to and taken from the model
of the FT232H (sim/models/ft232h_model.sv).
"""

import random

import cocotb
from cocotb.triggers import Event, FallingEdge, First, RisingEdge, Timer

from serial_pc import SerialPc


def idle(dut):
    """The PC's side of the FT232H with no program running."""
    for pin in (dut.run, dut.pc_out_data, dut.pc_out_valid, dut.pc_in_ready, dut.gap_rx, dut.gap_tx):
        pin.value = 0


class Ft245Pc(SerialPc):
    def __init__(self, dut, seed=1):
        self.dut = dut
        self.bit_ns = 200           # the step of the waits in SerialPc
        self.received = []
        self.out = bytearray()      # what has still to go into the FT232H
        self.sent = 0               # bytes, since the start
        self.more = Event()         # there is something in it
        self.taking = True          # False: the PC does not fetch what comes back
        self.rng = random.Random(seed)

    def start_receiver(self):
        """The mode on: the clock runs from here on."""
        self.dut.run.value = 1
        self.dut.gap_rx.value = 20  # RXF# and TXE# go high in the middle of a burst now and then
        self.dut.gap_tx.value = 20
        cocotb.start_soon(self._both())

    async def _both(self):
        dut, offered = self.dut, False
        while True:
            # (A byte offered is taken at the clock's next rising edge: not before that.)
            if not offered and not self.out and self.taking and not int(dut.pc_in_valid.value):
                # Nothing to do: sleep, which saves most of the simulation's time.
                dut.pc_out_valid.value = 0
                dut.pc_in_ready.value = 0
                self.more.clear()
                await First(RisingEdge(dut.pc_in_valid), self.more.wait())
            await FallingEdge(dut.clkout)
            offered = bool(self.out)
            dut.pc_out_valid.value = int(offered)
            if offered:
                dut.pc_out_data.value = self.out[0]
                if int(dut.pc_out_ready.value):
                    del self.out[0]
            dut.pc_in_ready.value = int(self.taking)
            if self.taking and int(dut.pc_in_valid.value):
                self.received.append(int(dut.pc_in_data.value))

    async def send(self, data):
        """Returns when the FT232H has all of it, as a write on the PC does."""
        self.sent += len(data)
        self.out += data
        self.more.set()
        while self.out:
            await Timer(self.bit_ns, unit="ns")
