"""Task snapshots and worker inputs from a disposable database."""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import host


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
        with host.transaction(True) as db:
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
                host.event(db, 1, "note", f"entry {i}")
        with patch.object(
            host, "transaction", side_effect=AssertionError("second snapshot")
        ):
            latest = host.read("/api/task/1")
            older = host.read("/api/task/1", latest["events"][0]["seq"])
            raw = host.task_read("detail", id=1, run=1)
        self.assertTrue(latest["more"])
        self.assertEqual(
            [e["text"] for e in latest["events"]], [f"entry {i}" for i in range(1, 61)]
        )
        self.assertEqual(older["events"][-1]["text"], "entry 0")
        self.assertEqual(older["context"], latest["context"])
        self.assertEqual(latest["task"]["future"], "preserved")
        self.assertEqual(
            latest["session"], {"mode": "saved", "turns": 2, "model": "example"}
        )
        self.assertNotIn("private-", host.dump([raw, latest]))
        self.assertEqual(
            [x["delivery"] for x in latest["previews"]],
            ["retrying", "queued", "sent", None, None],
        )
        self.assertEqual([x["data"] for x in latest["previews"]], list("65432"))

    def test_search_is_scoped_and_uses_character_offsets(self):
        with host.transaction(True) as db:
            for i in range(22):
                host.event(db, 1, "note", f"Δ❄ Clock {i}")
            for kind in ("skill", "reference", "recall", "suggestion"):
                host.event(db, 1, kind, "clock private")
            host.event(db, 2, "note", "clock elsewhere")
        found = host.matches(1, "  CLOCK ")
        self.assertEqual(
            [e["text"] for e in found], [f"Δ❄ Clock {i}" for i in range(21, 1, -1)]
        )
        self.assertTrue(all(x["idx"] == 4 for x in found))
        for phrase in ("  雪  ", "雪" * 101):
            with self.assertRaisesRegex(ValueError, "2–100"):
                host.matches(1, phrase)

    def test_worker_keeps_history_local_until_model_request(self):
        with host.transaction(True) as db:
            host.event(db, 1, "note", "preserve this decision")
            host.apply(db, host.task(db, 1), "start", confirm=True)
            run = host.last_start(db, 1)
        with host.worker_pipe.connect(host.require_worker(), host.DB) as exchange:
            frame = exchange({"task": 1, "run": run})
            self.assertEqual(frame["op"], "prepare")
            self.assertNotIn("preserve this decision", host.dump(frame))
            inputs = host.Run(1, run).prepare(frame)
            self.assertNotIn("preserve this decision", host.dump(inputs))
            request = exchange(inputs)
            self.assertEqual(request["op"], "model")
            self.assertIn("preserve this decision", json.dumps(request["request"]))
            self.assertEqual(exchange({"state": "stop"})["op"], "done")

    def test_read_error_never_silently_switches_to_a_second_snapshot(self):
        with patch.object(
            host, "invoke", side_effect=subprocess.CalledProcessError(75, "worker")
        ):
            response = host.serve_request(
                post=False, target="/api/task/1", body="", gzip=False
            )
        self.assertEqual(response.status, 503)
        self.assertNotIn(b"worker", response.body)
