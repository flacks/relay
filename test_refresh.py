"""Refresh a selected project from a disposable checkout through the real Git helper."""

import json
import os
import socket
import subprocess
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor

import test_native_host

NAME = "Sample"
GUIDE = "README.md"
MANIFEST = "web/Cargo.toml"


class Refresh(unittest.TestCase):
    def setUp(self):
        self.host = test_native_host.NativeHost()
        self.addCleanup(self.host.doCleanups)
        self.host.setUp()
        self.api = self.host.api
        home = self.host.base
        self.repo = home / "checkout"
        (self.repo / "web").mkdir(parents=True)
        config = home / "identity"
        config.write_text("[user]\nname = Author\nemail = author@example.org\n")
        self.git_env = {
            "PATH": os.environ["PATH"],
            "LANG": "C.UTF-8",
            "GIT_CONFIG_GLOBAL": str(config),
            "GIT_CONFIG_NOSYSTEM": "1",
        }
        self.git("init", "-q", "-b", "dev")
        files = {GUIDE: "# First guide\n", MANIFEST: '[package]\nname = "example"\n'}
        for path, text in files.items():
            (self.repo / path).write_text(text)
        self.source = self.commit("Original project")
        self.request = {"op": "preview", "project": NAME, "source": self.source}
        projects = home / "projects"
        projects.mkdir()
        self.bundle = projects / "relay-project-sample"
        self.bundle.write_text(
            json.dumps(
                {
                    "project": NAME,
                    "revision": self.source,
                    "profile": "files",
                    "files": files,
                }
            )
        )
        land = home / "land.sock"
        self.serve(land, config)
        self.host.env.update(
            RELAY_PROJECTS_DIR=str(projects),
            RELAY_INTEGRATION_SOCKETS=json.dumps({NAME: str(land)}),
        )
        self.addCleanup(self.host.stop)
        self.host.start()

    def git(self, *args):
        return subprocess.check_output(
            ["git", *args], cwd=self.repo, env=self.git_env, text=True, timeout=10
        ).strip()

    def commit(self, message):
        self.git("add", ".")
        self.git("commit", "-qm", message)
        return self.git("rev-parse", "HEAD")

    def serve(self, path, config):
        helper = (self.host.root / "relay-host").resolve().with_name("relay-land")
        server = self.enterContext(socket.socket(socket.AF_UNIX))
        server.bind(str(path))
        server.listen(4)
        server.settimeout(0.1)
        closed = threading.Event()

        def run():
            while not closed.is_set():
                try:
                    conn, _ = server.accept()
                except TimeoutError:
                    continue
                with conn:
                    subprocess.run(
                        [helper, self.repo, "dev", NAME, GUIDE, MANIFEST],
                        stdin=conn,
                        stdout=conn,
                        env={
                            "PATH": os.environ["PATH"],
                            "RELAY_GIT_CONFIG": str(config),
                        },
                        cwd=self.host.base,
                        timeout=15,
                        check=True,
                    )

        pool = self.enterContext(ThreadPoolExecutor(1))
        self.addCleanup(pool.submit(run).result, 17)
        self.addCleanup(closed.set)

    def registration(self):
        settings = self.api("settings")
        self.assertEqual(settings["refreshProjects"], [NAME])
        (project,) = settings["registered"]
        self.assertEqual(project["project"], NAME)
        return project

    def check_task(self, card, revision, phrase):
        tid = str(card["id"])
        self.assertEqual(self.api(f"task/{tid}")["task"]["sourceRev"], revision)
        self.assertIn(phrase, self.api("cli", ["read", tid, GUIDE]))
        self.assertIn("example", self.api("cli", ["read", tid, MANIFEST]))

    def check_status(self, source, head):
        self.assertEqual(
            self.api("refresh", dict(self.request, op="status", source=source)),
            {
                "status": "current" if head == source else "changed",
                "project": NAME,
                "source": source,
                "branch": "dev",
                "head": head,
            },
        )

    def test_refresh_preserves_unsaved_work_and_pins_each_task_across_restart(self):
        installed = self.bundle.read_bytes()
        before = self.registration()
        self.assertEqual(before["revision"], self.source)
        self.check_status(self.source, self.source)
        current = self.api("refresh", self.request)
        self.assertEqual(current["status"], "current")
        self.assertNotIn("token", current)
        old = self.api("cli", ["add", NAME, "Before refresh"])
        (self.repo / GUIDE).write_text("# Published guide\n")
        (self.repo / "notes").write_text("Out of scope\n")
        head = self.commit("Update guide and unrelated notes")
        (self.repo / GUIDE).write_text("# Private staged draft\n")
        self.git("add", GUIDE)
        (self.repo / "notes").write_text("Private notes\n")
        self.check_status(self.source, head)
        preview = self.api("cli", ["preview-refresh", NAME, self.source])
        self.assertEqual(preview["status"], "ready")
        self.assertEqual(preview["project"], NAME)
        self.assertEqual(preview["branch"], "dev")
        self.assertEqual(preview["source"], self.source)
        self.assertEqual(preview["head"], head)
        self.assertEqual(preview["files"], [GUIDE])
        self.assertIn("First guide", preview["diff"])
        self.assertIn("Published guide", preview["diff"])
        self.assertNotIn("Out of scope", preview["diff"])
        self.assertNotIn("Private", json.dumps(preview))
        self.assertRegex(preview["token"], "^[0-9a-f]{64}$")
        self.assertEqual(self.registration(), before)
        (self.repo / MANIFEST).write_text("Private unstaged draft\n")
        dirty = self.git("diff", "HEAD")
        staged = self.git("diff", "--cached")
        apply = dict(self.request, op="apply", token=preview["token"])
        result = self.api("refresh", apply)
        self.assertEqual(result["status"], "refreshed")
        self.assertEqual(result["head"], head)
        self.api("refresh", apply, 409)
        self.api("refresh", self.request, 409)
        self.assertEqual(self.registration()["revision"], head)
        self.check_status(head, head)
        self.api(
            "action",
            {
                "op": "add",
                "project": NAME,
                "text": "Stale browser draft",
                "scope": before["scopes"][0]["id"],
                "sourceRev": self.source,
            },
            409,
        )
        new = self.api("cli", ["add", NAME, "After refresh"])
        self.check_task(old, self.source, "First guide")
        self.check_task(new, head, "Published guide")
        self.host.stop()
        self.host.start()
        self.assertEqual(self.registration()["revision"], head)
        self.check_task(old, self.source, "First guide")
        self.check_task(new, head, "Published guide")
        self.assertEqual(
            self.api("cli", ["add", NAME, "After restart"])["sourceRev"], head
        )
        self.assertEqual(self.bundle.read_bytes(), installed)
        self.assertEqual(self.git("rev-parse", "HEAD"), head)
        self.assertEqual(self.git("diff", "HEAD"), dirty)
        self.assertEqual(self.git("diff", "--cached"), staged)

    def test_recheck_tip_and_expire_unconfirmed_previews_on_restart(self):
        (self.repo / GUIDE).write_text("# Second guide\n")
        self.commit("Update guide")
        token = self.api("refresh", self.request)["token"]
        (self.repo / "notes").write_text("Unrelated committed change\n")
        tip = self.commit("Advance dev")
        argv = ["refresh", NAME, self.source, "--confirm"]
        self.api("cli", [*argv, token], 409)
        self.assertEqual(self.registration()["revision"], self.source)
        pending = self.api("refresh", self.request)
        self.assertEqual(pending["head"], tip)
        self.host.stop()
        self.host.start()
        self.api("cli", [*argv, pending["token"]], 409)
        token = self.api("refresh", self.request)["token"]
        self.api("cli", [*argv, "0" * 64], 409)
        self.assertEqual(self.registration()["revision"], self.source)
        result = self.api("cli", [*argv, token])
        self.assertEqual(result["status"], "refreshed")
        self.assertEqual(self.registration()["revision"], tip)
        self.api("cli", [*argv, token], 409)

    def test_new_operator_bundle_takes_precedence_even_at_the_same_revision(self):
        (self.repo / "notes").write_text("Only an unrelated path changed\n")
        tip = self.commit("Advance the branch without editing registered files")
        preview = self.api("refresh", self.request)
        self.assertEqual(preview["files"], [])
        self.assertEqual(preview["diff"], "")
        self.api("refresh", dict(self.request, op="apply", token=preview["token"]))
        self.assertEqual(self.registration()["revision"], tip)
        self.host.stop()
        replacement = json.loads(self.bundle.read_text())
        replacement["files"][GUIDE] = "# Operator guide\n"
        self.bundle.write_text(json.dumps(replacement))
        self.host.start()
        self.assertEqual(self.registration()["revision"], self.source)
        self.api("refresh", self.request, 409)
        card = self.api("cli", ["add", NAME, "Operator registration"])
        self.check_task(card, self.source, "Operator guide")

    def test_two_clients_can_publish_the_same_preview_only_once(self):
        (self.repo / GUIDE).write_text("# Next revision\n")
        head = self.commit("Advance the selected files")
        previews = [self.api("refresh", self.request) for _ in range(2)]
        self.assertNotEqual(previews[0]["token"], previews[1]["token"])
        confirmations = [
            dict(self.request, op="apply", token=p["token"]) for p in previews
        ]
        start = threading.Barrier(2, timeout=5)

        def confirm(intent):
            start.wait()
            return self.host.http("/api/refresh", intent)[0]

        with ThreadPoolExecutor(2) as clients:
            self.assertEqual(sorted(clients.map(confirm, confirmations)), [200, 409])
        self.assertEqual(self.registration()["revision"], head)
        for intent in confirmations:
            self.api("refresh", intent, 409)
        (saved,) = self.host.base.glob("registration-*.json")
        self.assertEqual(saved.stat().st_mode & 0o777, 0o600)
        self.assertNotIn("token", json.loads(saved.read_bytes()))

        # Losing the saved snapshot must not silently retarget a new task.
        saved.write_text("{}")
        self.assertEqual(self.api("settings")["registered"], [])
        self.api("cli", ["add", NAME, "No fallback"], 503)

    def test_missing_registered_file_keeps_the_last_good_snapshot(self):
        self.api("refresh", dict(self.request, project="Other"), 409)
        self.api("refresh", dict(self.request, source="a" * 40), 409)
        (self.repo / MANIFEST).unlink()
        self.commit("Remove manifest")
        self.api("refresh", self.request, 409)
        self.assertEqual(self.registration()["revision"], self.source)
        card = self.api("cli", ["add", NAME, "Use previous snapshot"])
        self.check_task(card, self.source, "First guide")
