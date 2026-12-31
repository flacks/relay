"""Follow an approved edit from an isolated board into a real local branch."""

import json
import os
import socket
import subprocess
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor

import test_native_host
from test_native_runs import LIVE, Codex


class Integration(unittest.TestCase):
    def setUp(self):
        self.host = test_native_host.NativeHost()
        self.addCleanup(self.host.doCleanups)
        self.host.setUp()
        self.api = self.host.api
        home = self.host.base
        self.repo = home / "checkout"
        self.repo.mkdir()
        config = home / "identity"
        config.write_text("[user]\nname = Author\nemail = author@example.org\n")
        self.git_env = {
            "PATH": os.environ["PATH"],
            "LANG": "C.UTF-8",
            "GIT_CONFIG_GLOBAL": str(config),
            "GIT_CONFIG_NOSYSTEM": "1",
        }
        self.git("init", "-q", "-b", "master")
        docs = {
            "README.md": "# Relay\n\nSee this guide.\n",
            "peek/README.md": "# Peek\n\nOpen the board.\n",
        }
        (self.repo / "peek").mkdir()
        for path, text in docs.items():
            (self.repo / path).write_text(text)
        (self.repo / ".gitattributes").write_text("* text=auto eol=lf\n")
        self.git("add", ".")
        self.git("commit", "-qm", "Original guides")
        self.source = self.git("rev-parse", "HEAD")
        self.git("clone", "-q", "--bare", ".", str(home / "origin.git"))
        self.git("remote", "add", "origin", str(home / "origin.git"))
        self.remote = self.git("ls-remote", "origin")
        (home / "relay-source").write_text(
            json.dumps(
                {
                    "name": "Relay",
                    "revision": self.source,
                    "files": [{"path": k, "text": v} for k, v in docs.items()],
                    "routes": [],
                    "history": [],
                }
            )
        )
        socket_path = home / "codex.sock"
        self.provider = Codex(socket_path)
        self.addCleanup(self.provider.close)
        land = home / "land.sock"
        self.serve(land, config)
        self.host.env.update(
            CREDENTIALS_DIRECTORY=str(home),
            RELAY_CODEX_SOCKET=str(socket_path),
            RELAY_INTEGRATION_SOCKETS=json.dumps({"Relay": str(land)}),
        )
        self.addCleanup(self.host.stop)
        self.host.start()

    def git(self, *args):
        return subprocess.check_output(
            ["git", *args], cwd=self.repo, env=self.git_env, text=True, timeout=10
        ).strip()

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
                        [helper, self.repo, "master"],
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

    def accepted(self):
        self.provider.steps = [
            {
                "action": "patch",
                "edits": [
                    {
                        "path": "README.md",
                        "before": "See this guide.",
                        "after": "See [Peek](peek/README.md).",
                    },
                    {
                        "path": "peek/README.md",
                        "before": "Open the board.",
                        "after": "Open [the board](../README.md).",
                    },
                ],
            },
            {"action": "finish", "summary": "Linked both guides."},
        ]
        card = self.api("cli", ["add", "Relay", "Connect both guides", "--scope", "docs"])
        self.assertEqual(card["sourceRev"], self.source)
        tid = card["id"]
        self.api(
            "action",
            dict(
                op="start", expectedScope="docs", id=tid, rev=card["rev"], session="save", edit=True, **LIVE
            ),
        )
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline:
            view = self.api(f"task/{tid}")
            if view["task"]["stage"] != "Working":
                break
            time.sleep(0.03)
        task = view["task"]
        self.assertEqual(task["stage"], "Review", view["events"][-2:])
        self.assertTrue(view["review"]["passed"])
        request = {"op": "preview", "id": tid, "commit": task["commit"]}
        self.api("integration", request, 409)
        self.assertEqual(self.git("rev-parse", "HEAD"), self.source)
        self.api(
            "action",
            {"op": "accept", "id": tid, "rev": task["rev"], "oid": task["commit"]},
        )
        return request

    def test_confirmed_local_commit_and_restart(self):
        request = self.accepted()
        turns = len(self.provider.sent("turn/start"))
        argv = [str(request["id"]), request["commit"]]
        preview = self.api("cli", ["preview-integration", *argv])
        self.assertEqual(preview["status"], "ready")
        self.assertEqual(preview["branch"], "master")
        self.assertEqual(preview["head"], self.source)
        self.assertEqual(preview["source"], self.source)
        self.assertEqual(preview["commit"], request["commit"])
        self.assertEqual(preview["identity"], "Author <author@example.org>")
        self.assertEqual(sorted(preview["files"]), ["README.md", "peek/README.md"])
        self.assertTrue(preview["checks"])
        self.assertRegex(preview["token"], "^[0-9a-f]{64}$")
        self.assertEqual(self.git("rev-parse", "HEAD"), self.source)
        self.assertEqual(self.git("status", "--porcelain"), "")
        apply = dict(request, op="apply", token=preview["token"])
        result = self.api("integration", apply)
        self.assertEqual(result["status"], "integrated")
        self.api("integration", apply, 409)
        landed = self.git("rev-parse", "HEAD")
        self.assertEqual(result["landed"], landed)
        self.assertEqual(self.git("rev-parse", "HEAD^"), self.source)
        self.assertNotEqual(landed, request["commit"])
        self.assertEqual(
            self.git("show", "-s", "--format=%B"),
            f"Update 2 reviewed files\n\nRelay-Review: {request['commit']}",
        )
        self.assertEqual(
            self.git("log", "-1", "--format=%an <%ae>"), preview["identity"]
        )
        self.assertEqual(
            self.git("show", "HEAD:README.md"), "# Relay\n\nSee [Peek](peek/README.md)."
        )
        self.assertEqual(
            self.git("show", "HEAD:peek/README.md"),
            "# Peek\n\nOpen [the board](../README.md).",
        )
        self.host.stop()
        self.host.start()
        previous = self.api("integration", request)
        self.assertEqual(previous["status"], "integrated")
        self.assertEqual(previous["landed"], landed)
        self.assertNotIn("token", previous)
        self.api("integration", apply, 409)
        self.assertEqual(self.git("rev-parse", "HEAD"), landed)
        self.assertEqual(len(self.provider.sent("turn/start")), turns)
        self.assertEqual(self.git("ls-remote", "origin"), self.remote)
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_preview_is_bound_to_clean_branch_and_exact_tip(self):
        request = self.accepted()
        self.api("integration", dict(request, commit=self.source), 409)
        self.git("switch", "-qc", "other")
        self.api("integration", request, 409)
        self.git("switch", "-q", "master")
        draft = self.repo / "draft"
        draft.write_text("unsaved work\n")
        self.api("integration", request, 409)
        self.assertEqual(draft.read_text(), "unsaved work\n")
        draft.unlink()
        token = self.api("integration", request)["token"]
        self.api("integration", dict(request, op="apply", token="0" * 64), 409)
        self.assertEqual(self.git("rev-parse", "HEAD"), self.source)
        (self.repo / "unrelated").write_text("Concurrent work\n")
        self.git("add", "unrelated")
        self.git("commit", "-qm", "Concurrent work")
        tip = self.git("rev-parse", "HEAD")
        self.api(
            "cli",
            ["integrate", str(request["id"]), request["commit"], "--confirm", token],
            409,
        )
        self.assertEqual(self.git("rev-parse", "HEAD"), tip)
        preview = self.api("integration", request)
        self.assertEqual(preview["head"], tip)
        self.assertEqual(preview["source"], self.source)
        self.host.stop()
        self.host.start()
        self.api("integration", dict(request, op="apply", token=preview["token"]), 409)
        self.assertEqual(self.git("rev-parse", "HEAD"), tip)
        (self.repo / "README.md").write_text("# A different guide\n")
        self.git("commit", "-qam", "Concurrent guide change")
        changed = self.git("rev-parse", "HEAD")
        self.api("integration", request, 409)
        self.assertEqual(self.git("rev-parse", "HEAD"), changed)
        self.assertEqual(self.git("status", "--porcelain"), "")
        self.assertEqual(self.git("ls-remote", "origin"), self.remote)
