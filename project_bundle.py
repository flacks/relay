"""Export a fixed set of committed sources for an offline Relay project."""

import argparse
import json
import os
import subprocess
import tempfile
from functools import lru_cache
from pathlib import Path

PROFILES = {"subq-routing": ("policy/package.blood", "policy/routing.blood")}
SELECTED_PROFILES = ("files", "ranges")
PROFILE_NAMES = (*PROFILES, *SELECTED_PROFILES)
MAX_SOURCE = 13_000
MAX_WITH_REFERENCES = 11_000
MAX_RANGES = 128 * 1024
MAX_EXTENDED_JSON = 768 * 1024


def request(action, payload, repo=None):
    """Send one operator-selected project request to the Git helper."""
    root = Path(__file__).resolve().parent
    tool = root / "build" / "relay-git"
    if not tool.is_file():
        raise ValueError("Build relay-git before exporting snapshots.")
    result = subprocess.run(
        [tool, (repo or root).absolute(), action],
        input=json.dumps(payload, ensure_ascii=False).encode() + b"\n",
        capture_output=True,
        timeout=30,
        check=True,
        env={
            "PATH": os.environ["PATH"],
            "LANG": "C.UTF-8",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_NO_REPLACE_OBJECTS": "1",
            "GIT_NO_LAZY_FETCH": "1",
        },
    )
    reply = json.loads(result.stdout)
    if reply.get("op") != "done" or not isinstance(reply.get("result"), dict):
        raise ValueError("Incomplete Git reply.")
    if error := reply["result"].get("error"):
        raise ValueError(error)
    return reply["result"]


@lru_cache(maxsize=128)
def _validated_names(names):
    # Cache only bounded path tuples and their IDs, never project contents.
    result = request("select", {"files": names})
    return tuple(result["files"]), result["id"]


def selection(files):
    try:
        paths = tuple(files)
    except TypeError:
        raise ValueError("Supply a list of source paths.") from None
    if not 1 <= len(paths) <= 8 or any(
        not isinstance(p, str) or len(p) > 120 for p in paths
    ):
        raise ValueError("Select up to eight distinct text files.")
    return _validated_names(paths)


def file_paths(files):
    return selection(files)[0]


def files_scope(files):
    return "files-" + selection(files)[1]


def ranges_scope(files):
    return "ranges-" + selection(files)[1]


def _register(text, reserved=()):
    return request("register", {"text": text, "reserved": sorted(reserved)})


def load(path: Path, reserved=()):
    if not path.is_file():
        raise ValueError("Expected a regular project bundle.")
    with path.open("rb") as src:
        raw = src.read(MAX_EXTENDED_JSON + 1)
    if len(raw) > MAX_EXTENDED_JSON:
        raise ValueError("Expected at most 768 KiB of LF JSON.")
    return _register(raw.decode(), reserved)


def export(
    repo: Path, revision: str, project: str, profile: str, files=(), references=()
):
    settings = {"project": project, "revision": revision, "profile": profile}
    data = request(
        "export",
        {**settings, "files": list(files), "references": list(references)},
        repo,
    )
    if not data["references"]:
        del data["references"]
    # Validate exactly the same bytes the CLI will atomically publish.
    return _register(json.dumps({**settings, **data}, ensure_ascii=False))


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
        help="For the files and ranges profiles, select 1–8 exact paths. Repeat for each file.",
    )
    parser.add_argument(
        "--reference",
        action="append",
        default=[],
        metavar="PATH",
        help="For the files and ranges profiles, add up to 96 read-only paths. Repeat for each file.",
    )
    parser.add_argument("--revision", required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--output", type=Path)
    args = parser.parse_args()
    data = export(
        args.repo, args.revision, args.project, args.profile, args.file, args.reference
    )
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
    for name, text in data.get("references", {}).items():
        print("Read only:", name, len(text.encode()), "bytes")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        raise SystemExit(str(error)) from None
