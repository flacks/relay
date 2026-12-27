"""Offline export of explicitly selected Relay sources. Never run by the server."""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

from git_project import GIT_ENV, git, recent_commits

# Review this inventory before exporting another commit. No globs or filesystem walks.
FILES = [
    "AGENTS.md",
    "README.md",
    "adapters.py",
    "archive.blood",
    "browser_test.cjs",
    "browser_test.py",
    "build_tools.py",
    "cadence_check.py",
    "context.blood",
    "contracts.blood",
    "domain.blood",
    "engine.blood",
    "git_project.py",
    "host.py",
    "isolated_build.py",
    "main.blood",
    "navigation.blood",
    "package.blood",
    "parcel.py",
    "test_git_review.py",
    "test_isolated_build.py",
    "test_navigation.py",
    "test_relay.py",
    "tests.blood",
    "tools.blood",
    "web/app.js",
    "web/index.html",
    "web/mark.svg",
    "web/style.css",
    "web/theme.js",
]

# Curated paths through the code, checked against the selected commit during export.
ROUTES = {
    "Worker run": [
        (
            "Start",
            "engine.blood",
            'if op == "start" && job.stage',
            "A Ready task enters Working. Relay records edit permission and the six-call limit applies to this run.",
        ),
        (
            "Dispatch",
            "host.py",
            "threading.Thread(target=work",
            "The host commits the start event before launching the worker. Its event number identifies this run.",
        ),
        (
            "Context",
            "context.blood",
            'let tail = "Latest events',
            "Recent events take priority over older matches in the 20,000-byte prompt.",
        ),
        (
            "Model",
            "adapters.py",
            'if worker != "strata"',
            "Only local Strata can make a real request in this lab. The other providers return simulated responses.",
        ),
        (
            "Response",
            "engine.blood",
            "fn answer(job:",
            "Blood interprets the reply as a tool request, a report or a request for help.",
        ),
    ],
    "Edit & review": [
        (
            "Patch",
            "navigation.blood",
            "fn patch(job:",
            "Each replacement must match an opened, writable file. A bad match rejects the whole patch.",
        ),
        (
            "Task copy",
            "host.py",
            "def update_files(",
            "The host collects all replacements before writing the task copy to SQLite.",
        ),
        (
            "Verify",
            "git_project.py",
            'git(repo, "worktree", "add"',
            "A detached checkout holds the base and then the edited files. Both revisions run through the same tests.",
        ),
        (
            "Commit",
            "host.py",
            "git_project.pin(DB.parent",
            "A passing edit can be saved only if this run and its task revision are still current.",
        ),
        (
            "Approve",
            "git_project.py",
            "def confirm(",
            "Approval checks the reviewed commit, its parent and tree. It leaves the main branch alone.",
        ),
    ],
    "Learning": [
        (
            "Evidence",
            "host.py",
            "suggest(c, t, lesson)",
            "A passing Git review can supply a lesson. Failed checks skip this step.",
        ),
        (
            "Suggest",
            "host.py",
            "def suggest(",
            "Relay records a new suggestion unless the project already has that exact lesson.",
        ),
        (
            "Review",
            "contracts.blood",
            "fn lesson(input:",
            "You decide which lessons to enable. Editing an enabled lesson returns it to review.",
        ),
        (
            "Select",
            "host.py",
            "SELECT text FROM lessons",
            "The next run selects up to three enabled skills from its own project.",
        ),
        (
            "Prompt",
            "context.blood",
            "Approved project skill:",
            "The context builder bounds each selected skill before adding it to the prompt.",
        ),
    ],
}


def anchor(text, snippet):
    hits = [i for i, line in enumerate(text.splitlines(), 1) if snippet in line]
    if len(hits) != 1:
        raise ValueError("Missing or ambiguous source anchor: " + snippet)
    return hits[0]


def extract(repo, revision, paths):
    if (
        not re.fullmatch("[0-9a-f]{40}", revision)
        or git(repo, "cat-file", "-t", revision).strip() != "commit"
    ):
        raise ValueError("Supply a full commit ID.")
    listing = git(repo, "ls-tree", "-rlz", revision)
    entries = {}
    for row in listing.split("\0"):
        if row:
            meta, name = row.split("\t", 1)
            entries[name] = meta.split()
    files = []
    for name in paths:
        meta = entries.get(name)
        if not meta or meta[:2] != ["100644", "blob"] or int(meta[3]) > 128 * 1024:
            raise ValueError("Expected a small tracked source file: " + name)
        blob = subprocess.run(
            ["git", "-C", repo, "cat-file", "blob", meta[2]],
            env=GIT_ENV,
            capture_output=True,
            check=True,
            timeout=10,
        ).stdout.decode("utf-8")
        if any(ord(c) < 32 and c not in "\n\t" for c in blob) or "\x7f" in blob:
            raise ValueError("Non-text source: " + name)
        files.append({"path": name, "text": blob})
    return {
        "name": "Relay",
        "revision": revision,
        "files": files,
        "history": recent_commits(repo, revision, paths),
    }


def export(repo, revision):
    data = extract(repo, revision, FILES)
    files = {f["path"]: f["text"] for f in data["files"]}
    data["routes"] = [
        {
            "name": name,
            "steps": [
                {
                    "name": label,
                    "path": path,
                    "line": anchor(files[path], needle),
                    "note": note,
                }
                for label, path, needle, note in steps
            ],
        }
        for name, steps in ROUTES.items()
    ]
    return data


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Usage: python3 source_export.py FULL_COMMIT NEW_BUNDLE")
    data = export(Path(__file__).resolve().parent, sys.argv[1])
    blob = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()
    if len(blob) > 768 * 1024:
        raise SystemExit("Snapshot exceeds the lab size limit.")
    with Path(sys.argv[2]).open("xb") as dest:
        os.fchmod(dest.fileno(), 0o600)
        dest.write(blob)
    print(data["revision"], len(data["files"]), "files,", len(blob), "bytes")
