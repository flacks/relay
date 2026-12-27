"""Single-request helper for an operator-owned, non-bare skills checkout."""

import difflib
import hashlib
import json
import os
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

import library
import library_export

FIELDS = {
    "snapshot": set(),
    "head": set(),
    "history": set(),
    "version": {"commit"},
    "preview": {"text"},
    "commit": {"text", "token"},
}


def _header(text):
    lines = text.split("\n")
    if lines[0].strip() != "---":
        return ""
    for n, line in enumerate(lines[1:], 1):
        if line.rstrip() == "---":
            return "\n".join(lines[: n + 1]) + "\n"
    raise ValueError("Incomplete skill metadata.")


def _preview(path, old, new):
    if not new.strip() or new == old:
        raise ValueError("Make a change and keep the document nonempty.")
    if len(new.encode()) > library.MAX_DOC or library.CONTROL.search(new):
        raise ValueError("Use Markdown up to 256 KiB without control characters.")
    if path.split("/", 2)[2] == "SKILL.md" and (
        _header(old) != _header(new) or not new.removeprefix(_header(new)).strip()
    ):
        raise ValueError("Keep the skill metadata unchanged and include a body.")
    if any(line.startswith(("<<<<<<< ", ">>>>>>> ")) for line in new.split("\n")):
        raise ValueError("Remove conflict markers before review.")
    lines = difflib.unified_diff(
        old.splitlines(True), new.splitlines(True), "a/" + path, "b/" + path
    )
    return "".join(
        line if line.endswith("\n") else line + "\n\\ No newline at end of file\n"
        for line in lines
    )


