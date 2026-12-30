#!/usr/bin/env python3
"""Does everything that the docs and the comments point to exist?

    python scripts/check_refs.py        the references that lead nowhere; exit 1 if there are some

Looked at are the links of Markdown files, and every path to a file of this repo that is written out in a doc, a comment
or a script (`docs/design.md`, `rast_regs.sv`). A path may be from the repo's root, from the file it is in, or from docs/. A bare
file name is enough if there is a file of that name. The entries in docs/hist/ and docs/archive/ and the worklog tell what was, with
the names of their day: of them only the links are checked. Paths into somebody's home folder, and
to folders beside this repo, are reported everywhere but in the worklog, which is only ever added to.
"""

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCES = "md|py|sv|sby|mmd|cpp|sh|lpf"
LINK = re.compile(r"\]\(([^)\s]+)\)")
PATH = re.compile(rf"(?<![\w/.*<{{$-])((?:\.\./)*(?:[\w.-]+/)*[\w-][\w.-]*\.(?:{SOURCES}|png|svg))(?![\w/*])")
HOME = re.compile(r"/home/\w+|(?<![\w/~])~/[\w.]|\$HOME/")
ABOVE = re.compile(r"(?<![\w/.])(?:\.\./)+[\w-][\w.-]*")                       # ../../another-project
RECORDS = ("docs/hist/", "docs/archive/", "docs/worklog.md")
SKIPPED = ("docs/board/", "docs/diagrams/", "uv.lock")
EXAMPLES = {"cat.png", "view.png", "corridor.png", "knot.png", "FILE.png", "file.py", "YYYY-MM-DD-topic.md",      # names in examples of use
            "ftconf.py", "fifo_plain.sv", "args.lpf"}               # pyftdi's; a file that a proof makes; not a file at all
NOT_OURS = ("build/", "vendor/", ".tools/", "obj_dir/")            # made or fetched, not in the repo


def main():
    files = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard"], cwd=ROOT, check=True, capture_output=True, text=True).stdout.split("\n")
    files = [name for name in files if name and (ROOT / name).exists()]
    names = {Path(name).name for name in files}
    wrong = 0
    for name in files:
        if name.startswith(SKIPPED) or Path(name).suffix.lstrip(".") not in (*SOURCES.split("|"), "") or name == "scripts/check_refs.py":
            continue
        record = name.startswith(RECORDS)
        for number, line in enumerate((ROOT / name).read_text(errors="replace").split("\n"), 1):
            found = {(target, True) for target in LINK.findall(line)} if name.endswith(".md") else set()
            found |= {(target, False) for target in PATH.findall(re.sub(r"https?://\S+", "", line))}
            for target, link in sorted(found):
                target = target.split("#")[0]
                if not target or "://" in target or target.startswith("mailto:") or any(part in target for part in NOT_OURS):
                    continue
                if (record and not link) or Path(target).name in EXAMPLES:
                    continue
                places = [(ROOT / name).parent / target, *(() if link else (ROOT / target, ROOT / "docs" / target))]
                if not any(place.exists() for place in places) and (link or "/" in target or target not in names):
                    print(f"{name}:{number}: {target}")
                    wrong += 1
            if name == "docs/worklog.md":
                continue
            for target in ABOVE.findall(re.sub(r"https?://\S+", "", line)):
                if not ((ROOT / name).parent / target).resolve().is_relative_to(ROOT):
                    print(f"{name}:{number}: outside this repo: {target}")
                    wrong += 1
            if HOME.search(line):
                print(f"{name}:{number}: a path on somebody's disk: {HOME.search(line)[0]}")
                wrong += 1
    print(f"{wrong} references lead nowhere" if wrong else "all references lead somewhere")
    return int(wrong > 0)


if __name__ == "__main__":
    sys.exit(main())
