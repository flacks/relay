"""Review only the two Markdown files from an exact, offline source export."""

import json
import os
import socket
import subprocess
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

import board_fixture as board
from testsupport import git_project, host


def snapshot(revision="a" * 40):
    return {
        "name": "Relay",
        "revision": revision,
        "files": [
            {
                "path": "README.md",
                "text": "# Relay\n\n"
                + "Thorough instructions. " * 180
                + "See this guide.\n",
            },
            {"path": "peek/README.md", "text": "# Peek\n\nOpen the board.\n"},
            {"path": "host.py", "text": "OUTSIDE THE TASK"},
        ],
    }


def add():
    return host.change(board.cli(["add", git_project.DOCS, "Connect the two guides"]))


def review(card, link="peek/README.md"):
    tid = card["id"]
    with board.write() as c:
        board.apply(c, card, "start", edit=True, confirm=True)
        run = board.last_start(c, tid)
    replies = [
        {
            "action": "patch",
            "edits": [
                {
                    "path": "README.md",
                    "before": "See this guide.",
                    "after": f"See [Peek]({link}).",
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
    with patch.object(host, "completion", side_effect=map(json.dumps, replies)):
        host.work(tid, run)
    return host.read(f"/api/task/{tid}")


class Documentation(unittest.TestCase):
    def test_shipped_guides_fit_the_editable_project(self):
        # An oversized fixed preset silently disappears from the project picker.
        root = Path(__file__).resolve().parent
        paths = ("README.md", "peek/README.md")
        self.assertLessEqual(sum((root / name).stat().st_size for name in paths), 13000)

    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(host, "DB", Path(tmp) / "db"))
        self.enterContext(patch.object(host, "SOURCE", snapshot()))
        host.init()

    def test_matrix_retries_the_same_event_without_locking_the_board(self):
        path = str(host.DB.parent / "notify.sock")
        self.enterContext(patch.dict(os.environ, RELAY_MATRIX_SOCKET=path))
        self.enterContext(patch.object(host.adapters, "live", return_value=True))
        result = review(add())
        preview = result["previews"][0]
        self.assertEqual(preview["delivery"], "queued")
        ticket = "relay-" + str(result["events"][-1]["seq"])
        expected = {
            "ID": ticket,
            "Project": "Relay docs",
            "Reason": "Testing requested",
        }
        self.assertEqual(json.loads(preview["data"]), expected)
        server = self.enterContext(socket.socket(socket.AF_UNIX))
        server.bind(path)
        server.listen()
        server.settimeout(5)
        expected_task = result["task"]
        for reply in [b"", b'{"OK":1}\n', b'{"OK":true}', b'{"OK":true}\n']:
            send = threading.Thread(target=host.next_alert)
            send.start()
            conn, _ = server.accept()
            with conn, conn.makefile("rb") as stream:
                conn.settimeout(5)
                line = stream.readline(512)
                self.assertTrue(line.endswith(b"\n"))
                self.assertEqual(json.loads(line), expected)
                with board.write() as c:
                    self.assertEqual(board.task(c, 1), expected_task)
                conn.sendall(reply)
            send.join(5)
            self.assertFalse(send.is_alive())
            host.init()
            # Restart migrates the card but retries the original alert verbatim.
            expected_task = dict(result["task"], project="Relay", scope="docs")
            if reply != b'{"OK":true}\n':
                self.assertEqual(
                    host.read("/api/task/1")["previews"][0]["delivery"], "retrying"
                )
                self.assertGreater(host.next_alert(), 0)
                with board.write() as c:
                    c.execute("UPDATE matrix_outbox SET due=0")
        latest = host.read("/api/task/1")
        self.assertEqual(latest["previews"][0]["delivery"], "sent")
        self.assertEqual(latest["task"], expected_task)
        self.assertEqual(latest["events"], result["events"])
        self.assertIsNone(host.next_alert())

    def test_sender_rechecks_after_busy_read_and_lost_delivery_receipt(self):
        self.enterContext(patch.dict(os.environ, RELAY_MATRIX_SOCKET="offline"))
        with patch.object(host.adapters, "live", return_value=True):
            ticket = review(add())["previews"][0]
        original = host.worker_action
        attempts = []

        def worker(command, request):
            self.assertEqual(command, "outbox")
            attempts.append(request["op"])
            if len(attempts) == 1:
                raise subprocess.CalledProcessError(75, command)
            result = original(command, request)
            if request["op"] == "result":
                raise OSError("reply lost after commit")
            return result

        def send(_path, alert):
            self.assertEqual(alert, json.loads(ticket["data"]))
            self.assertFalse(host.WORKER_LOCK.locked())
            return True

        with (
            patch.object(host.adapters, "send_matrix", side_effect=send) as sender,
            patch.object(host, "worker_action", side_effect=worker),
            patch.object(
                host.ALERTS, "wait", side_effect=[None, None, StopIteration]
            ) as wait,
            self.assertRaises(StopIteration),
        ):
            host.deliver_alerts()
        self.assertEqual(attempts, ["next", "next", "result", "next"])
        self.assertEqual([c.args[0] for c in wait.call_args_list], [5, 5, None])
        sender.assert_called_once()
        self.assertEqual(host.read("/api/task/1")["previews"][0]["delivery"], "sent")

    def test_matrix_only_queues_new_live_real_project_alerts(self):
        self.enterContext(patch.dict(os.environ, RELAY_MATRIX_SOCKET=""))
        with patch.object(host.adapters, "live", return_value=True):
            self.assertIsNone(review(add())["previews"][0]["delivery"])
        os.environ["RELAY_MATRIX_SOCKET"] = str(host.DB.parent / "offline")
        with patch.object(host.adapters, "live", return_value=False):
            self.assertIsNone(review(add())["previews"][0]["delivery"])
        host.init()
        self.assertIsNone(host.next_alert())
        self.assertFalse(set(host.PROJECTS) & set(host.matrix_projects()))
        self.assertIn("Relay code", host.matrix_projects())
        with patch.object(host.adapters, "live", return_value=True):
            demo = host.new("Canopy", "Demo")
            with board.write() as c:
                started = board.apply(c, demo, "start", confirm=True)["task"]
                board.apply(c, started, "failed", text="Not an alert")
            self.assertIsNone(host.next_alert())
            actual = review(add(), "missing.md")
        self.assertEqual(actual["previews"][0]["delivery"], "queued")
        self.assertEqual(host.next_alert(), 0)
        self.assertGreater(host.next_alert(), 0)

    def test_registration(self):
        stale = board.cli(["add", git_project.DOCS, "Stale"])
        with (
            patch.object(host, "SOURCE", snapshot("b" * 40)),
            self.assertRaises(ValueError),
        ):
            host.change(stale)
        broken = snapshot()
        broken["files"].append(broken["files"][0])
        large = snapshot()
        large["files"][0]["text"] = "🎵" * 3500
        binary = snapshot()
        binary["files"][0]["text"] += "\x00"
        for invalid in [None, broken, large, binary, snapshot("../invalid")]:
            with patch.object(host, "SOURCE", invalid), self.assertRaises(ValueError):
                add()
        self.assertEqual(host.read("/api/board"), [])

    def test_includes_both_documents_and_no_other_source(self):
        t = add()
        view = host.read(f"/api/task/{t['id']}")
        self.assertEqual(set(view["files"]), set(git_project.DOC_PATHS))
        self.assertEqual(t["sourceRev"], "a" * 40)
        for text in view["files"].values():
            self.assertIn(text, view["context"])
        self.assertNotIn("OUTSIDE THE TASK", str(view))
        self.assertLessEqual(len(view["context"].encode()), 20000)

    def test_fork_keeps_history_without_replaying_parent_instructions(self):
        original = add()
        with board.write() as c:
            board.event(c, original["id"], "guide", "Only touch Peek this time.")
        child = host.change(
            {
                "op": "fork",
                "id": original["id"],
                "rev": 0,
                "text": "Review only the main guide.",
            }
        )
        view = host.read(f"/api/task/{child['id']}")
        self.assertNotIn("Only touch Peek", view["context"])
        self.assertTrue(any("Only touch Peek" in e["text"] for e in view["events"]))
        with board.write() as c:
            board.event(c, child["id"], "guide", "Check the first paragraph.")
        self.assertIn(
            "Check the first paragraph",
            host.read(f"/api/task/{child['id']}")["context"],
        )

    def test_failed_link_remains_blocked(self):
        failed = review(add(), "missing.md")
        self.assertEqual(failed["task"]["stage"], "Blocked")
        self.assertFalse(failed["task"]["commit"])
        self.assertEqual(
            [t["name"] for t in failed["review"]["tests"] if not t["pass"]],
            ["Local links"],
        )

    def test_accepted_patch_and_snapshot_rotation(self):
        original = add()
        with patch.object(host, "SOURCE", snapshot("b" * 40)):
            other = add()
            self.assertNotEqual(other["base"], original["base"])
            view = review(original)
            t = view["task"]
            self.assertEqual(t["stage"], "Review")
            self.assertEqual(t["sourceRev"], "a" * 40)
            oid = t["commit"]
            with self.assertRaises(ValueError):
                host.download(t["id"], oid)
            action = {"id": t["id"], "rev": t["rev"]}
            done = host.change({**action, "op": "accept", "oid": oid})
            with self.assertRaises(ValueError):
                host.download(t["id"], "c" * 40)
            payload = host.download(t["id"], oid)
            self.assertEqual(payload, view["review"]["diff"])
            self.assertEqual(payload.count("diff --git "), 2)
            repo = git_project.task_repository(host.DB.parent, done)
            git_project.git(repo, "apply", "--check", "-", message=payload)
            self.assertEqual(
                git_project.git(repo, "rev-parse", "HEAD").strip(), t["base"]
            )
            self.assertFalse(git_project.git(repo, "remote"))
            self.assertEqual(git_project.git(repo, "status", "--porcelain"), "")
            fork = host.change(
                {**action, "op": "fork", "text": "Follow up", "rev": done["rev"]}
            )
            self.assertEqual(fork["base"], oid)
            self.assertEqual(fork["sourceRev"], t["sourceRev"])
            with board.read() as c:
                run = board.last_start(c, t["id"])
            git_project.git(
                repo, "update-ref", git_project.review_ref(t["id"], run), t["base"], oid
            )
            with self.assertRaises(ValueError):
                host.download(t["id"], oid)

    def test_patch_http(self):
        t = review(add())["task"]
        server = self.enterContext(host.serve(port=0))
        path = (
            f"http://127.0.0.1:{server.server_port}/api/patch/{t['id']}/{t['commit']}"
        )
        client = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with self.assertRaises(urllib.error.HTTPError) as err:
            client.open(path, timeout=6)
        self.assertEqual(err.exception.code, 409)
        err.exception.close()
        host.change(
            {"op": "accept", "id": t["id"], "rev": t["rev"], "oid": t["commit"]}
        )
        with client.open(path, timeout=6) as res:
            self.assertEqual(res.headers.get_content_type(), "text/x-patch")
            self.assertTrue(
                res.headers["Content-Disposition"].startswith("attachment;")
            )
            self.assertEqual(res.read().decode(), host.download(t["id"], t["commit"]))
