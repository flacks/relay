"""Bounded, two-stage Blood builds for the disposable projects."""

import json
import os
import stat
import subprocess
import tempfile
from pathlib import Path

import parcel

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
CASES = (
    ("Empty", 0),
    ("One item", 1),
    ("Full page", 20),
    ("Partial page", 21),
    ("Max u64", 2**64 - 1),
)
MIB = 1024**2


def configuration():
    path = os.environ.get("RELAY_BUILD_TOOLS")
    if not path:
        raise ValueError("No isolated build toolchain configured.")
    config = json.loads(Path(path).read_text())
    for value in config.values():
        for entry in value if isinstance(value, list) else [value]:
            if not Path(entry).resolve(strict=True).is_relative_to("/nix/store"):
                raise ValueError("Expected a Nix store toolchain.")
    return config


def namespace(config, *, compile_stage):
    command = [
        config["prlimit"],
        "--core=0",
        "--nofile=256",
        "--nproc=2048",
        "--cpu=25" if compile_stage else "--cpu=2",
        f"--as={4096 * MIB if compile_stage else 128 * MIB}",
        f"--fsize={192 * MIB if compile_stage else 8192}",
        "--",
        config["bwrap"],
        "--die-with-parent",
        "--new-session",
        "--unshare-user",
        "--disable-userns",
        "--unshare-pid",
        "--unshare-ipc",
        "--unshare-net",
        "--unshare-uts",
        "--cap-drop",
        "ALL",
        "--clearenv",
        "--setenv",
        "LANG",
        "C",
        "--hostname",
        "relay-build",
    ]
    for path in config["compile" if compile_stage else "runtime"]:
        command.extend(["--ro-bind", path, path])
    if compile_stage:
        command.extend(
            [
                "--setenv",
                "PATH",
                config["utils"],
                "--setenv",
                "HOME",
                "/tmp",
                "--dir",
                "/bin",
                "--symlink",
                config["shell"],
                "/bin/sh",
                "--proc",
                "/proc",
                "--dev",
                "/dev",
                "--size",
                str(224 * MIB),
                "--tmpfs",
                "/tmp",
                "--dir",
                "/src",
                "--chdir",
                "/src",
            ]
        )
    return command


def invoke(cmd, seconds):
    # Do not let build or program output fill a pipe in memory. The child
    # inherits a hard file size limit, and the board only gets a short prefix.
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        try:
            status = subprocess.run(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=out,
                stderr=err,
                env={},
                cwd="/",
                timeout=seconds,
                check=False,
            ).returncode
        except subprocess.TimeoutExpired:
            return -1, "", "Time limit reached."

        def read(stream):
            stream.seek(0)
            return stream.read(4096).decode(errors="replace")

        return status, read(out), read(err)


def build(config, src, dest, sources=(FILE, *FIXED)):
    cmd = namespace(config, compile_stage=True)
    for name in sources:
        cmd.extend(["--ro-bind", src / name, "/src/" + name])
    cmd.extend(
        [
            "--bind",
            dest,
            "/out",
            "--remount-ro",
            "/",
            "--",
            config["blood"],
            "build",
            "--release",
            "-o",
            "/out/folio",
        ]
    )
    return invoke(cmd, 35)


def execute(config, program, count):
    if not stat.S_ISREG(program.lstat().st_mode):
        raise ValueError("Expected one regular executable.")
    cmd = namespace(config, compile_stage=False)
    cmd.extend(
        [
            "--ro-bind",
            program,
            "/folio",
            "--remount-ro",
            "/",
            "--",
            "/folio",
            str(count),
        ]
    )
    return invoke(cmd, 4)


def tests(worktree, project=PROJECT):
    if project == parcel.PROJECT:
        return run_suite(
            worktree,
            parcel.FIXED,
            tuple(parcel.SOURCES),
            parcel.CASES,
            parcel.expected,
            "Subtotal · cents",
            ("Shipping", "Total"),
        )
    if project == PROJECT:
        return run_suite(
            worktree,
            FIXED,
            (FILE,),
            CASES,
            lambda n: str((n + 19) // 20),
            "Items",
            ("Pages",),
        )
    raise ValueError("No build registered.")


def run_suite(worktree, fixed, sources, cases, expect, input_label, labels):
    config = configuration()
    for name, body in fixed.items():
        if (worktree / name).is_symlink() or (
            worktree / name
        ).read_bytes() != body.encode():
            raise ValueError("Blood harness differs from its registered version.")
    with tempfile.TemporaryDirectory(prefix="relay-blood-") as tmp:
        dest = Path(tmp)
        inputs = (*sources, *(p for p in fixed if p.endswith(".blood")))
        status, stdout, stderr = build(config, worktree, dest, inputs)
        exe = dest / "folio"
        compiled = status == 0 and exe.exists() and stat.S_ISREG(exe.lstat().st_mode)
        checks = [
            {
                "name": "Blood build",
                "pass": compiled,
                "detail": "Release build succeeded"
                if compiled
                else (stderr or stdout or f"Compiler exited {status}").strip()[:1400],
            }
        ]
        for name, count in cases:
            expected = expect(count)
            if not compiled:
                checks.append(
                    {
                        "name": name,
                        "pass": False,
                        "skipped": True,
                        "detail": "Skipped after build failure",
                    }
                )
                continue
            status, stdout, stderr = execute(config, exe, count)
            ok = status == 0 and stdout == f"{expected}\n" and not stderr
            actual = (
                stdout.strip()
                if status == 0 and not stderr
                else (stderr.strip() or f"Exit {status}")
            )
            checks.append(
                {
                    "name": name,
                    "pass": ok,
                    "detail": f"Input {count}, expected {expected}, got {actual[:90]!r}",
                }
            )
            # Compare measured integer outputs only. Preserve u64 as decimal strings.
            parts = stdout.rstrip("\n").split(" ")
            if (
                status == 0
                and not stderr
                and len(parts) == len(labels)
                and stdout == " ".join(parts) + "\n"
                and all(v.isascii() and v.isdecimal() and len(v) <= 20 for v in parts)
            ):
                checks[-1]["sample"] = {
                    "input": str(count),
                    "label": input_label,
                    "values": [
                        {"label": label, "path": path, "actual": v, "expected": want}
                        for label, path, v, want in zip(
                            labels, sources, parts, expected.split(), strict=True
                        )
                    ],
                }
        return checks
