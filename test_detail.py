"""Task snapshots and worker inputs from a disposable database."""

import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import board_fixture as board
from testsupport import host


class TaskDetail(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(host, "DB", Path(folder) / "board.db"))
        self.enterContext(
            patch.dict(
                os.environ,
                RELAY_STRATA="mock",
                RELAY_CODEX_SOCKET="",
                RELAY_MATRIX_SOCKET="",
            )
        )
        host.init(seed=True)

    def test_native_snapshot_owns_the_page_and_hides_session_ids(self):
        with board.write() as db:
            db.execute(
                """INSERT INTO codex_sessions VALUES(1,'example','private-thread','private-turn',2,'saved')"""
            )
            db.execute(
                "UPDATE tasks SET data=json_set(data,'$.future','preserved') WHERE id=1"
            )
            for i in range(7):
                db.execute(
                    "INSERT INTO previews(task,channel,data) VALUES(1,'Matrix',?)",
                    (str(i),),
                )
            db.executemany(
                "INSERT INTO matrix_outbox VALUES(?,?,?)",
                [(7, 2, 15), (6, 0, 0), (5, 1, None)],
            )
            for i in range(61):
                board.event(db, 1, "note", f"entry {i}")
            data, files = db.execute(
                "SELECT data,files FROM tasks WHERE id=1"
            ).fetchone()

        exchange = host.worker_pipe.exchange
        frames = []

        def record(proc, payload, *args, **kwargs):
            reply = exchange(proc, payload, *args, **kwargs)
            frames.append((payload, reply))
            return reply

        with (
            patch.object(
                host, "project_snapshot", side_effect=AssertionError("second snapshot")
            ),
            patch.object(
                host.worker_pipe, "channel", wraps=host.worker_pipe.channel
            ) as channel,
            patch.object(host.worker_pipe, "exchange", side_effect=record),
        ):
            latest = host.read("/api/task/1")
            channel.assert_called_once()
            self.assertEqual(
                channel.call_args.args[0], [host.WORKER, host.DB, "detail"]
            )
            (query, resolve), (inputs, done) = frames
            self.assertEqual(query, {"id": 1, "before": 2**63 - 1})
            self.assertEqual(
                resolve,
                {"op": "resolve", "data": data, "files": files, "repository": ""},
            )
            self.assertEqual(
                inputs, {"scope": latest["scope"], "memory": [], "fixed": {}}
            )
            self.assertEqual(done, {"op": "done", "view": latest})
            older = host.read("/api/task/1", latest["events"][0]["seq"])
        self.assertNotIn("private-", host.dump(frames))
        self.assertNotIn("head", latest)
        self.assertTrue(latest["more"])
        self.assertEqual(
            [e["text"] for e in latest["events"]], [f"entry {i}" for i in range(1, 61)]
        )
        self.assertEqual(older["events"][-1]["text"], "entry 0")
        self.assertFalse(older["more"])
        self.assertEqual(older["context"], latest["context"])
        self.assertEqual(latest["task"]["future"], "preserved")
        self.assertEqual(
            latest["session"], {"mode": "saved", "turns": 2, "model": "example"}
        )
        self.assertEqual(
            [x["delivery"] for x in latest["previews"]],
            ["retrying", "queued", "sent", None, None],
        )
        self.assertEqual([x["data"] for x in latest["previews"]], list("65432"))

    def test_memory_is_opt_in_and_runs_after_the_snapshot_closes(self):
        decision = "Keep the existing clock label."
        concurrent = "Posted while resolving memory"

        def resolve(project, title):
            # An open reader would block this writer. A second snapshot would
            # incorrectly mix the new event into the original page or prompt.
            with closing(sqlite3.connect(host.DB, timeout=0)) as writer:
                writer.execute("BEGIN EXCLUSIVE")
                board.event(writer, 1, "note", concurrent)
                writer.commit()
            return [decision]

        with patch.object(host, "memory_search", side_effect=resolve) as search:
            plain = host.read("/api/task/1")
            search.assert_not_called()
            with board.write() as db:
                db.execute(
                    "UPDATE tasks SET data=json_set(data,'$.recall',json('true')) WHERE id=1"
                )
            opted_in = host.read("/api/task/1")
            search.assert_called_once_with(
                plain["task"]["project"], plain["task"]["title"]
            )
        self.assertNotIn(decision, plain["context"])
        self.assertIn("Selected memory: " + decision, opted_in["context"])
        self.assertNotIn(concurrent, host.dump(opted_in))

    def test_search_is_scoped_and_uses_character_offsets(self):
        with board.write() as db:
            for i in range(22):
                board.event(db, 1, "note", f"Δ❄ Clock {i}")
            for kind in ("skill", "reference", "recall", "suggestion"):
                board.event(db, 1, kind, "clock private")
            board.event(db, 2, "note", "clock elsewhere")
        found = host.matches(1, "  CLOCK ")
        self.assertEqual(
            [e["text"] for e in found], [f"Δ❄ Clock {i}" for i in range(21, 1, -1)]
        )
        self.assertTrue(all(x["idx"] == 4 for x in found))
        for phrase in ("  雪  ", "雪" * 101):
            with self.assertRaisesRegex(ValueError, "2–100"):
                host.matches(1, phrase)

    def test_worker_keeps_history_local_until_model_request(self):
        with board.write() as db:
            board.event(db, 1, "note", "preserve this decision")
            board.apply(db, board.task(db, 1), "start", confirm=True)
            run = board.last_start(db, 1)
            data, files = db.execute(
                "SELECT data,files FROM tasks WHERE id=1"
            ).fetchone()
        preview = host.read("/api/task/1")["context"]
        with host.worker_pipe.connect(host.require_worker(), host.DB) as exchange:
            frame = exchange({"task": 1, "run": run})
            self.assertEqual(
                frame, {"op": "prepare", "data": data, "files": files, "head": None}
            )
            self.assertNotIn("preserve this decision", host.dump(frame))
            inputs = host.Run(1).prepare(frame)
            self.assertEqual(inputs, {"head": {}, "fixed": {}, "memory": []})
            request = exchange(inputs)
            self.assertEqual(request["op"], "model")
            self.assertIn("preserve this decision", preview)
            self.assertEqual(
                request["request"]["messages"], [{"role": "user", "content": preview}]
            )
            self.assertEqual(exchange({"state": "stop"})["op"], "done")

    def test_worker_releases_reads_between_checks_and_rejects_skipped_checks(self):
        with board.write() as db:
            board.apply(db, board.task(db, 1), "start", confirm=True)
            run = board.last_start(db, 1)

        def probe():
            # A new writer can take an exclusive lock while the worker
            # waits for a host callback, even during a long model turn.
            with closing(sqlite3.connect(host.DB, timeout=0)) as db:
                db.execute("BEGIN EXCLUSIVE")

        def prompt(exchange):
            frame = exchange({"task": 1, "run": run})
            self.assertEqual(exchange(host.Run(1).prepare(frame))["op"], "model")
            probe()

        for shortcut in ("inputs", "answer"):
            with host.worker_pipe.connect(host.require_worker(), host.DB) as exchange:
                prompt(exchange)
                with self.assertRaises(ValueError):
                    exchange({"state": shortcut})
        with host.worker_pipe.connect(host.require_worker(), host.DB) as exchange:
            prompt(exchange)
            self.assertEqual(
                exchange({"state": "check"}), {"op": "checked", "state": "ok"}
            )
            probe()
            with board.write() as db:
                db.execute("UPDATE tasks SET files='{}' WHERE id=1")
            self.assertEqual(
                exchange({"state": "inputs"}),
                {"op": "inputs", "state": "stale", "repository": ""},
            )
            probe()
            with self.assertRaises(ValueError):
                exchange({"state": "answer"})
        self.assertEqual(host.project_snapshot("run", 1)["run"], run)

    def test_read_error_never_silently_switches_to_a_second_snapshot(self):
        with patch.object(
            host.worker_pipe,
            "exchange",
            side_effect=host.worker_pipe.Busy("worker busy"),
        ) as exchange:
            response = host.serve_request(op="task", task_id=1)
        exchange.assert_called_once()
        self.assertEqual(response.status, 503)
        self.assertNotIn(b"worker", response.body)

    def test_worker_unavailable_is_distinct_from_an_unknown_task(self):
        with patch.object(
            host.worker_pipe.subprocess, "Popen", side_effect=OSError("process limit")
        ) as spawn:
            unavailable = host.serve_request(op="task", task_id=1)
        spawn.assert_called_once()
        self.assertEqual(unavailable.status, 503)
        self.assertNotIn(b"process limit", unavailable.body)
        unknown = host.serve_request(op="task", task_id=9999)
        self.assertEqual(unknown.status, 409)
        self.assertEqual(json.loads(unknown.body), {"error": "Unknown task"})
