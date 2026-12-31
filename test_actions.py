"""Native board transactions on disposable SQLite boards, without providers."""

import json
import os
import subprocess
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

import board_fixture as board
from testsupport import host


class Actions(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(host, "DB", root / "board.db"))
        self.enterContext(patch.dict(os.environ, {"RELAY_CODEX_SOCKET": ""}))
        host.init(seed=True)

    def update(self, tid=1, **fields):
        with board.write() as c:
            task = board.task(c, tid) | fields
            c.execute("UPDATE tasks SET data=? WHERE id=?", (host.dump(task), tid))
            return task

    def change(self, op, rev=0, tid=1, **options):
        return host.change(dict(op=op, id=tid, rev=rev, **options))

    def native(self, op, **options):
        return host.invoke(
            [host.WORKER, host.DB, "action"], dict(op=op, id=1, rev=0, **options)
        )

    def test_snapshot_reads_only_the_existing_board_even_with_uri_characters(self):
        path = host.DB.parent / "board #1 ? mode=rw % λ.sqlite3"
        with patch.object(host, "DB", path):
            with self.assertRaises(subprocess.CalledProcessError):
                host.project_snapshot("task", 1)
            self.assertFalse(path.exists())
            host.init(seed=True)
            original = path.read_bytes()
            # Verify the worker can operate with read-only file permissions.
            with board.read() as reader:
                before = board.task(reader, 1)
            path.chmod(0o400)
            try:
                snapshot = host.project_snapshot("task", 1)
                self.assertEqual(host.decode_task(snapshot["data"]), before)
                with self.assertRaisesRegex(ValueError, "Unknown task"):
                    host.project_snapshot("task", 404)
            finally:
                path.chmod(0o600)
            self.assertEqual(path.read_bytes(), original)
            changed = self.change("priority")
            self.assertEqual(changed["rev"], before["rev"] + 1)
            snapshot = host.project_snapshot("task", 1)
            self.assertEqual(host.decode_task(snapshot["data"]), changed)

    def test_snapshot_waits_for_pending_commit(self):
        with ThreadPoolExecutor(max_workers=1) as pool:
            with board.write() as writer:
                writer.execute(
                    "UPDATE tasks SET data=json_set(data,'$.title','Updated') WHERE id=1"
                )
                future = pool.submit(host.project_snapshot, "task", 1)
                with self.assertRaises(TimeoutError):
                    future.result(timeout=0.1)
            self.assertEqual(
                host.decode_task(future.result()["data"])["title"], "Updated"
            )

    def test_actions_use_stored_task_and_preserve_events(self):
        note = "Use two columns · 漢字"
        with patch.object(host, "invoke", wraps=host.invoke) as invoke:
            self.change("note", text="  " + note)
            self.change("priority", 1)
            self.change("checkpoint", 2, text="Check narrow screens.")
            task = self.change("assign", 3, **host.adapters.DEFAULT)
        self.assertEqual(
            [call.args[0] for call in invoke.call_args_list],
            [[host.WORKER, host.DB, "action"]] * 4,
        )
        self.assertEqual(task["rev"], 4)
        self.assertTrue(task["priority"])
        self.assertEqual(task["brief"], "Check narrow screens.")
        for key, value in host.adapters.DEFAULT.items():
            self.assertEqual(task[key], value)
        with board.read() as c:
            self.assertEqual(board.task(c, 1), task)
            rows = c.execute("SELECT kind,text FROM events WHERE task=1 ORDER BY seq")
            self.assertEqual(
                [tuple(row) for row in rows][-4:],
                [
                    ("note", note),
                    ("priority", "Pinned"),
                    ("checkpoint", task["brief"]),
                    ("assigned", " · ".join(host.adapters.DEFAULT.values())),
                ],
            )

    def test_demo_memory_uses_stored_values_and_rolls_back_on_preview_failure(self):
        with board.write() as db:
            before = board.task(db, 1)
            db.execute("""CREATE TRIGGER no_preview BEFORE INSERT ON previews
                BEGIN SELECT RAISE(ABORT,'test'); END""")
        with self.assertRaises(subprocess.CalledProcessError):
            self.change("memory")
        with board.write() as db:
            self.assertEqual(board.task(db, 1), before)
            db.execute("DROP TRIGGER no_preview")
        enabled = self.native("memory", task={"title": "untrusted"})["task"]
        self.assertTrue(enabled["recall"])
        self.assertFalse(self.change("memory", 1)["recall"])
        with board.read() as db:
            rows = db.execute(
                "SELECT channel,data FROM previews WHERE task=1"
            ).fetchall()
        self.assertEqual([r[0] for r in rows], ["memory-mcp"])
        self.assertEqual(
            json.loads(rows[0][1]),
            {
                "method": "tools/call",
                "params": {
                    "name": "search_memories",
                    "arguments": {
                        "project": before["project"],
                        "query": before["title"],
                        "limit": 2,
                        "include_historical": False,
                    },
                },
            },
        )

    def test_private_entry_point_rejects_internal_actions_and_untrusted_state(self):
        for op in (
            "start",
            "resume",
            "worker",
            "passed",
            "include-memory",
            "interrupt",
        ):
            with (
                self.subTest(op=op),
                self.assertRaisesRegex(ValueError, "Unknown action"),
            ):
                self.native(op, text="Untrusted")
        # Approval is now a native action but needs a host-verified snapshot.
        with self.assertRaisesRegex(ValueError, "Task changed"):
            self.native("accept", task={"id": 1, "stage": "Review"})
        with self.assertRaisesRegex(ValueError, "Action unavailable"):
            self.native("stop", task={"id": 1, "stage": "Working"}, effect="generate")
        with self.assertRaisesRegex(ValueError, "Unknown task"):
            self.change("priority", tid=404)
        with self.assertRaisesRegex(ValueError, "Write a note"):
            self.change("checkpoint", text="é" * 1501)
        with self.assertRaisesRegex(ValueError, "Invalid provider"):
            self.change("assign", worker="openai", model="unlisted")
        with board.read() as c:
            self.assertEqual(board.task(c, 1)["rev"], 0)

    def test_legacy_openai_defaults_survive_a_native_edit(self):
        self.update(**(host.adapters.DEFAULT | {"effort": None}))
        task = self.change("note", text="Keep the current route")
        self.assertEqual(task["effort"], "medium")
        with board.read() as c:
            self.assertEqual(board.task(c, 1), task)

    def test_concurrent_clicks_cannot_toggle_twice(self):
        def click(_):
            try:
                return self.native("priority")["task"]["priority"]
            except ValueError as exc:
                return str(exc)

        with ThreadPoolExecutor(2) as pool:
            self.assertCountEqual(
                pool.map(click, range(2)),
                [True, "Task changed. Refresh and try again."],
            )
        with board.read() as c:
            self.assertEqual(board.task(c, 1)["rev"], 1)
            rows = c.execute("SELECT seq FROM events WHERE task=1 AND kind='priority'")
            self.assertEqual(len(rows.fetchall()), 1)

    def review(self):
        task = self.update(stage="Review", base="a" * 40, commit="b" * 40)
        with board.write() as c:
            c.execute("INSERT INTO task_guides VALUES(1,'clock','{}')")
            c.execute(
                "INSERT INTO guide_feedback(task,skill,rating) "
                "VALUES(1,'clock','helpful')"
            )
            seq = board.event(c, 1, "guide", "Earlier correction.")
            c.execute(
                "INSERT INTO review_corrections(task,guide,project) VALUES(1,?,?)",
                (seq, task["project"]),
            )
        return task

    def test_guide_clears_pending_correction_but_keeps_review_and_feedback(self):
        task = self.review()
        with patch.object(host, "engine") as engine:
            guided = self.change("guide", text="Keep the current layout.")
        engine.assert_not_called()
        self.assertEqual(guided["stage"], "Review")
        self.assertEqual(guided["commit"], task["commit"])
        with board.read() as c:
            self.assertFalse(c.execute("SELECT 1 FROM review_corrections").fetchone())
            self.assertTrue(c.execute("SELECT 1 FROM guide_feedback").fetchone())

    def test_revision_replaces_only_pending_direction_and_clears_feedback(self):
        task = self.review()
        text = "Use a fixed clock."
        revised = self.change("revise", text=text)
        self.assertEqual((revised["stage"], revised["commit"]), ("Ready", ""))
        with board.read() as c:
            self.assertFalse(c.execute("SELECT 1 FROM guide_feedback").fetchone())
            correction = c.execute("""
                SELECT project,kind,text FROM review_corrections r
                JOIN events e ON e.seq=r.guide WHERE r.task=1 AND accepted IS NULL
            """).fetchone()
            self.assertEqual(tuple(correction), (task["project"], "guide", text))
        self.update(stage="Blocked")
        self.change("revise", 1, text=text)
        with board.read() as c:
            self.assertFalse(c.execute("SELECT 1 FROM review_corrections").fetchone())

    def test_failed_correction_rolls_back_task_feedback_and_event(self):
        before = self.review()
        with board.write() as c:
            # A previously accepted correction is immutable. Inserting another
            # for this task violates the primary key after the other writes.
            c.execute("UPDATE review_corrections SET accepted=guide WHERE task=1")
            last = c.execute("SELECT max(seq) FROM events").fetchone()[0]
        with self.assertRaises(subprocess.CalledProcessError) as caught:
            self.native("revise", text="Use a fixed clock.")
        self.assertEqual(caught.exception.returncode, 3)
        with board.read() as c:
            self.assertEqual(board.task(c, 1), before)
            after = c.execute("SELECT max(seq) FROM events").fetchone()[0]
            self.assertEqual(after, last)
            self.assertTrue(c.execute("SELECT 1 FROM guide_feedback").fetchone())
            self.assertTrue(c.execute("SELECT 1 FROM review_corrections").fetchone())

    def test_stop_retains_only_confirmed_session_and_never_alerts(self):
        for tid in (1, 2):
            self.update(tid, stage="Working", **host.adapters.DEFAULT)
        with board.write() as c:
            c.execute("INSERT INTO matrix_runs VALUES(1),(2)")
            c.execute("INSERT INTO codex_sessions(task,model) VALUES(1,'test')")
            c.execute("""INSERT INTO codex_sessions(task,model,thread,turn,turns,mode)
                         VALUES(2,'test','thread','confirmed',3,'saved')""")
        stopped = self.change("stop")
        self.assertTrue(stopped["paused"])
        self.assertEqual(stopped["stage"], "Blocked")
        with board.read() as c:
            self.assertIsNone(board.session_head(c, 1))
            self.assertEqual(board.session_head(c, 2)["mode"], "saved")
            routes = c.execute("SELECT task FROM matrix_runs")
            self.assertEqual([r[0] for r in routes], [2])
        self.change("stop", tid=2)
        with board.read() as c:
            head = board.session_head(c, 2)
            self.assertEqual(
                (head["mode"], head["turn"], head["turns"]), ("fork", "confirmed", 3)
            )
            for table in ("matrix_runs", "previews", "matrix_outbox"):
                self.assertFalse(c.execute(f"SELECT 1 FROM {table}").fetchone())


if __name__ == "__main__":
    unittest.main()
