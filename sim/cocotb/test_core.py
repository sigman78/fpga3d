"""cocotb test for the whole system: rtl/vgafpga_core.sv driven over its
serial line, with the SDRAM model behind the pin registers (sim/cocotb/tb_core.sv).

The test is the PC. It checks that the three register blocks answer at their
addresses, that memory accesses work through the extra register stages of the
board's pins, and that the memory self-test passes on a good memory, reports a
broken data line correctly, and keeps the PC's own accesses waiting meanwhile.
Every test ends by checking that the SDRAM model saw no rule broken.
"""

from pathlib import Path

import cocotb
import cocotb.utils
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, Timer
from cocotb_tools.runner import get_runner

from serial_pc import SerialPc

ROOT = Path(__file__).resolve().parents[2]

CLK_HZ = 100_000_000
CLK_NS = 10
BIT_NS = 1000

ID, SCRATCH, BUTTONS, FRAMES = 0x0000, 0x0004, 0x000C, 0x0010
MEM_ADDR, MEM_DATA, MEM_STATUS = 0x0100, 0x0104, 0x0108
BIST_CTRL, BIST_END, BIST_SEED, BIST_ERRORS, BIST_ADDR, BIST_DATA = (
    0x0200, 0x0204, 0x0208, 0x020C, 0x0210, 0x0214)
ID_VALUE = 0x5647_0001
RUNNING, FINISHED, FAILED = 1, 2, 4


def lfsr_next(v):
    """One step of the self-test's sequence, as in rtl/mem/mem_bist.sv."""
    return (v >> 1) ^ (0xB400 if v & 1 else 0)


def sequence(seed, count):
    out, v = [], seed
    for _ in range(count):
        out.append(v)
        v = lfsr_next(v)
    return out


async def start(dut):
    cocotb.start_soon(Clock(dut.clk, CLK_NS, unit="ns").start())
    dut.rst.value = 1
    dut.buttons.value = 0
    dut.video_vsync.value = 0
    dut.fault_stuck0.value = 0
    pc = SerialPc(dut.uart_rxd, dut.uart_txd, BIT_NS)
    pc.start_receiver()
    await ClockCycles(dut.clk, 3)
    await FallingEdge(dut.clk)
    dut.rst.value = 0
    await Timer(3, unit="ns")  # serial bits at an odd phase to the clock

    # The SDRAM takes 200 us to start up.
    for _ in range(10):
        if await pc.read(MEM_STATUS) & 1:
            break
    else:
        raise AssertionError("memory never became ready")
    return pc


async def mem_write(pc, addr, words):
    await pc.write(MEM_ADDR, addr)
    for w in words:
        await pc.write(MEM_DATA, w)


async def mem_read(pc, addr, count):
    await pc.write(MEM_ADDR, addr)
    return [await pc.read(MEM_DATA) for _ in range(count)]


async def run_bist(pc, end, seed):
    """Run the self-test and return its final BIST_CTRL value."""
    await pc.write(BIST_END, end)
    await pc.write(BIST_SEED, seed)
    await pc.write(BIST_CTRL, 1)
    seen_running = False
    for _ in range(200):
        ctrl = await pc.read(BIST_CTRL)
        if ctrl & RUNNING:
            seen_running = True
            assert not ctrl & FINISHED
        else:
            assert ctrl & FINISHED
            assert seen_running, "the run was over before the first look"
            return ctrl
    raise AssertionError("self-test never finished")


def no_model_errors(dut):
    assert int(dut.model_errors.value) == 0, "the SDRAM model saw a rule broken"


@cocotb.test()
async def registers_answer(dut):
    pc = await start(dut)
    assert await pc.read(ID) == ID_VALUE
    await pc.write(SCRATCH, 0x1234ABCD)
    assert await pc.read(SCRATCH) == 0x1234ABCD
    assert await pc.read(0x0300) == 0  # nothing there

    dut.buttons.value = 0b0100101
    assert await pc.read(BUTTONS) == 0b0100101

    # Frame pulses come from another clock: here 640 ns long, at no fixed
    # phase to ours. Each must be counted once.
    before = await pc.read(FRAMES)
    for i in range(7):
        await Timer(1003 + 7 * i, unit="ns")
        dut.video_vsync.value = 1
        await Timer(640, unit="ns")
        dut.video_vsync.value = 0
    await Timer(100, unit="ns")
    assert await pc.read(FRAMES) == before + 7

    # Self-test registers before any run.
    assert await pc.read(BIST_CTRL) == 0
    assert await pc.read(BIST_END) == 1 << 24
    assert await pc.read(BIST_SEED) == 0xACE1
    no_model_errors(dut)


@cocotb.test()
async def memory_through_pin_registers(dut):
    pc = await start(dut)
    cells = {0x000000: 0x1111, 0x000001: 0x2222, 0x0001FF: 0x3333, 0x000200: 0x4444,
             0x3FFFFF: 0x5555, 0x400000: 0x6666, 0xFFFFFF: 0xA5C3, 0xABCDEF: 0x0F1E}
    for addr, value in cells.items():
        await mem_write(pc, addr, [value])
    for addr, value in cells.items():
        assert await mem_read(pc, addr, 1) == [value], f"address {addr:#08x}"

    block = [(0x9E37 * (i + 1)) & 0xFFFF for i in range(12)]
    await mem_write(pc, 0x123450, block)
    assert await mem_read(pc, 0x123450, len(block)) == block
    no_model_errors(dut)


