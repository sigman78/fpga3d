#!/usr/bin/env python3
"""Do the FT232H link's pins come out of place and route as they were meant to,
and what timing does that give?

nextpnr does not time a pin against the chip outside: its report says nothing
about RD#, WR# or the data pins, and neither passes nor fails them. But with
the last register before a pin (and the first after it) in the pin's own cell,
there is nothing left to place or to route between the two, and the time is
the datasheet's, for every seed and every design. So this script reads the
finished configuration (nextpnr's --textcfg, what the bitstream is made of)
and checks for every pin of boards/ulx3s/ft245.lpf:

  outputs   the register is in the pin cell; drive and slew rate as in the .lpf
  inputs    the register is in the pin cell; the input delay is what was asked for

and prints the margins that follow, by the arithmetic of docs/ft232h-link.md.
Used by `make loop`:

    python scripts/ft245_pins.py --lpf boards/ulx3s/ft245.lpf --delay 32 build/loop/*.config
"""

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
IODB = ROOT / ".tools/oss-cad-suite/share/trellis/database/ECP5/LFE5U-85F/iodb.json"
PACKAGE = "CABGA381"

OUTPUTS = ["ft_rd_n", "ft_wr_n", "ft_oe_n"] + [f"ft_data[{i}]" for i in range(8)]
INPUTS = ["ft_rxf_n", "ft_txe_n"] + [f"ft_data[{i}]" for i in range(8)]

# Nanoseconds. The FT232H's are the datasheet's table 4.1 as docs/ft232h-link.md
# has it; the ECP5's are table 3.22 (FPGA-DS-02012), speed grade 6, a register
# in the pin cell clocked from a primary clock pin without a PLL, all measured
# at the FPGA's pins, so with the clock's way through the chip in them.
PERIOD = 1000 / 60
FT_OUT_MAX, FT_OUT_MIN = 9.0, 0.0     # CLKOUT to RXF#, TXE#, data
FT_SETUP, FT_HOLD = 7.5, 0.0          # RD#, WR#, OE#, data to CLKOUT
ECP5_CO = 6.8                         # clock pin to output pin, at most
ECP5_SETUP_DEL, ECP5_HOLD_DEL = 1.46, 0.0   # with Lattice's own input delay
ECP5_HOLD = 3.3                       # without it
WIRE = 0.6                            # ten centimetres, one way: an estimate


def balls(lpf):
    found = re.findall(r'^\s*LOCATE COMP "([^"]+)"\s+SITE "([^"]+)"', lpf.read_text(), re.M)
    drive = {name: line for name, line in re.findall(r'^\s*IOBUF PORT "([^"]+)"([^;]*);', lpf.read_text(), re.M)}
    return (dict(found), {name: int(m.group(1)) for name, line in drive.items() if (m := re.search(r"DRIVE=(\d+)", line))},
            {name: m.group(1) for name, line in drive.items() if (m := re.search(r"SLEWRATE=(\w+)", line))})


def settings(config):
    """tile -> {setting: value}, from nextpnr's text configuration."""
    tiles, tile = {}, None
    for line in config.read_text().splitlines():
        if line.startswith(".tile "):
            tile = tiles.setdefault(line.split()[1], {})
        elif tile is not None and line.startswith(("enum: ", "word: ")):
            _kind, name, value = line.split(None, 2)
            tile[name] = value
        elif not line:
            tile = None
    return tiles


def pin(tiles, place):
    """The settings of one pin on the chip's top edge: of its buffer and of the
    registers beside it. Two pins, A and B, share a site; B's are a tile on."""
    assert place["row"] == 0, "only the top edge's tiles are known to this script"
    letter = place["pio"]
    half = "AB".index(letter)
    col = place["col"] + half
    out = {}
    for tile, prefix in [(f"MIB_R0C{col}:PIOT{half}", f"PIO{letter}."), (f"MIB_R1C{col}:PICT{half}", f"IOLOGIC{letter}.")]:
        for name, value in tiles.get(tile, {}).items():
            if name.startswith(prefix):
                out[name[len(prefix):]] = value
    return out


def check(config, sites, drives, slews, delay):
    places = json.loads(IODB.read_text())["packages"][PACKAGE]
    tiles = settings(config)
    wrong = []
    for name in OUTPUTS:
        got = pin(tiles, places[sites[name]])
        if got.get("OUTREG.OUTREGMODE") != "FF":
            wrong.append(f"{name}: its output register is not in the pin cell")
        if got.get("SLEWRATE", "SLOW") != slews[name]:
            wrong.append(f"{name}: slew rate {got.get('SLEWRATE', 'SLOW')}, not {slews[name]}")
        if got.get("DRIVE") != str(drives[name]):
            wrong.append(f"{name}: drive {got.get('DRIVE')} mA, not {drives[name]}")
    for name in INPUTS:
        got = pin(tiles, places[sites[name]])
        if got.get("FF.INREGMODE") != "FF":
            wrong.append(f"{name}: its input register is not in the pin cell")
        steps = int(got.get("DELAY.DEL_VALUE", "0"), 2)
        if steps != delay:
            wrong.append(f"{name}: input delay {steps} steps, not {delay}")
    return wrong


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("configs", nargs="+", type=Path)
    parser.add_argument("--lpf", type=Path, required=True)
    parser.add_argument("--delay", type=int, required=True)
    args = parser.parse_args()
    sites, drives, slews = balls(args.lpf)
    failed = False
    for config in args.configs:
        for line in (wrong := check(config, sites, drives, slews, args.delay)):
            print(f"{config}: {line}")
        failed |= bool(wrong)
        log = config.with_suffix(".log")
        if log.exists():
            speeds = dict(re.findall(r"Max frequency for clock\s+'([^']+)': ([\d.]+) MHz", log.read_text()))
            print(f"{config}: pins {'WRONG' if wrong else 'ok'}; " + ", ".join(
                f"{'FT232H clock' if 'ft_clk' in name else 'system clock'} {mhz} MHz" for name, mhz in speeds.items()
                if "clk_25" not in name))
    if failed:
        return 1

    print(f"""
Margins at the pins, worst case of both datasheets, {1000 * WIRE:.0f} ps of wire each way (ns):
  out   {PERIOD:.2f} period - {FT_SETUP} set-up - {ECP5_CO} clock to output - {2 * WIRE:.1f} clock's and data's wire = {PERIOD - FT_SETUP - ECP5_CO - 2 * WIRE:.2f}
        for the datasheet's fast 12 mA at 2.5 V with no load. Ours are {drives['ft_rd_n']} mA, {slews['ft_rd_n'].lower()}, at 3.3 V: later by an
        unknown amount. That they are in time is measured on the board (docs/ft232h-link.md), not shown here
  in    {PERIOD:.2f} period - {FT_OUT_MAX} FT232H - {ECP5_SETUP_DEL} set-up with Lattice's delay = {PERIOD - FT_OUT_MAX - ECP5_SETUP_DEL:.2f} (ours may be up to 3.2 longer)""")
    if args.delay == 127:
        print(f"""  hold  {FT_OUT_MIN} FT232H at least - {ECP5_HOLD_DEL} = 0 with Lattice's delay, which cannot be more than the 127 steps set here""")
    else:
        print(f"""  hold  {FT_OUT_MIN} FT232H at least - {ECP5_HOLD} + {args.delay} steps of about 0.025 = {FT_OUT_MIN - ECP5_HOLD + args.delay * 0.025:.2f}
        below 0 is no error on this board: the FT232H's slow outputs hold for longer than its 0 (0 to 96 steps work, 127 do not)""")
    return 0


if __name__ == "__main__":
    sys.exit(main())
