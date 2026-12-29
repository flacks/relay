"""Drive the native worker transaction against a disposable Python-made board."""

import json
import subprocess
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import host

CONTENT = "Private sample · l'été 🪶"


@unittest.skipUnless(host.WORKER, "Build the native worker first")
class WorkerStore(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(host, "DB", root / "worker test.db"))
        host.init(seed=True)
        with host.transaction(True) as c:
            ready = host.apply(c, host.task(c, 1), "assign", **host.adapters.DEFAULT)
            start = {"session": "save", "confirm": True, "live": True}
            t = host.apply(c, ready["task"], "start", **start)["task"]
            c.execute(
                "INSERT INTO codex_sessions(task,model) VALUES(1,?)", (t["model"],)
            )
            self.run_id = host.last_start(c, 1)
        self.checkpoint = {
            "mode": "starting",
            "model": t["model"],
            "turns": 0,
            "thread": "",
            "turn": "",
            "newThread": str(uuid4()),
            "newTurn": str(uuid4()),
        }
        self.request = {
            "op": "worker",
            "task": t,
            "rev": t["rev"],
            "text": host.dump({"action": "read", "path": "a"}),
            "snapshots": [{"path": "a", "text": CONTENT}],
        }

    def snapshot(self):
        with host.transaction() as c:
            events = c.execute(
                "SELECT kind,text,at FROM events WHERE task=1 AND seq>? ORDER BY seq",
                (self.run_id,),
            ).fetchall()
            return host.task(c, 1), events, host.session_head(c, 1)

    def submit(self, state, **overrides):
        payload = {
            "request": self.request,
            "run": self.run_id,
            "checkpoint": self.checkpoint,
        }
        p = subprocess.run(
            [host.WORKER, host.DB],
            check=False,
            input=host.dump(payload | overrides),
            text=True,
            capture_output=True,
            timeout=10,
            env={"LANG": "C.UTF-8"},
        )
        for key in ("newThread", "newTurn"):
            self.assertNotIn(self.checkpoint[key], p.stdout + p.stderr)
        if isinstance(state, int):
            self.assertEqual(p.returncode, state)
            self.assertNotIn(CONTENT, p.stdout + p.stderr)
            return
        self.assertEqual(p.returncode, 0, p.stderr)
        reply = json.loads(p.stdout)
        self.assertEqual(reply["state"], state)
        return reply

    def test_commit_includes_both_events_and_checkpoint(self):
        start = int(time.time())
        reply = self.submit("saved")
        task, events, head = self.snapshot()
        self.assertEqual(task, reply["decision"]["task"])
        self.assertEqual((task["rev"], task["turn"]), (self.request["rev"] + 2, 2))
        self.assertEqual([e["kind"] for e in events], ["read", "evidence"])
        self.assertEqual(events[1]["text"], "a\n" + CONTENT)
        self.assertTrue(all(start <= e["at"] <= int(time.time()) for e in events))
        self.assertEqual((head["mode"], head["turns"]), ("saved", 1))
        self.assertEqual(head["thread"], self.checkpoint["newThread"])
        self.assertEqual(head["turn"], self.checkpoint["newTurn"])
        self.submit("stale")
        self.assertEqual(self.snapshot(), (task, events, head))

    def test_defer_finish_and_reject_wrong_run_or_changed_session(self):
        before = self.snapshot()
        finish = host.dump({"action": "finish", "summary": "Done"})
        self.submit("host", request=dict(self.request, text=finish))
        self.submit("stale", run=self.run_id + 1)
        self.assertEqual(self.snapshot(), before)
        with host.transaction(True) as c:
            c.execute("DELETE FROM codex_sessions WHERE task=1")
        self.submit("stale")
        self.assertEqual(self.snapshot(), (before[0], before[1], None))

    def test_steering_invalidates_reply(self):
        with host.transaction(True) as c:
            host.apply(c, host.task(c, 1), "guide", text="Review layout first")
        before = self.snapshot()
        self.submit("stale")
        self.assertEqual(self.snapshot(), before)

    def test_evidence_failure_rolls_back_read_task_and_session(self):
        before = self.snapshot()
        with host.transaction(True) as c:
            c.execute(
                """CREATE TRIGGER reject_evidence BEFORE INSERT ON events
                   WHEN NEW.kind='evidence' BEGIN SELECT RAISE(ABORT, 'test'); END"""
            )
        self.submit(3)
        self.assertEqual(self.snapshot(), before)

    def test_busy_writer_leaves_no_partial_result(self):
        before = self.snapshot()
        with host.transaction(True):
            self.submit(75)
        self.assertEqual(self.snapshot(), before)
        self.submit("saved")

    def test_recall_returns_only_bounded_matching_activity(self):
        phrase = "D'après"
        with host.transaction(True) as c:
            for i in range(5):
                host.event(c, 1, "note", "é" * 240 + phrase + str(i) + "z" * 300)
            for kind in ("reference", "recall", "suggestion", "skill"):
                host.event(c, 1, kind, phrase + " private")
            host.event(c, 2, "note", phrase + " another task")
            matches = host.matches(c, 1, phrase, 4)
        expected = "\n".join(
            f"[#{r['seq']} note] {r['text'][r['idx'] - 100 : r['idx'] + 110]}"
            for r in matches
        )
        text = host.dump({"action": "recall", "path": phrase})
        self.submit("saved", request=dict(self.request, text=text))
        task, events, head = self.snapshot()
        self.assertEqual(events[-1]["text"], expected)
        self.assertEqual(task["progress"], "1 tool completed · Last recall")
        self.assertEqual(head["turns"], 1)

    def test_lost_ack_does_not_replay_a_committed_turn(self):
        invoke = host.invoke

        def drop_reply(command, data):
            result = invoke(command, data)
            if command[0] == host.WORKER:
                raise OSError("lost acknowledgment")
            return result

        reply = host.dump({"action": "read", "path": "theme.css"})
        with (
            patch.object(host, "invoke", side_effect=drop_reply),
            patch.object(
                host,
                "saved_reply",
                return_value=(
                    reply,
                    self.checkpoint["newThread"],
                    self.checkpoint["newTurn"],
                ),
            ) as provider,
            patch.object(host, "grant") as grant,
        ):
            host.work(1, self.run_id)
        grant.assert_not_called()
        provider.assert_called_once()
        task, events, head = self.snapshot()
        self.assertEqual(task["stage"], "Blocked")
        self.assertEqual([r["kind"] for r in events], ["read", "evidence", "blocked"])
        self.assertEqual((head["turns"], head["mode"]), (1, "fork"))

    def test_concurrent_workers_queue_commits_without_serializing_model_calls(self):
        size = 6
        starts = []
        with host.transaction(True) as c:
            for i in range(size):
                t = host.new(
                    c, "Sundial", f"Review {i}", assignment=host.adapters.LOCAL
                )
                host.apply(c, t, "start")
                starts.append((t["id"], host.last_start(c, t["id"])))
        together = threading.Barrier(size, timeout=10)
        local = threading.local()

        def model(worker, request):
            if not getattr(local, "started", False):
                local.started = True
                together.wait()
                return host.dump({"action": "read", "path": "theme.css"})
            return host.dump({"action": "finish", "summary": "Reviewed"})

        with (
            patch.object(host, "completion", side_effect=model),
            ThreadPoolExecutor(size) as pool,
        ):
            jobs = [pool.submit(host.work, *start) for start in starts]
            for job in jobs:
                job.result(timeout=25)
        with host.transaction() as c:
            for tid, run in starts:
                self.assertEqual(host.task(c, tid)["stage"], "Review")
                events = c.execute(
                    "SELECT kind FROM events WHERE task=? AND seq>? ORDER BY seq",
                    (tid, run),
                )
                self.assertEqual(
                    [row[0] for row in events], ["read", "evidence", "report", "checks"]
                )
            self.assertEqual(c.execute("PRAGMA integrity_check").fetchone()[0], "ok")
