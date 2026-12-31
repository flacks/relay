"""Bounded, two-stage Blood builds for the fixtures and pinned Relay sources."""

import os
import stat
import tempfile
from pathlib import Path

from testsupport import parcel, worker_pipe

PROJECT = "Folio"
FILE = "pages.blood"
INITIAL = """namespace folio

// Each page holds 20 items. Empty input needs zero pages.
// Count a partially filled page too, including near the u64 limit.
fn page_count(items: u64) -> u64 {
    items / 20
}
"""
FIXED = {
    "package.blood": """Package {
    name: "folio"
    version: "0.1.0"
    entry: "folio.main"
}
""",
    "main.blood": r"""namespace folio

pub fn main() needs { std.sys.Stdio, std.sys.Env } fails { std.sys.IoError } {
    let args = std.os.args()
    let count = std.num.parse_u64(args[0]) ?? 0
    let pages = page_count(count)
    std.sys.Stdio.write_out("$pages\n")?
}
""",
}
# Only reviewed package inputs are mounted in the compiler namespace.
RELAY_SOURCES = (
    "archive.blood",
    "context.blood",
    "contracts.blood",
    "docs.blood",
    "domain.blood",
    "engine.blood",
    "guides.blood",
    "investigation.blood",
    "library.blood",
    "main.blood",
    "navigation.blood",
    "package.blood",
    "source.blood",
    "tests.blood",
    "tools.blood",
)
ROOT = Path(__file__).resolve().parents[1]


def configuration():
    path = os.environ.get("RELAY_BUILD_TOOLS")
    if not path:
        raise ValueError("No isolated build toolchain configured.")
    # The private runner reads and verifies the manifest itself on every call.
    return Path(path).absolute()


def _runner(config, action, **request):
    binary = ROOT / "relay-runner"
    if not binary.is_file():
        binary = ROOT / "build" / "relay-runner"
    if not binary.is_file():
        raise ValueError("Build relay-runner before using isolated checks.")
    # Last-resort watchdog. Each child also has an independent wall deadline
    # in Blood. Even the longer suite fits in 165s (two 35s builds,
    # 21 four-second cases and time to start the runner).
    # Scratch output never shares the compiler's writable mount.
    timeout = {"build": 40, "fixtures": 60, "verify": 165}.get(action, 8)
    with (
        tempfile.TemporaryDirectory(prefix="relay-capture-") as capture,
        worker_pipe.channel([binary, config], {}, timeout=timeout) as send,
    ):
        reply = send({"action": action, "capture": capture, **request})
    if reply.get("op") != "done" or not isinstance(reply.get("result"), dict):
        raise ValueError("Incomplete isolated check.")
    return reply["result"]


def tests(worktree, project=PROJECT):
    if project == parcel.PROJECT:
        target, fixed = "parcel", parcel.FIXED
    elif project == PROJECT:
        target, fixed = "folio", FIXED
    else:
        raise ValueError("No build registered.")
    for name, body in fixed.items():
        path = worktree / name
        if (
            path.resolve(strict=True) != path.absolute()
            or not stat.S_ISREG(path.lstat().st_mode)
            or path.read_bytes() != body.encode()
        ):
            raise ValueError("Blood harness differs from its registered version.")
    with tempfile.TemporaryDirectory(prefix="relay-blood-") as dest:
        return _runner(
            configuration(),
            "fixtures",
            target=target,
            source=str(worktree.absolute()),
            dest=dest,
        )["checks"]


def _verify(src, suites, inputs):
    if not stat.S_ISDIR(src.lstat().st_mode) or any(
        not stat.S_ISREG((src / name).lstat().st_mode) for name in inputs
    ):
        raise ValueError("Expected regular project sources.")
    # One build for all selected suites. The program, synthetic requests and
    # untrusted responses stay on the other side of the pipe.
    with tempfile.TemporaryDirectory(prefix="relay-checks-") as dest:
        return _runner(
            configuration(),
            "verify",
            suites=suites,
            source=str(src.absolute()),
            dest=dest,
        )["checks"]


def policy_tests(worktree):
    return _verify(worktree / "policy", ("policy",), ("package.blood", "routing.blood"))


def run_engine_cases(worktree, suites):
    suites = tuple(suites)
    if not suites or not set(suites) <= {"markdown", "navigation", "source", "context"}:
        raise ValueError("Expected registered Relay checks.")
    return _verify(worktree, suites, RELAY_SOURCES)


def relay_tests(worktree):
    return run_engine_cases(worktree, ("markdown",))


def navigation_tests(worktree):
    return run_engine_cases(worktree, ("navigation",))


def context_tests(worktree):
    return run_engine_cases(worktree, ("context",))
