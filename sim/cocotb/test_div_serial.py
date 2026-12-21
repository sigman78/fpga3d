"""cocotb test for rtl/common/div_serial.sv, the divider that takes a clock
for each bit of the quotient.

The proof (formal/div_serial.sby) says what a result is, for any widths. This
test runs the module at the sizes the design uses or will use, 33 by 16
bits with 17 bits of quotient (an edge of a triangle: docs/edge-setup.md),
64 by 32 with 32, and 100 by 32 with 68 of which a start with `skip` leaves
34 out (an attribute: docs/attribute-setup.md), and looks at what a proof of
the module cannot: that
the numbers are Python's own quotient and remainder, and, at the edge's
size, that the divisions an edge needs give the words the reference model
(sim/models/raster_model.py, edge_words) has for it.

When things happen is checked in every division: busy for as many clocks as
the quotient has bits (fewer by SKIP after a start with `skip`), then `done`
for one, and the result stays.
"""

import os
import random
import sys
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge
from cocotb_tools.runner import get_runner

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "sim" / "models"))

import raster_model as rm  # noqa: E402


async def reset(dut):
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    dut.start.value = 0
    dut.rst.value = 1
    for _ in range(3):
        await FallingEdge(dut.clk)
    dut.rst.value = 0
    await FallingEdge(dut.clk)
    assert not int(dut.busy.value) and not int(dut.done.value)


SKIP = int(os.environ.get("DIV_SKIP", "0"))        # the module's parameter: run() below sets both


def widths(dut):
    return len(dut.quotient), len(dut.divisor)


def may_skip(dut, dividend, divisor):
    """Whether these numbers may start with `skip`: the quotient fits the
    bits that are left."""
    return SKIP > 0 and dividend < divisor << (widths(dut)[0] - SKIP)


async def divide(dut, dividend, divisor, then=None, idle=0, skip=False, then_skip=False):
    """One division, from the clock of `start` to the clock of `done`,
    checked clock by clock. `then`: the next division's numbers, to start
    in the clock of `done` (returns with that one started). `idle`: clocks
    to wait after `done`, in which the result must stay. `skip`: start it
    the short way (`then_skip`: the next one); a division that was started
    by the one before is as that one said."""
    qw, _dw = widths(dut)
    if not int(dut.start.value):                      # (else: started by the division before)
        dut.start.value = 1
        dut.skip.value = int(skip)
        dut.dividend.value = dividend
        dut.divisor.value = divisor
        await FallingEdge(dut.clk)
    else:
        skip = bool(int(dut.skip.value))
    dut.start.value = 0
    dut.skip.value = 0
    dut.dividend.value = 0                             # the module has taken them: these must not matter
    dut.divisor.value = 0
    qw -= SKIP if skip else 0
    for clock in range(qw):
        assert int(dut.busy.value) and not int(dut.done.value), f"clock {clock + 1} of {dividend} / {divisor}"
        await FallingEdge(dut.clk)
    result = int(dut.quotient.value), int(dut.remainder.value)
    assert not int(dut.busy.value) and int(dut.done.value), f"{dividend} / {divisor}: no `done` after {qw} clocks"
    assert result == divmod(dividend, divisor), f"{dividend} / {divisor}: {result}"
    if then is not None:
        dut.start.value = 1
        dut.skip.value = int(then_skip)
        dut.dividend.value, dut.divisor.value = then
        await FallingEdge(dut.clk)
        return result
    for _ in range(idle):
        await FallingEdge(dut.clk)
        assert not int(dut.busy.value) and not int(dut.done.value)
        assert (int(dut.quotient.value), int(dut.remainder.value)) == result, "the result did not stay"
    return result


def numbers(rng, qw, dw, count):
    """Pairs (dividend, divisor) that the module allows: the ends of what
    the widths hold, and random ones of every size."""
    top = (1 << dw) - 1
    pairs = [(0, 1), (0, top), ((1 << qw) - 1, 1), (top * (1 << qw) - 1, top),                   # the largest of everything
             (top, top), (top - 1, top), (top + 1, top), (1 << (qw + dw - 1), top), (1, 1), (1, 2)]
    pairs += [((1 << qw) * d - 1, d) for d in (1, 2, 3, 1 << (dw - 1), top - 1)]              # quotient all ones, the largest remainder
    pairs += [((1 << k) * d, d) for k in range(qw) for d in (1, 3, top)]                      # a single 1 in the quotient
    while len(pairs) < count:
        divisor = rng.choice([rng.randint(1, top), rng.randint(1, 1 << rng.randint(1, dw)) & top or 1, top - rng.randint(0, 3)])
        quotient = rng.choice([rng.getrandbits(qw), rng.getrandbits(rng.randint(1, qw)), (1 << qw) - 1 - rng.getrandbits(3)])
        pairs.append((quotient * divisor + rng.randrange(divisor), divisor))
    for dividend, divisor in pairs:
        assert 0 < divisor <= top and 0 <= dividend < divisor << qw
    return pairs


