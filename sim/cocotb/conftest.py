"""A test file is passed over while nothing it reads has changed since it last passed.

Most changes touch one module, and most test files do not read it; running
them again proves nothing new and takes minutes. So after a run, for every
test file whose tests all passed, the files it read are written down with a
checksum of each (build/cocotb/passed.json):

  - the test file, and every Python file of this repository it imports,
    directly or through another (found by reading the import statements);
  - every source file the simulator read for it, as Verilator's own list in
    the build directory says (Vtop__ver.d): modules, test benches, models;
  - this file.

At the next run a test file is left out if all of those are as they were and
the tools are the same (cocotb's version, the Verilator program). One changed
file brings back exactly the test files that read it.

    pytest --fresh        run everything, changed or not (make test FRESH=1)

What this cannot see: a file a test opens by a name worked out while it runs,
and settings from the environment (RAST_TEX_BITS and the like, which the tests
set themselves). And a test that draws new random numbers at every run is no
longer run again for the sake of other numbers. `make check FRESH=1` before a
merge covers all three.

A run of chosen tests (-k, -m, file::test) is never written down: it does not
show that the whole file passes.
"""

import ast
import hashlib
import json
import resource
import shutil
import time
from collections import defaultdict
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
PASSED = ROOT / "build" / "cocotb" / "passed.json"
PYTHON_DIRS = ["sim", "sw", "scripts"]       # where an imported module of this repository may be
NOT_SOURCES = ["build", ".tools", ".venv"]   # what a build makes or a tool brings: no part of the list


def pytest_addoption(parser):
    parser.addoption("--fresh", action="store_true",
                     help="run every test file, also those that read nothing changed since they passed")


# --- what a test file reads -----------------------------------------------------

_checksums = {}


def checksum(path):
    """Of the file's contents; None if it is not there."""
    if path not in _checksums:
        try:
            _checksums[path] = hashlib.sha1(path.read_bytes()).hexdigest()
        except OSError:
            _checksums[path] = None
    return _checksums[path]


_modules = None


def modules():
    """Every Python file of the repository by its module name."""
    global _modules
    if _modules is None:
        _modules = defaultdict(list)
        for top in PYTHON_DIRS:
            for path in sorted((ROOT / top).rglob("*.py")):
                _modules[path.stem].append(path)
    return _modules


def python_needs(path):
    """The file and every file of the repository it imports, through others
    too. By name only: where two files have a module's name, both count."""
    found, todo = set(), [path]
    while todo:
        path = todo.pop()
        if path in found:
            continue
        found.add(path)
        try:
            tree = ast.parse(path.read_text())
        except (OSError, SyntaxError):
            continue
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module] + [alias.name for alias in node.names]
            for name in names:
                todo.extend(modules().get(name.split(".")[0], []))
    return found


def simulator_needs(build_dir):
    """The source files Verilator read for the build in this directory."""
    found = set()
    for listing in Path(build_dir).glob("*__ver.d"):
        for word in listing.read_text().partition(":")[2].split():
            path = Path(word)
            if not path.is_absolute():
                path = Path(build_dir) / path
            path = path.resolve()
            if path.is_relative_to(ROOT) and path.relative_to(ROOT).parts[0] not in NOT_SOURCES:
                found.add(path)
    return found


def tools():
    """Changes when cocotb or Verilator does."""
    import cocotb
    program = shutil.which("verilator")
    stat = Path(program).resolve().stat() if program else None
    return f"cocotb {cocotb.__version__}, verilator {stat.st_size} {stat.st_mtime_ns}" if stat else "no verilator"


def passed_before():
    try:
        return json.loads(PASSED.read_text())
    except (OSError, ValueError):
        return {}


def unchanged(entry):
    return entry.get("tools") == tools() and all(
        checksum(ROOT / name) == was for name, was in entry["files"].items())


def name_of(path):
    return Path(path).resolve().relative_to(ROOT).as_posix()


def whole_files(config):
    """False for a run of chosen tests."""
    return not (config.option.keyword or config.option.markexpr or any("::" in arg for arg in config.args))


