"""Exercise the native skill protocols against disposable private files only."""

import hashlib
import http.client
import json
import os
import select
import socket
import subprocess
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent
EXE = Path(os.getenv("RELAY_SKILLS_BINARY", ROOT / "build/relay-skills"))
ENV = {
    "PATH": os.environ["PATH"],
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_ALLOW_PROTOCOL": "",
}
ID = "testing/clock"
REF = "references/time/offset.md"
BODY = "---\nname: clock\ndescription: >-\n  Check calendar\n  boundaries.\n---\n# Clock\n\nUse a fixed timer.\n"
NOTES = "Use local time.\n" + "ü" * 200 + " Straße İstanbul spät\n"


def call(args, request=None, *, rc=0):
    line = "" if request is None else json.dumps(request, ensure_ascii=False) + "\n"
    run = subprocess.run(
        [EXE, *args],
        check=False,
        input=line,
        env=ENV,
        capture_output=True,
        text=True,
        timeout=15,
    )
    if run.returncode != rc:
        raise AssertionError((args, run.returncode, run.stderr))
    return json.loads(run.stdout)


class NativeSkills(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.repo = self.root / "skills"
        self.repo.mkdir()
        self.git("init", "-q", "-b", "main", "--object-format=sha1")
        self.git("config", "user.name", "Test Editor")
        self.git("config", "user.email", "editor@example.test")
        self.file = self.repo / ID / "SKILL.md"
        self.note = self.repo / ID / REF
        self.note.parent.mkdir(parents=True)
        self.file.write_text(BODY)
        self.file.chmod(0o640)
        self.note.write_text(NOTES)
        (self.repo / ID / "hidden.md").write_text("Not reviewed.")
        self.git("add", ".")
        self.git("commit", "-qm", "Initial")
        self.rev = self.git("rev-parse", "HEAD")
        self.page = {"revision": self.rev, "id": ID, "path": "SKILL.md"}
        self.edit = {**self.page, "text": BODY + "Check leap years.\n"}
        self.packet = {
            "revision": self.rev,
            "files": [
                {"path": f"{ID}/SKILL.md", "text": BODY},
                {"path": f"{ID}/{REF}", "text": NOTES},
            ],
        }

    def git(self, *args):
        return subprocess.check_output(
            ["git", "-C", self.repo, "-c", "core.hooksPath=/dev/null", *args],
            env=ENV,
            text=True,
            timeout=10,
        ).strip()

    def helper(self, action, data=None):
        return call([self.repo], [action, {} if data is None else data])

    def view(self, action, data, packet=None):
        return call(
            ["view"],
            {
                "snapshot": packet or self.packet,
                "action": action,
                "data": data,
            },
        )

    def test_read_search_and_offline_export(self):
        self.note.write_text("Uncommitted.\n")
        self.assertEqual(self.helper("snapshot"), self.packet)
        out = self.root / "export.json"
        args = ["export", self.repo, self.rev, out]
        call(args)
        self.assertEqual(out.stat().st_mode & 0o777, 0o600)
        self.assertIn("error", call(args, rc=1))
        self.assertEqual(json.loads(out.read_text()), self.packet)
        catalog = self.view("catalog", {})
        self.assertEqual(
            catalog["skills"],
            [
                {
                    "id": ID,
                    "category": "testing",
                    "name": "clock",
                    "description": "Check calendar boundaries.",
                    "references": [REF],
                }
            ],
        )
        self.assertEqual(self.view("read", self.page)["text"], BODY)
        self.assertIn("error", self.view("read", {**self.page, "revision": "0" * 40}))
        for query, expected in [
            ("STRASSE", "Straße"),
            ("SPÄT", "spät"),
            ("clock spät", "spät"),
        ]:
            (hit,) = self.view("search", {"revision": self.rev, "query": query})["hits"]
            self.assertEqual((hit["path"], hit["line"]), (REF, 2))
            self.assertIn(expected, hit["snippet"])

    def test_one_shot_socket_client(self):
        path = self.root / "skill.sock"
        with socket.socket(socket.AF_UNIX) as server, ThreadPoolExecutor(1) as pool:
            server.bind(str(path))
            server.listen(1)
            server.settimeout(5)
            response = pool.submit(call, ["client", path], ["snapshot", {}])
            stream, _ = server.accept()
            with stream:
                subprocess.run(
                    [EXE, self.repo],
                    stdin=stream,
                    stdout=stream,
                    env=ENV,
                    check=True,
                    timeout=12,
                )
            self.assertEqual(response.result(timeout=2), self.packet)
        self.assertIn("error", call(["client", path], ["head", {}]))

    def test_no_symlinks_duplicates_or_unreviewed_fields(self):
        self.assertIn("error", self.helper("head", {"unused": ""}))
        self.assertIn(
            "error", self.helper("preview", {**self.edit, "path": "hidden.md"})
        )
        for path in ["../SKILL.md", "references/../SKILL.md", "references/.env.md"]:
            self.assertIn("error", self.helper("preview", {**self.edit, "path": path}))
        for text in [
            "",
            BODY,
            BODY.replace("clock", "other"),
            BODY + "\0",
            BODY + "<<<<<<< refs",
            "x" * 262145,
        ]:
            self.assertIn("error", self.helper("preview", {**self.edit, "text": text}))
        for files in [self.packet["files"][1:], self.packet["files"] * 2]:
            self.assertIn(
                "error", self.view("catalog", {}, {**self.packet, "files": files})
            )
        self.note.unlink()
        self.note.symlink_to(self.file)
        self.git("add", ".")
        self.git("commit", "-qm", "Unsupported symlink")
        self.assertIn("error", self.helper("snapshot"))

    def test_preview_commit_history_and_restore(self):
        preview = self.helper("preview", self.edit)
        self.assertIn("+Check leap years.\n", preview["diff"])
        binding = f"{self.rev}\0{ID}/SKILL.md\0{self.edit['text']}"
        self.assertEqual(preview["token"], hashlib.sha256(binding.encode()).hexdigest())
        commit = {**self.edit, "token": preview["token"]}
        for item in ({"token": ""}, {"path": REF}, {"text": BODY + "Other\n"}):
            self.assertIn("error", self.helper("commit", {**commit, **item}))
        self.assertEqual(self.git("rev-parse", "main"), self.rev)
        result = self.helper("commit", commit)
        self.assertEqual(result, self.helper("snapshot"))
        self.assertEqual(self.file.stat().st_mode & 0o777, 0o640)
        self.assertEqual(self.git("status", "--porcelain"), "")
        self.assertEqual(self.git("diff", "--name-only", self.rev), f"{ID}/SKILL.md")
        self.assertEqual(
            self.git("log", "-1", "--format=%an/%cn"), "Test Editor/Test Editor"
        )
        self.assertIn("error", self.helper("commit", commit))
        target = {**self.page, "revision": result["revision"]}
        versions = self.helper("history", target)["versions"]
        self.assertEqual(
            [v["commit"] for v in versions], [target["revision"], self.rev]
        )
        prior = self.helper("version", {**target, "commit": self.rev})
        restore = {**target, "text": prior["text"]}
        token = self.helper("preview", restore)["token"]
        self.assertNotIn("error", self.helper("commit", {**restore, "token": token}))
        self.assertEqual(self.git("diff", self.rev, "main"), "")
        self.assertEqual(self.file.stat().st_mode & 0o777, 0o640)

    def test_dirty_or_locked_checkouts_are_preserved(self):
        commit = {**self.edit, "token": self.helper("preview", self.edit)["token"]}
        self.git("switch", "-qc", "other")
        self.assertIn("error", self.helper("commit", commit))
        self.git("switch", "-q", "main")
        for name in ("index.lock", "refs/heads/main.lock"):
            lock = self.repo / ".git" / name
            lock.touch()
            self.assertIn("error", self.helper("commit", commit))
            lock.unlink()
        self.note.write_text("Local draft\n")
        self.assertIn("error", self.helper("commit", commit))
        self.git("add", ".")
        self.assertIn("error", self.helper("commit", commit))
        self.assertEqual(self.git("show", f":{ID}/{REF}"), "Local draft")
        self.assertEqual(self.git("rev-parse", "main"), self.rev)
        self.assertEqual(self.file.read_text(), BODY)

    def test_ties_and_saved_excerpt_versions(self):
        text = '  Read the clock "verbatim" in Zürich.  \nKeep the café test.'
        files = [
            {"path": f"dev-{i:02d}/clock/SKILL.md", "text": "## Dates\n" + text}
            for i in range(13)
        ]
        packet = {"revision": "c" * 40, "files": files}
        data = {
            "task": {
                "stage": "Ready",
                "id": 13,
                "rev": 7,
                "title": "Clock tests",
                "project": "Trial",
                "brief": "",
            },
            "ratings": [
                {"skill": "dev-12/clock", "passage": text, "helpful": 2, "missed": 1}
            ],
        }
        rows = self.view("find", data, packet)
        self.assertEqual(
            [r["id"] for r in rows], ["dev-12/clock", "dev-00/clock", "dev-01/clock"]
        )
        self.assertEqual(
            rows[0]["reasons"],
            ["Task · clock", "This project · 2 helpful, 1 not useful"],
        )
        self.assertEqual(rows[0]["text"], text)
        self.assertEqual(
            rows[0]["version"],
            "32d26ca1ae8728022e402eb8495644399d3000018b0f091de299b1e67a5a83b7",
        )
        lesson = {"project": "Trial", "text": "Use a fixed timer.", "evidence": []}
        result = self.view("destinations", {"lesson": lesson, "query": "clock"})
        self.assertEqual(
            result["rows"],
            [{"id": ID, "reasons": ["Search · clock"], "included": True}],
        )

    def start_host(self, **settings):
        state = self.root / "state"
        state.mkdir(mode=0o700, exist_ok=True)
        tools = {"relay": ROOT / "relay", "relay-skills": EXE, "web": ROOT / "web"}
        for name in (
            "host",
            "worker",
            "peek",
            "bridge",
            "verify",
            "runner",
            "http",
            "git",
        ):
            tools[f"relay-{name}"] = ROOT / "build" / f"relay-{name}"
        for name, source in tools.items():
            dest = self.root / name
            if not dest.is_symlink():
                dest.symlink_to(source)
        child = subprocess.Popen(
            [self.root / "relay-host", self.root, "0"],
            cwd=self.root,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            text=True,
            env=dict(ENV, LANG="C.UTF-8", RELAY_DEMO="1", STATE_DIRECTORY=str(state), **settings),
        )
        self.addCleanup(self.stop_host, child)
        self.assertTrue(
            select.select([child.stdout], [], [], 10)[0], "Startup timed out"
        )
        line = child.stdout.readline().strip()
        self.assertRegex(line, r"^ready [1-9][0-9]*$")
        self.port = int(line.split()[1])
        return child

    @staticmethod
    def stop_host(child):
        if child.poll() is None:
            child.terminate()
            child.wait(timeout=5)
        child.stdout.close()

    def api(self, endpoint, data=None, *, reject=False):
        client = http.client.HTTPConnection("127.0.0.1", self.port, timeout=9)
        try:
            path = "/api/" + endpoint
            if data is None:
                client.request("GET", path)
            else:
                client.request(
                    "POST",
                    path,
                    json.dumps(data),
                    headers={
                        "Content-Type": "application/json",
                        "X-Relay": "1",
                        "Origin": f"http://127.0.0.1:{self.port}",
                    },
                )
            with client.getresponse() as response:
                raw = response.read()
                if reject:
                    self.assertIn(response.status, (400, 409), (endpoint, raw[:240]))
                    self.assertIn("error", json.loads(raw))
                else:
                    self.assertEqual(response.status, 200, (endpoint, raw[:240]))
                return json.loads(raw)
        finally:
            client.close()

    def serve_skills(self):
        # Mirror Accept=true with one fresh process per Unix connection.
        path = self.root / "service.sock"
        server = self.enterContext(socket.socket(socket.AF_UNIX))
        server.bind(str(path))
        server.listen(4)

        def serve():
            while True:
                conn, _ = server.accept()
                with conn:
                    if not conn.recv(1, socket.MSG_PEEK):
                        return
                    subprocess.run(
                        [EXE, self.repo],
                        stdin=conn,
                        stdout=conn,
                        env=ENV,
                        check=True,
                        timeout=12,
                    )

        pool = self.enterContext(ThreadPoolExecutor(1))
        running = pool.submit(serve)

        def stop():
            with socket.socket(socket.AF_UNIX) as done:
                done.connect(str(path))
            running.result(timeout=15)

        self.addCleanup(stop)
        return str(path)

    def test_board_requires_a_real_preview_in_this_process(self):
        path = self.serve_skills()
        first = self.start_host(RELAY_LIBRARY_SOCKET=path)
        self.assertEqual(
            self.api("settings")["library"],
            {
                "revision": self.rev,
                "count": 1,
                "editable": True,
            },
        )
        self.assertTrue(self.api("library")["editable"])
        self.assertEqual(self.api("library/read", self.page)["text"], BODY)
        search = self.api("library/search", {"revision": self.rev, "query": "Straße"})
        self.assertEqual(search["hits"][0]["path"], REF)
        bare = self.helper("preview", self.edit)["token"]
        self.api("library/commit", {**self.edit, "token": bare}, reject=True)
        ticket = self.api("library/preview", self.edit)["token"]
        self.assertNotEqual(ticket, bare)
        self.api(
            "library/commit",
            {**self.edit, "token": ticket, "text": BODY + "oops"},
            reject=True,
        )
        self.api("library/commit", {**self.edit, "token": ticket}, reject=True)
        stale = self.api("library/preview", self.edit)["token"]
        self.stop_host(first)
        self.start_host(RELAY_LIBRARY_SOCKET=path)
        self.api("library/commit", {**self.edit, "token": stale}, reject=True)
        self.assertEqual(self.git("rev-parse", "main"), self.rev)
        preview = self.api("library/preview", self.edit)
        committed = self.api("library/commit", {**self.edit, "token": preview["token"]})
        current = {**self.page, "revision": committed["revision"]}
        self.assertEqual(current["revision"], self.git("rev-parse", "main"))
        self.assertEqual(self.api("library/read", current)["text"], self.edit["text"])
        self.assertEqual(
            self.api("settings")["library"]["revision"], current["revision"]
        )
        self.api("library/read", self.page, reject=True)
        self.note.write_text("External change.\n")
        self.git("commit", "-qam", "Outside")
        latest = self.api("library")["revision"]
        self.assertEqual(latest, self.git("rev-parse", "main"))
        history = self.api("library/history", {**current, "revision": latest})
        self.assertEqual(history["versions"][0]["commit"], committed["revision"])

    def test_static_board_guides_are_deliberate_and_immutable(self):
        path = self.root / "snapshot.json"
        call(["export", self.repo, self.rev, path])
        self.start_host(RELAY_LIBRARY=str(path))
        self.assertNotIn("editable", self.api("library"))
        self.api("library/preview", self.edit, reject=True)
        card = self.api(
            "action", {"op": "add", "project": "Sundial", "text": "Clock tests"}
        )
        key = {"id": card["id"], "rev": card["rev"]}
        (row,) = self.api("guides", {**key, "query": ID})
        self.assertEqual(row["text"], "Use a fixed timer.")
        self.assertNotIn(row["text"], json.dumps(self.api(f"task/{card['id']}")))
        include = {
            **key,
            "op": "include-guide",
            "version": row["version"],
            "line": row["line"],
            "skill": row["id"],
        }
        self.api("action", {**include, "body": "Override"}, reject=True)
        self.api("action", {**include, "version": "a" * 64}, reject=True)
        self.api("action", include)
        view = self.api(f"task/{card['id']}")
        self.assertEqual(view["guides"][0]["text"], row["text"])
        self.assertNotIn(NOTES, json.dumps(view))

    def test_learning_draft_and_commit_hold_the_accepted_evidence(self):
        from test_native_runs import Codex

        socket_path = self.root / "codex.sock"
        codex = Codex(socket_path)
        self.addCleanup(codex.close)
        codex.steps = [
            {
                "action": "finish",
                "summary": "Private report",
                "lesson": "Check clock rollover.",
            }
        ]
        # A reviewed task needs a checked project for accepted evidence.
        projects = self.root / "projects"
        projects.mkdir()
        (projects / "relay-project-clock").write_text(
            json.dumps(
                {
                    "project": "Clock",
                    "profile": "files",
                    "revision": "a" * 40,
                    "files": {"guide.md": "Original\n"},
                }
            )
        )
        self.start_host(
            RELAY_LIBRARY_SOCKET=self.serve_skills(),
            RELAY_CODEX_SOCKET=str(socket_path),
            RELAY_PROJECTS_DIR=str(projects),
        )
        (project,) = self.api("settings")["registered"]
        scope = project["scopes"][0]["id"]
        task = self.api(
            "action",
            {
                "op": "add",
                "project": project["project"],
                "text": "Private clock review",
                "sourceRev": project["revision"],
                "scope": scope,
            },
        )
        self.api(
            "action",
            {
                "op": "start",
                "id": task["id"],
                "rev": task["rev"],
                "expectedLive": True,
                "expectedScope": scope,
                "confirm": True,
                "session": "save",
            },
        )
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            current = self.api(f"task/{task['id']}")["task"]
            if current["stage"] != "Working":
                break
            time.sleep(0.05)
        self.assertEqual(current["stage"], "Review")
        (lesson,) = self.api("settings")["skills"]
        self.assertEqual(lesson["accepted"], 0)
        ref = {"lesson": lesson["id"], "accepted": 1, "rev": lesson["rev"]}
        target = {"id": ID, "revision": self.rev, **ref}
        self.api("library/lesson", target, reject=True)
        self.api("action", {"op": "accept", "id": task["id"], "rev": current["rev"]})
        choices = self.api("lesson-guides", {**ref, "query": ""})
        self.assertEqual([r["id"] for r in choices["rows"]], [ID])
        draft = self.api("library/lesson", target)
        self.assertIn("- Check clock rollover.", draft["text"])
        self.assertNotIn("Private", json.dumps(draft))
        edit = {**self.page, "text": draft["text"], "lesson": ref}
        ticket = self.api("library/preview", edit)["token"]
        self.api(
            "library/commit",
            {**self.page, "text": draft["text"], "token": ticket},
            reject=True,
        )
        self.assertEqual(self.git("rev-parse", "main"), self.rev)
        ticket = self.api("library/preview", edit)["token"]
        updated = self.api(
            "action",
            {
                "op": "skill",
                "id": ref["lesson"],
                "rev": ref["rev"],
                "action": "enable",
            },
        )
        self.api("library/commit", {**edit, "token": ticket}, reject=True)
        self.assertEqual(self.git("rev-parse", "main"), self.rev)
        self.api("library/preview", edit, reject=True)
        ref["rev"] = updated["rev"]
        ticket = self.api("library/preview", edit)["token"]
        result = self.api("library/commit", {**edit, "token": ticket})
        self.assertEqual(result["revision"], self.git("rev-parse", "main"))
        self.assertEqual(self.file.read_text(), draft["text"])
        included = self.api("lesson-guides", {**ref, "query": ID})
        self.assertTrue(included["rows"][0]["included"])
