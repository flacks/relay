"""Resolve the trusted Nix toolchain before launching the private host."""

import json
import re
import shutil
import subprocess
from pathlib import Path


def executable(name):
    target = shutil.which(name)
    if not target:
        raise SystemExit(f"Put {name} on PATH.")
    path = Path(target).resolve(strict=True)
    if not path.is_relative_to("/nix/store"):
        raise SystemExit(f"Expected {name} in the Nix store.")
    return str(path)


def manifest():
    blood = executable("blood")
    closure = subprocess.run(
        ["nix-store", "--query", "--requisites", Path(blood).parents[1]],
        capture_output=True,
        text=True,
        check=True,
        timeout=15,
    ).stdout.splitlines()

    def package(pattern):
        matches = [
            p for p in closure if re.fullmatch(pattern, Path(p).name.split("-", 1)[1])
        ]
        if len(matches) != 1:
            raise SystemExit(f"Expected one toolchain path matching {pattern}.")
        return matches[0]

    return {
        "blood": blood,
        "bwrap": executable("bwrap"),
        "prlimit": executable("prlimit"),
        "compile": closure,
        "runtime": [package(r"glibc-[\d.-]+")],
        "shell": package(r"bash-[\d.p-]+") + "/bin/bash",
        "utils": package(r"coreutils-[\d.]+") + "/bin",
    }


if __name__ == "__main__":
    print(json.dumps(manifest(), indent=2))