@cocotb.test()
async def quotient_and_remainder(dut):
    await reset(dut)
    qw, dw = widths(dut)
    rng = random.Random(1)
    pairs = numbers(rng, qw, dw, 3000)
    if SKIP:
        # Quotients at the ends of what the short way holds, with the largest
        # remainder, and one more than its largest (the long way only).
        top, short = (1 << dw) - 1, 1 << (qw - SKIP)
        pairs += [(short * d - 1, d) for d in (1, 2, 3, top)] + [(short * d, d) for d in (1, 3, top)]
        for _ in range(1500):                          # and many that fit it, of every size
            divisor = rng.choice([rng.randint(1, top), rng.randint(1, 1 << rng.randint(1, dw)) & top or 1])
            quotient = rng.choice([rng.randrange(short), rng.getrandbits(rng.randint(1, qw - SKIP)), short - 1 - rng.getrandbits(2)])
            pairs.append((quotient * divisor + rng.randrange(divisor), divisor))
        rng.shuffle(pairs)
    quotients, remainders = set(), set()
    ways = {False: 0, True: 0}
    for n, (dividend, divisor) in enumerate(pairs):
        # One in three starts in the clock in which the one before is done.
        # Three in four of those that may take the short way.
        then = pairs[n + 1] if n + 1 < len(pairs) and rng.random() < 0.33 else None
        skip = may_skip(dut, dividend, divisor) and rng.random() < 0.75
        then_skip = then is not None and may_skip(dut, *then) and rng.random() < 0.75
        ways[bool(int(dut.skip.value)) if int(dut.start.value) else skip] += 1
        q, r = await divide(dut, dividend, divisor, then, idle=0 if then else rng.choice([0, 0, 1, 5]), skip=skip, then_skip=then_skip)
        quotients.add(q)
        remainders.add(r)
    assert {0, (1 << qw) - 1} <= quotients and {0, (1 << dw) - 2} <= remainders      # the test did reach the ends
    if SKIP:
        assert ways[True] > 800 and ways[False] > 800, ways
        assert (1 << (qw - SKIP)) - 1 in quotients
        dut._log.info(f"{ways[True]} divisions the short way ({qw - SKIP} clocks), {ways[False]} the long way ({qw})")


@cocotb.test()
async def the_divisions_of_an_edge(dut):
    """At the edge's size only: an edge's x and remainder, and its step and
    n, from two divisions of numbers made positive by adding dy * 65536, as
    edge setup is to do it; against the model's words for that edge."""
    qw, dw = widths(dut)
    if (qw, dw) != (17, 16):
        return
    await reset(dut)
    rng = random.Random(2)
    limit = 32767
    edges = 0
    while edges < 1500:
        kind = rng.randrange(3)
        if kind == 0:
            a, b = [(rng.randint(-limit, limit), rng.randint(-limit, limit)) for _ in range(2)]
        elif kind == 1:
            a, b = [(rng.randint(-200, 6000), rng.randint(-200, 4000)) for _ in range(2)]
        else:
            a = (rng.choice([-limit, limit]), rng.randint(-limit, limit - 40))
            b = (rng.choice([-limit, limit]), a[1] + rng.randint(1, 40))
        if a[1] > b[1]:
            a, b = b, a
        row = max(rm.first_row(a[1]), 0)
        if a[1] == b[1] or row >= min(rm.first_row(b[1]), 1024):
            continue                                   # an edge without a row is not worked out
        dx, dy = b[0] - a[0], b[1] - a[1]
        p = (a[0] - 8) * dy + dx * (16 * row + 8 - a[1]) + 16 * dy - 1
        x, e = await divide(dut, (p >> 4) + (dy << 16), dy)
        step, n = await divide(dut, dx + (dy << 16), dy)
        assert [x & 0xFFFF, step & 0xFFFF, e, n, dy] == rm.edge_words(a, b, row), (a, b, row)
        edges += 1


@cocotb.test()
async def reset_in_the_middle(dut):
    """A reset during a division ends it without `done`; the next division
    is as any other."""
    await reset(dut)
    qw, dw = widths(dut)
    for at in (1, qw // 2, qw):
        dut.start.value = 1
        dut.skip.value = 0
        dut.dividend.value = (1 << qw) - 1
        dut.divisor.value = 1
        await FallingEdge(dut.clk)
        dut.start.value = 0
        for _ in range(at - 1):
            await FallingEdge(dut.clk)
        assert int(dut.busy.value)
        dut.rst.value = 1
        await FallingEdge(dut.clk)
        dut.rst.value = 0
        for _ in range(qw + 3):
            assert not int(dut.busy.value) and not int(dut.done.value)
            await FallingEdge(dut.clk)
        assert await divide(dut, 1000 % (1 << dw), 7) == divmod(1000 % (1 << dw), 7)


def run(name, qw, dw, skip=0):
    sim = get_runner("verilator")
    build_dir = ROOT / "build" / "cocotb" / name
    sim.build(
        sources=[ROOT / "rtl" / "common" / "div_serial.sv", ROOT / "rtl" / "common" / "promise.sv"],
        hdl_toplevel="div_serial",
        parameters={"QW": qw, "DW": dw, "SKIP": skip},
        build_dir=build_dir,
        build_args=["--timing", "-Wall", "-Wno-fatal"],
        always=True,
    )
    sim.test(hdl_toplevel="div_serial", test_module="test_div_serial", build_dir=build_dir, test_dir=build_dir,
             extra_env={"DIV_SKIP": str(skip)})


def test_div_serial_edge():
    run("div_serial_edge", 17, 16)


def test_div_serial_wide():
    run("div_serial_wide", 32, 32)


def test_div_serial_values():
    run("div_serial_values", 68, 32, skip=34)


def test_div_serial_small_skip():
    run("div_serial_small_skip", 9, 5, skip=4)