@cocotb.test()
async def memory_in_blocks(dut):
    """Block commands on the memory data register: one memory word per value."""
    pc = await start(dut)
    block = [(0x6C8F * (i + 3)) & 0xFFFF for i in range(40)]
    await pc.write(MEM_ADDR, 0x0FFFF0)  # crosses a row boundary
    await pc.write_block(MEM_DATA, block)
    assert await pc.read(MEM_ADDR) == 0x0FFFF0 + len(block)

    await pc.write(MEM_ADDR, 0x0FFFF0)
    assert await pc.read_block(MEM_DATA, len(block)) == block
    # Word by word gives the same, and the blocks touched nothing around them.
    assert await mem_read(pc, 0x0FFFF0 + 7, 2) == block[7:9]
    await mem_write(pc, 0x0FFFF0 - 1, [0x1234])
    await mem_write(pc, 0x0FFFF0 + len(block), [0x5678])
    await pc.write(MEM_ADDR, 0x0FFFF0 - 1)
    assert await pc.read_block(MEM_DATA, len(block) + 2) == [0x1234] + block + [0x5678]
    no_model_errors(dut)


@cocotb.test()
async def self_test_passes(dut):
    pc = await start(dut)
    end, seed = 1500, 0xBEEF
    ctrl = await run_bist(pc, end, seed)
    assert ctrl == FINISHED
    assert await pc.read(BIST_ERRORS) == 0

    # The memory now holds the sequence, and nothing beyond its end was touched.
    want = sequence(seed, end)
    assert await mem_read(pc, 0, 6) == want[:6]
    assert await mem_read(pc, end - 3, 3) == want[-3:]
    await mem_write(pc, end, [0x7777])
    ctrl = await run_bist(pc, end, 0x0001)
    assert ctrl == FINISHED
    assert await mem_read(pc, end, 1) == [0x7777]
    assert await mem_read(pc, end - 1, 1) == [sequence(0x0001, end)[-1]]
    no_model_errors(dut)


@cocotb.test()
async def self_test_finds_a_broken_data_line(dut):
    pc = await start(dut)
    end, seed, line = 1200, 0xACE1, 5
    dut.fault_stuck0.value = 1 << line
    ctrl = await run_bist(pc, end, seed)
    assert ctrl == FINISHED | FAILED

    want = sequence(seed, end)
    wrong = [i for i, v in enumerate(want) if v & (1 << line)]
    assert await pc.read(BIST_ERRORS) == len(wrong)
    assert await pc.read(BIST_ADDR) == wrong[0]
    expected = want[wrong[0]]
    assert await pc.read(BIST_DATA) == (expected << 16) | (expected & ~(1 << line))

    # Repaired, the next run is clean and the old report is gone.
    dut.fault_stuck0.value = 0
    ctrl = await run_bist(pc, end, seed)
    assert ctrl == FINISHED
    assert await pc.read(BIST_ERRORS) == 0
    no_model_errors(dut)


@cocotb.test()
async def pc_access_waits_for_self_test(dut):
    pc = await start(dut)
    end = 12000  # about 2 ms: 12000 words written and read at 8 clocks each
    await pc.write(BIST_END, end)
    await pc.write(BIST_CTRL, 1)

    # Settings cannot be changed and a second start is ignored during a run.
    await pc.write(BIST_END, 5)
    await pc.write(BIST_CTRL, 1)

    # A memory access from the PC is held until the run is over, then done.
    # The commands sent behind it wait in the host port's FIFO, so the answer
    # to the next read comes about 2 ms later instead of at once.
    await mem_write(pc, end + 100, [0xC0DE])
    sent_at = cocotb.utils.get_sim_time("ns")
    assert await pc.read(BIST_CTRL, timeout_bits=4000) == FINISHED
    waited_ns = cocotb.utils.get_sim_time("ns") - sent_at
    assert 1_000_000 < waited_ns < 2_500_000, f"waited {waited_ns} ns"
    assert await pc.read(BIST_ERRORS) == 0
    assert await pc.read(BIST_END) == end
    assert await mem_read(pc, end + 100, 1) == [0xC0DE]
    assert await mem_read(pc, end - 1, 1) == [sequence(0xACE1, end)[-1]]
    no_model_errors(dut)


def test_core():
    build_dir = ROOT / "build" / "cocotb" / "core"
    rtl = ROOT / "rtl"
    runner = get_runner("verilator")
    runner.build(
        sources=[
            ROOT / "sim" / "cocotb" / "tb_core.sv",
            ROOT / "sim" / "models" / "sdram_model.sv",
            rtl / "vgafpga_core.sv",
            rtl / "host" / "host_uart.sv",
            rtl / "host" / "host_bridge.sv",
            rtl / "host" / "sys_regs.sv",
            rtl / "uart" / "uart_rx.sv",
            rtl / "uart" / "uart_tx.sv",
            rtl / "common" / "fifo_sync.sv",
            rtl / "common" / "pipe_reg.sv",
            rtl / "common" / "sync_ff.sv",
            rtl / "mem" / "mem_regs.sv",
            rtl / "mem" / "mem_bist.sv",
            rtl / "mem" / "sdram_ctrl.sv",
        ],
        hdl_toplevel="tb_core",
        build_args=["-Wall"],
        build_dir=build_dir,
        always=True,
        timescale=("1ns", "1ps"),
    )
    runner.test(
        hdl_toplevel="tb_core",
        test_module="test_core",
        build_dir=build_dir,
        test_dir=build_dir,
    )
