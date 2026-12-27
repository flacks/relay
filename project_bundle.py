"""Export a fixed set of committed sources for an offline Relay project."""

import argparse
import hashlib
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

PROFILES = {"subq-routing": ("policy/package.blood", "policy/routing.blood")}
PROFILE_NAMES = (*PROFILES, "files")
MAX_SOURCE = 13_000
MAX_JSON = 32 * 1024
TEXT_SUFFIX = re.compile(
    r"\.(?:blood|c|cc|cpp|css|go|h|hpp|html|java|js|json|jsx|kt|lua|md|mjs|nix|py|"
    r"rb|rs|rst|sh|sql|swift|toml|ts|tsx|txt|xml|yaml|yml|zig)$",
    re.IGNORECASE,
)
PRIVATE_NAME = re.compile(
    r"(?:^|[/_.-])(?:api[-_]?keys?|auth|credentials?|id_(?:rsa|ed25519)|oauth|"
    r"passwd|passwords?|private[-_]?keys?|secrets?|service[-_]?account|tokens?)"
    r"(?:$|[/_.-])",
    re.IGNORECASE,
)


def file_paths(files):
    """Validate a selection both on export and when opening a saved bundle."""
    try:
        paths = tuple(files)
    except TypeError:
        raise ValueError("Supply a list of source paths.") from None
    if not 1 <= len(paths) <= 8:
        raise ValueError("Select 1 to 8 files with --file PATH.")
    for name in paths:
        if (
            not isinstance(name, str)
            or len(name) > 120
            or ".." in name
            or any(
                not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", part)
                or part.endswith(".")
                for part in name.split("/")
            )
            or not TEXT_SUFFIX.search(name)
            or PRIVATE_NAME.search(name)
        ):
            raise ValueError(
                "Expected a simple relative path to a non-sensitive text file."
            )
    if len(set(paths)) != len(paths) or any(
        name.startswith(other + "/") for name in paths for other in paths
    ):
        raise ValueError("Select distinct file paths without directory conflicts.")
    return tuple(sorted(paths))


def files_scope(files):
    """Bind confirmations to the selected paths, independently of the source pin."""
    names = "\0".join(file_paths(files))
    return "files-" + hashlib.sha256(names.encode()).hexdigest()[:16]


def _paths(project, revision, profile, selected=()):
    if (
        not isinstance(project, str)
        or not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9 _-]{0,46}[A-Za-z0-9])?", project)
        or "  " in project
        or not isinstance(revision, str)
        or not re.fullmatch("[0-9a-f]{40}", revision)
        or not isinstance(profile, str)
        or profile not in PROFILE_NAMES
    ):
        raise ValueError(
            "Expected a simple project name, full commit ID and registered profile."
        )
    if profile == "files":
        return file_paths(selected)
    if selected:
        raise ValueError("Only the files profile accepts --file.")
    return PROFILES[profile]


def _body_limit(profile, paths):
    return MAX_SOURCE - (sum(map(len, paths)) if profile == "files" else 0)


def _validate(data):
    if (
        not isinstance(data, dict)
        or set(data) != {"project", "revision", "profile", "files"}
        or not isinstance(data["files"], dict)
    ):
        raise ValueError("Unexpected project bundle.")
    files = data["files"]
    profile = data["profile"]
    paths = _paths(
        data["project"], data["revision"], profile, files if profile == "files" else ()
    )
    if set(files) != set(paths):
        raise ValueError("Project files differ from the profile.")
    for body in files.values():
        if not isinstance(body, str) or re.search(r"[\x00-\x08\x0b-\x1f\x7f]", body):
            raise ValueError("Expected UTF-8 text with LF line endings.")
    if sum(len(body.encode()) for body in files.values()) > _body_limit(profile, paths):
        raise ValueError("Project files exceed 13,000 bytes.")
    return data


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate project bundle key.")
    return obj


def load(path: Path):
    if not path.is_file():
        raise ValueError("Expected a regular project bundle.")
    with path.open("rb") as src:
        raw = src.read(MAX_JSON + 1)
    if len(raw) > MAX_JSON or b"\r" in raw:
        raise ValueError("Expected at most 32 KiB of LF JSON.")
    try:
        return _validate(json.loads(raw.decode(), object_pairs_hook=_unique))
    except RecursionError:
        raise ValueError("Unexpected JSON nesting.") from None


def export(repo: Path, revision: str, project: str, profile: str, files=()):
    from git_project import GIT_ENV

    paths = _paths(project, revision, profile, files)

    def read(*args):
        # Read raw bytes. Text mode would silently normalize CRLF.
        return subprocess.run(
            [
                "git",
                "--no-lazy-fetch",
                "--no-replace-objects",
                "--no-optional-locks",
                "-C",
                repo,
                *args,
            ],
            env=GIT_ENV,
            capture_output=True,
            timeout=10,
            check=True,
        ).stdout

    if (
        read("rev-parse", "--show-prefix").strip()
        or read("cat-file", "-t", revision) != b"commit\n"
    ):
        raise ValueError("Supply a repository root and an exact commit.")
    sources = {}
    remaining = _body_limit(profile, paths)
    for name in paths:
        row = read("ls-tree", "-lz", revision, "--", name)
        meta, _, path = row.partition(b"\t")
        fields = meta.split()
        if (
            path != name.encode() + b"\0"
            or fields[:2] != [b"100644", b"blob"]
            or int(fields[3]) > remaining
        ):
            raise ValueError("Expected a small, regular source file at " + name)
        blob = read("cat-file", "blob", fields[2])
        remaining -= len(blob)
        sources[name] = blob.decode()
    return _validate(
        {"project": project, "revision": revision, "profile": profile, "files": sources}
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--project", required=True)
    parser.add_argument("--profile", choices=PROFILE_NAMES, required=True)
    parser.add_argument(
        "--file",
        action="append",
        default=[],
        metavar="PATH",
        help="For the files profile, select 1–8 exact paths. Repeat for each file.",
    )
    parser.add_argument("--revision", required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--output", type=Path)
    args = parser.parse_args()
    data = export(args.repo, args.revision, args.project, args.profile, args.file)
    if args.output:
        # Publish a complete private file in one operation. link refuses
        # existing destinations, including dangling symlinks.
        with tempfile.NamedTemporaryFile(dir=args.output.parent) as tmp:
            tmp.write(json.dumps(data, ensure_ascii=False).encode())
            tmp.flush()
            os.fsync(tmp.fileno())
            os.link(tmp.name, args.output)
    print(args.project, args.profile, args.revision)
    for name, text in data["files"].items():
        print(name, len(text.encode()), "bytes")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        raise SystemExit(str(error)) from None