class Checkout:
    def __init__(self, repo):
        self.repo = repo
        self.argv = [
            "git",
            "--no-replace-objects",
            "-C",
            repo,
            "-c",
            "core.hooksPath=/dev/null",
            "-c",
            "core.fsmonitor=false",
            "-c",
            "core.autocrlf=false",
        ]
        self.env = {
            "PATH": os.environ["PATH"],
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.environ.get("RELAY_GIT_CONFIG", os.devnull),
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_ALLOW_PROTOCOL": "",
            "LANG": "C.UTF-8",
        }

    def git(self, *args, data=b"", env=None):
        return subprocess.run(
            [*self.argv, *args],
            input=data,
            env=env or self.env,
            capture_output=True,
            check=True,
            timeout=10,
        ).stdout.decode()

    def base(self):
        if self.git("symbolic-ref", "-q", "HEAD").strip() != "refs/heads/main":
            raise ValueError("Check out the skills main branch before editing.")
        return self.git("rev-parse", "--verify", "refs/heads/main").strip()

    def clean(self, rev, path, before):
        if self.base() != rev:
            raise ValueError("Skills changed. Reload the library before editing.")
        if self.git("status", "--porcelain", "--untracked-files=normal") or any(
            (self.repo / ".git" / p).exists()
            for p in (
                "MERGE_HEAD",
                "CHERRY_PICK_HEAD",
                "REVERT_HEAD",
                "rebase-apply",
                "rebase-merge",
                "sequencer",
                "index.lock",
            )
        ):
            raise ValueError("Finish local changes in the skills checkout first.")
        file = self.repo / path
        if (
            file.resolve() != file.absolute()
            or not file.is_file()
            or file.read_bytes() != before.encode()
            or self.git("check-attr", "-a", "--", path)
        ):
            raise ValueError("Check the local Markdown file and Git attributes.")
        return stat.S_IMODE(file.stat().st_mode)

    def commit(self, rev, path, old, text):
        self.clean(rev, path, old)
        # Build the exact one-path tree without staging into the operator's index.
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(self.env, GIT_INDEX_FILE=tmp + "/index")
            self.git("read-tree", rev, env=env)
            blob = self.git("hash-object", "-w", "--stdin", data=text.encode()).strip()
            self.git("update-index", "--cacheinfo", f"100644,{blob},{path}", env=env)
            tree = self.git("write-tree", env=env).strip()
        new = self.git("commit-tree", tree, "-p", rev, "-m", "Update " + path).strip()
        # Prepare locks main (and its HEAD) at the reviewed revision. Closing
        # stdin aborts the transaction on any preflight or checkout failure.
        with subprocess.Popen(
            [*self.argv, "update-ref", "--stdin", "-m", "Relay skill edit"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=self.env,
            text=True,
        ) as proc:

            def send(msg, reply):
                proc.stdin.write(msg + "\n")
                proc.stdin.flush()
                if proc.stdout.readline() != reply + ": ok\n":
                    raise ValueError(
                        "Git could not confirm the edit. Check the checkout."
                    )

            send("start", "start")
            send(f"update refs/heads/main {new} {rev}\nprepare", "prepare")
            mode = self.clean(rev, path, old)
            try:
                self.git("read-tree", "-u", "-m", rev, new)
                (self.repo / path).chmod(mode, follow_symlinks=False)
                send("commit", "commit")
            except (OSError, subprocess.SubprocessError, ValueError) as exc:
                raise ValueError(
                    "Check main and staged changes before retrying."
                ) from exc
        return new

    def handle(self, action, data):
        keys = FIELDS.get(action)
        if action not in ("snapshot", "head") and keys is not None:
            keys = keys | {"revision", "id", "path"}
        if (
            not isinstance(data, dict)
            or set(data) != keys
            or not all(isinstance(v, str) for v in data.values())
        ):
            raise ValueError("Invalid skill request.")
        rev = self.base()
        if action == "head":
            return {"revision": rev}
        if action == "snapshot":
            return library_export.export(self.repo, rev)
        if data["revision"] != rev:
            raise ValueError("Skills changed. Reload the library before editing.")
        path = data["id"] + "/" + data["path"]
        match = library.DOCUMENT.fullmatch(path)
        if not match or match[3] != data["path"] or len(path) > 512:
            raise ValueError("Choose an existing Markdown document.")
        packet = library_export.export(self.repo, rev)
        row = next((entry for entry in packet["files"] if entry["path"] == path), None)
        if not row:
            raise ValueError("Choose a document from the library.")
        if action in ("history", "version"):
            log = self.git(
                "log",
                "--first-parent",
                "-20",
                "--format=%H %cs",
                "--diff-filter=AM",
                rev,
                "--",
                path,
            )
            versions = [{"commit": s[:40], "date": s[41:]} for s in log.splitlines()]
            if action == "history":
                return {"revision": rev, "versions": versions}
            commit = data["commit"]
            if not any(v["commit"] == commit for v in versions):
                raise ValueError("Choose a version from the file history.")
            mode, kind, oid, size = (
                self.git("ls-tree", "-l", commit, "--", path).split("\t")[0].split()
            )
            if mode != "100644" or kind != "blob" or int(size) > library.MAX_DOC:
                raise ValueError("Unavailable Markdown version.")
            text = self.git("cat-file", "blob", oid)
            if library.CONTROL.search(text):
                raise ValueError("Unavailable Markdown version.")
            return {"revision": rev, "text": text}

        old, text = row["text"], data["text"]
        diff = _preview(path, old, text)
        row["text"] = text
        if (
            len(json.dumps(packet, ensure_ascii=False, separators=(",", ":")).encode())
            > library.MAX_BYTES
        ):
            raise ValueError("Edit exceeds the library size limit.")
        token = hashlib.sha256(f"{rev}\x00{path}\x00{text}".encode()).hexdigest()
        if action == "preview":
            return {"revision": rev, "diff": diff, "token": token}
        if data["token"] != token:
            raise ValueError("Review this exact change before committing.")
        packet["revision"] = self.commit(rev, path, old, text)
        return packet


def request(repo, action, data):
    try:
        return Checkout(repo).handle(action, data)
    except (OSError, subprocess.SubprocessError, UnicodeError) as exc:
        raise ValueError(
            "Check the skills checkout, main branch and Git identity."
        ) from exc


if __name__ == "__main__":
    os.umask(0o077)
    try:
        action, data = json.loads(sys.stdin.buffer.readline(library.EDIT_LIMIT + 2048))
        response = request(Path(sys.argv[1]), action, data)
    except ValueError as err:
        response = {"error": str(err)[:140]}
    print(json.dumps(response, ensure_ascii=False, separators=(",", ":")))
