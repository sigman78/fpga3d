#!/usr/bin/env bash
# Download reference documentation. Re-runnable: existing files are skipped
# (pass --force to re-download).
#   docs/board/   ULX3S files from github.com/emard/ulx3s (permissive licence, committed)
#   docs/vendor/  vendor PDFs (not redistributable, gitignored - fetch per checkout)
#   boards/ulx3s/ulx3s_v20.lpf   pin constraints used by the build
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
FORCE=0; [[ "${1:-}" == "--force" ]] && FORCE=1
UA="Mozilla/5.0 (compatible; docs-fetch)"

ULX3S="https://raw.githubusercontent.com/emard/ulx3s/master"
LATTICE="https://www.latticesemi.com/view_document?document_id"

# Not in the list because the vendor blocks scripted downloads; save by hand:
#   docs/vendor/sdram-45S83200G-16160G.pdf   https://www.issi.com/WW/pdf/42-45S83200G-16160G.pdf
# destination (relative to repo root) | url
MANIFEST="
boards/ulx3s/ulx3s_v20.lpf|$ULX3S/doc/constraints/ulx3s_v20.lpf
docs/board/LICENSE-ulx3s.md|$ULX3S/LICENSE.md
docs/board/ulx3s-manual.md|$ULX3S/doc/MANUAL.md
docs/board/ulx3s-readme.md|$ULX3S/README.md
docs/board/ulx3s-bom.csv|$ULX3S/doc/ulx3s_bom.csv
docs/board/ECP5U85-pinout.csv|$ULX3S/doc/ECP5U85Pinout.csv
docs/board/ulx3s-schematics-v308.pdf|$ULX3S/doc/schematics_v308.pdf
docs/board/ulx3s-schematics-v317.pdf|$ULX3S/doc/schematics_v317.pdf
docs/vendor/ecp5-family-datasheet-FPGA-DS-02012.pdf|$LATTICE=50461
docs/vendor/ecp5-sysconfig-FPGA-TN-02039.pdf|$LATTICE=50462
docs/vendor/ecp5-sysio-FPGA-TN-02032.pdf|$LATTICE=50464
docs/vendor/ecp5-sysclock-pll-FPGA-TN-02200.pdf|$LATTICE=50465
docs/vendor/ecp5-memory-FPGA-TN-02204.pdf|$LATTICE=50466
docs/vendor/ecp5-high-speed-io-FPGA-TN-02035.pdf|$LATTICE=50467
docs/vendor/ecp5-power-FPGA-TN-02210.pdf|$LATTICE=50468
docs/vendor/ecp5-sysdsp-FPGA-TN-02205.pdf|$LATTICE=50469
docs/vendor/dvi-1.0-spec.pdf|https://glenwing.github.io/docs/DVI-1.0.pdf
docs/vendor/sdram-micron-256mb-sdr-MT48LC16M16A2.pdf|https://xdevs.com/doc/_Datasheets/RAM.SDRAM/MT48LC16M16A2P.pdf
docs/vendor/sdram-issi-IS42S16160J.pdf|https://community.nxp.com/pwmxy87654/attachments/pwmxy87654/imxrt/7518/1/42-45S83200J-16160J.pdf
docs/vendor/flash-winbond-W25Q128JV.pdf|https://www.winbond.com/resource-files/W25Q128JV%20RevI%2008232021%20Plus.pdf
"

fail=0
while IFS='|' read -r dest url; do
  [[ -z "$dest" ]] && continue
  out="$ROOT/$dest"
  if [[ -s "$out" && $FORCE -eq 0 ]]; then
    echo "skip  $dest"
    continue
  fi
  mkdir -p "$(dirname "$out")"
  if curl -fsSL --retry 2 -m 120 -A "$UA" -o "$out.part" "$url"; then
    # Vendor sites answer blocked requests with an HTML page and HTTP 200.
    if [[ "$dest" == *.pdf && "$(head -c 5 "$out.part")" != "%PDF-" ]]; then
      echo "FAIL  $dest (not a PDF - download manually: $url)"
      rm -f "$out.part"; fail=1
    else
      mv "$out.part" "$out"
      echo "ok    $dest"
    fi
  else
    echo "FAIL  $dest ($url)"
    rm -f "$out.part"; fail=1
  fi
done <<< "$MANIFEST"

exit $fail
