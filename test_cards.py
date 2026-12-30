"""Card transactions on a disposable board, with local Git and scripted replies."""

import os
import subprocess
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

import board_fixture as board
import git_project
import host
from test_ask import REQ, SOURCE
from test_git_review import replay
from test_retrieval import action, view


class Cards(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(host, "DB", root / "board.db"))
        self.enterContext(
            patch.dict(
                os.environ,
                RELAY_CODEX_SOCKET="",
                RELAY_SUBQ_URL="",
                RELAY_STRATA="mock",
                RELAY_MATRIX_SOCKET="",
                RELAY_EMBED_URL="",
            )
        )
        host.init()

    def test_failed_creation_releases_source_key_for_concurrent_retries(self):
        self.enterContext(patch.object(host, "SOURCE", SOURCE))
        request = {
            "op": "from-source",
            "key": "18f85d94-0e48-466a-8186-c55af434710c",
            "query": REQ,
            "text": "Verify the cost",
            "refs": [1],
        }
        with host.transaction(True) as db:
            db.execute("""CREATE TRIGGER reject_creation BEFORE INSERT ON events
                WHEN NEW.kind='created' BEGIN SELECT RAISE(ABORT,'test'); END""")
        with self.assertRaises(subprocess.CalledProcessError):
            host.change(request)
        with host.transaction(True) as db:
            for table in ("tasks", "investigations", "events"):
                self.assertIsNone(db.execute(f"SELECT 1 FROM {table}").fetchone())
            db.execute("DROP TRIGGER reject_creation")
        with ThreadPoolExecutor(2) as pool:
            first, second = pool.map(host.change, [request.copy(), request.copy()])
        self.assertEqual(first["id"], second["id"])
        self.assertEqual([t["id"] for t in host.read("/api/board")], [first["id"]])
        detail = view(first)
        self.assertEqual(detail["investigation"]["question"], REQ["question"])
        self.assertEqual([e["kind"] for e in detail["events"]], ["created"])

    def test_stale_fork_and_failed_session_copy_leave_no_child_history(self):
        parent = host.change(
            {"op": "add", "project": "Sundial", "text": "Inspect labels"}
        )
        with host.transaction(True) as db:
            db.execute(
                """INSERT INTO codex_sessions(task,model,thread,turn,turns,mode)
                VALUES(?,?,'original','confirmed',2,'saved')""",
                (parent["id"], parent["model"]),
            )
        current = action(parent, "note", text="Keep the label visible")
        fork = {"text": "Check smaller widths", "inheritSession": True}
        with self.assertRaises(ValueError):
            action(parent, "fork", **fork)
        with host.transaction(True) as db:
            db.execute("""CREATE TRIGGER reject_link BEFORE INSERT ON codex_sessions
                WHEN NEW.mode='fork' BEGIN SELECT RAISE(ABORT,'test'); END""")
        with self.assertRaises(subprocess.CalledProcessError):
            action(current, "fork", **fork)
        with host.transaction(True) as db:
            for table in ("events", "codex_sessions"):
                self.assertIsNone(
                    db.execute(
                        f"SELECT 1 FROM {table} WHERE task!=?", (parent["id"],)
                    ).fetchone()
                )
            self.assertEqual(db.execute("SELECT count(*) FROM tasks").fetchone()[0], 1)
            db.execute("DROP TRIGGER reject_link")
        child = action(current, "fork", **fork)
        self.assertEqual(child["parent"], parent["id"])
        detail = view(child)
        self.assertEqual(detail["session"]["mode"], "fork")
        self.assertEqual(
            [e["kind"] for e in detail["events"]], ["created", "note", "fork"]
        )

    def test_import_is_atomic_and_splits_by_unicode_character(self):
        body = "🙂" * 3999 + "Ω" + "last"
        raw = host.dump(
            {"type": "event_msg", "payload": {"type": "user_message", "message": body}}
        ).encode()
        with host.transaction(True) as db:
            db.execute("""CREATE TRIGGER reject_import BEFORE INSERT ON events
                WHEN NEW.kind='import' BEGIN SELECT RAISE(ABORT,'test'); END""")
        with self.assertRaises(subprocess.CalledProcessError):
            host.import_transcript("Sundial", "Unicode", raw)
        with host.transaction(True) as db:
            self.assertIsNone(db.execute("SELECT 1 FROM tasks").fetchone())
            self.assertIsNone(db.execute("SELECT 1 FROM events").fetchone())
            db.execute("DROP TRIGGER reject_import")
        card = host.import_transcript("Sundial", "Unicode", raw)
        events = view(card)["events"]
        self.assertEqual(
            [event["kind"] for event in events], ["created", "user", "user", "import"]
        )
        self.assertEqual(
            [event["text"] for event in events[1:3]], [body[:4000], "last"]
        )
        self.assertEqual(
            events[-1]["text"], "1 visible messages. No native session state or tools."
        )

    def test_fork_rechecks_source_bytes_even_at_same_revision(self):
        task = host.change({"op": "add", "project": "Sundial", "text": "Parent"})
        invoke = host.invoke

        def race(command, payload):
            if command[-1] == "create":
                with host.transaction(True) as db:
                    db.execute("UPDATE tasks SET files='{}' WHERE id=?", (task["id"],))
            return invoke(command, payload)

        with (
            patch.object(host, "invoke", race),
            self.assertRaisesRegex(ValueError, "Task changed"),
        ):
            action(task, "fork", text="New work")
        self.assertEqual([t["id"] for t in host.read("/api/board")], [task["id"]])

    def review(self):
        card = host.change(
            {"op": "add", "project": git_project.PROJECT, "text": "Fix the timer"}
        )
        run = replay(card["id"])
        detail = view(card)
        self.assertEqual(detail["task"]["stage"], "Review")
        return run, detail

    def test_accept_rechecks_receipt_after_git_confirmation(self):
        run, before = self.review()
        card = before["task"]
        confirm = git_project.confirm

        def replace_receipt(*args, **kwargs):
            confirm(*args, **kwargs)
            # Same task revision and commit, different receipt before the write.
            with host.transaction(True) as db:
                db.execute(
                    "UPDATE git_reviews SET result=json_set(result,'$.tree',?) WHERE run=?",
                    ("0" * 40, run),
                )

        with (
            patch.object(git_project, "confirm", replace_receipt),
            self.assertRaises(ValueError),
        ):
            action(card, "accept", oid=card["commit"])
        after = view(card)
        self.assertEqual(after["review"]["tree"], "0" * 40)
        self.assertEqual(after["task"]["stage"], "Review")
        self.assertEqual(after["events"], before["events"])

    def test_approval_rechecks_read_only_receipt_without_a_commit(self):
        _, reviewed = self.review()
        card = action(reviewed["task"], "fork", text="Inspect the corrected timer")
        with host.transaction(True) as db:
            board.apply(db, card, "start", confirm=True)
            run = host.last_start(db, card["id"])
        with patch.object(
            host,
            "completion",
            return_value=host.dump({"action": "finish", "summary": "Checked."}),
        ):
            host.work(card["id"], run)
        before = view(card)
        self.assertEqual(before["task"]["stage"], "Review")
        self.assertFalse(before["task"]["commit"])
        self.assertTrue(before["review"])
        invoke = host.invoke

        def race(command, payload):
            if command[-1] == "action":
                with host.transaction(True) as db:
                    db.execute("DELETE FROM git_reviews WHERE run=?", (run,))
            return invoke(command, payload)

        with (
            patch.object(host, "invoke", race),
            self.assertRaisesRegex(ValueError, "Task changed"),
        ):
            action(before["task"], "accept")
        self.assertEqual(view(card)["task"], before["task"])

    def test_failed_learning_update_rolls_back_approval_and_event(self):
        run, before = self.review()
        card = before["task"]
        with host.transaction(True) as db:
            db.execute("""CREATE TRIGGER reject_evidence BEFORE UPDATE ON lesson_sources
                BEGIN SELECT RAISE(ABORT,'test'); END""")
        with self.assertRaises(subprocess.CalledProcessError):
            action(card, "accept", oid=card["commit"])
        after = view(card)
        self.assertEqual(after["task"]["stage"], "Review")
        self.assertEqual(after["events"], before["events"])
        link = "SELECT accepted FROM lesson_sources WHERE run=?"
        with host.transaction(True) as db:
            self.assertIsNone(db.execute(link, (run,)).fetchone()[0])
            db.execute("DROP TRIGGER reject_evidence")
        self.assertEqual(action(card, "accept", oid=card["commit"])["stage"], "Done")
        accepted = [e["seq"] for e in view(card)["events"] if e["kind"] == "accepted"]
        with host.transaction() as db:
            self.assertEqual(accepted, [db.execute(link, (run,)).fetchone()[0]])
