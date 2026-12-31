"""Offline export of reviewed Markdown blobs from one committed Git revision."""

import json
import os
import re
import subprocess

from testsupport import library
from testsupport.git_project import GIT_ENV


def export(repo, revision):
    if not re.fullmatch("[a-f0-9]{40}", revision):
        raise ValueError("Provide a full Git commit ID.")

    def git(*args, data=None):
        return subprocess.run(
            ["git", "--no-replace-objects", "-C", repo, *args],
            input=data,
            env=GIT_ENV,
            check=True,
            capture_output=True,
            timeout=30,
        ).stdout

    if git("cat-file", "-t", revision) != b"commit\n":
        raise ValueError("Choose a commit.")
    entries = []
    total = 0
    for row in git("ls-tree", "-r", "-l", "-z", revision).split(b"\0"):
        if not row:
            continue
        head, path = row.split(b"\t", 1)
        path = path.decode()
        if not library.DOCUMENT.fullmatch(path):
            continue
        mode, kind, oid, size = head.split()
        if mode != b"100644" or kind != b"blob":
            raise ValueError("Expected regular non-executable Markdown.")
        total += int(size)
        if (
            int(size) > library.MAX_DOC
            or total > library.MAX_BYTES
            or len(entries) >= library.MAX_FILES
        ):
            raise ValueError("Skill snapshot too large.")
        entries.append((path, oid, int(size)))
    raw = git(
        "cat-file", "--batch", data=b"".join(oid + b"\n" for _, oid, _ in entries)
    )
    offset = 0
    files = []
    for path, oid, size in entries:
        header = oid + b" blob " + str(size).encode() + b"\n"
        if not raw.startswith(header, offset):
            raise ValueError("Unexpected Git object.")
        offset += len(header)
        files.append({"path": path, "text": raw[offset : offset + size].decode()})
        offset += size + 1
    data = {"revision": revision, "files": files}
    library.Library(data)
    return data


def write(data, path):
    raw = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()
    if len(raw) > library.MAX_BYTES:
        raise ValueError("Export exceeds the library size limit.")
    with os.fdopen(
        os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb"
    ) as out:
        out.write(raw)