# --- leaving out ------------------------------------------------------------------

def pytest_collection_modifyitems(config, items):
    if config.getoption("--fresh"):
        return
    before = passed_before()
    keep, leave = [], []
    for item in items:
        entry = before.get(name_of(item.path))
        (leave if entry and unchanged(entry) else keep).append(item)
    if leave:
        config.hook.pytest_deselected(items=leave)
        items[:] = keep


# --- writing down -------------------------------------------------------------------

@pytest.fixture(autouse=True)
def _note_build_directories(request, monkeypatch):
    """The build directory of every simulator build a test makes goes into
    the test's report, which is how it reaches the process that writes the
    list when tests run side by side."""
    import cocotb_tools.runner as runner_module

    for cls in list(vars(runner_module).values()):
        if isinstance(cls, type) and issubclass(cls, runner_module.Runner) and "build" in vars(cls):
            def build(self, *args, _build=cls.build, **kwargs):
                where = Path(kwargs.get("build_dir", "sim_build")).resolve()
                request.node.user_properties.append(("build_dir", str(where)))
                return _build(self, *args, **kwargs)
            monkeypatch.setattr(cls, "build", build)
    yield


class Record:
    """In the one process that sees every result: which test files passed
    whole, and what they read."""

    def __init__(self, config):
        self.config = config
        self.started = time.time()
        self.results = defaultdict(list)       # test file -> outcome of each of its tests
        self.build_dirs = defaultdict(set)
        self.left_out = sorted(name for name, entry in passed_before().items()
                               if not config.getoption("--fresh") and unchanged(entry))

    def pytest_runtest_logreport(self, report):
        name = report.nodeid.split("::")[0]
        if report.when == "call" or report.outcome != "passed":
            self.results[name].append(report.outcome)
        for key, value in report.user_properties:
            if key == "build_dir":
                self.build_dirs[name].add(value)

    def pytest_sessionfinish(self, session, exitstatus):
        if self.left_out and exitstatus == pytest.ExitCode.NO_TESTS_COLLECTED:
            session.exitstatus = pytest.ExitCode.OK      # nothing to run is no failure here
        if not self.results:
            return
        before = passed_before()
        for name, outcomes in self.results.items():
            if any(outcome != "passed" for outcome in outcomes):
                before.pop(name, None)
                continue
            if not whole_files(self.config):
                continue
            before.pop(name, None)
            needs = python_needs(ROOT / name) | {Path(__file__).resolve()}
            for build_dir in self.build_dirs[name]:
                needs |= simulator_needs(build_dir)
            # A file changed while the tests ran: they may have read the old one.
            if any(not path.exists() or path.stat().st_mtime > self.started for path in needs):
                continue
            _checksums.clear()
            before[name] = {"tools": tools(),
                            "files": {name_of(path): checksum(path) for path in sorted(needs)}}
        PASSED.parent.mkdir(parents=True, exist_ok=True)
        PASSED.write_text(json.dumps(before, indent=1, sort_keys=True) + "\n")

    def pytest_terminal_summary(self, terminalreporter):
        if self.left_out:
            terminalreporter.write_line(
                f"passed over, nothing they read has changed since they passed (--fresh runs them): "
                f"{len(self.left_out)} test files: " + " ".join(Path(name).stem for name in self.left_out))


# A test that fills a list without end took all of the computer's memory, twice, and the kernel then ended the
# terminal with it. With this limit, which the simulators inherit, it fails with a MemoryError that says where.
MOST_MEMORY = 8 << 30       # bytes of address space for each process


def limit_memory():
    _soft, hard = resource.getrlimit(resource.RLIMIT_AS)
    most = MOST_MEMORY if hard == resource.RLIM_INFINITY else min(MOST_MEMORY, hard)
    resource.setrlimit(resource.RLIMIT_AS, (most, hard))


def pytest_configure(config):
    limit_memory()
    if not hasattr(config, "workerinput"):     # not in the helpers that run tests side by side
        config.pluginmanager.register(Record(config), "passed-over")
