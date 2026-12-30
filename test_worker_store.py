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

import board_fixture as board
import host

CONTENT = "Private sample · l'été 🪶"


class WorkerStore(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(host, "DB", root / "worker test.db"))
        host.init(seed=True)
        with host.transaction(True) as c:
            ready = board.apply(c, host.task(c, 1), "assign", **host.adapters.DEFAULT)
            start = {"session": "save", "confirm": True, "live": True}
            t = board.apply(c, ready["task"], "start", **start)["task"]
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

    def launch_request(self):
        with host.transaction(True) as c:
            assigned = board.apply(
                c, host.task(c, 2), "assign", **host.adapters.DEFAULT
            )
        task = assigned["task"]
        return {
            "op": "start",
            "task": task,
            "rev": task["rev"],
            "confirm": True,
            "budget": 12,
            "edit": False,
            "session": "save",
            "live": True,
        }

    def launch(self, request):
        return host.invoke(
            [host.WORKER, host.DB, "launch"],
            {"request": request, "notify": True, "receipt": uuid4().hex},
        )

    def launch_state(self):
        with host.transaction() as c:
            runs = c.execute("SELECT seq FROM events WHERE task=2 AND kind='started'")
            starts = [row[0] for row in runs]
            notify = c.execute("SELECT 1 FROM matrix_runs WHERE task=2").fetchone()
            return host.task(c, 2), starts, host.session_head(c, 2), bool(notify)

    def test_concurrent_launch_creates_one_run_link_and_alert_route(self):
        request = self.launch_request()
        gate = threading.Barrier(2, timeout=5)

        def start():
            gate.wait()
            try:
                return self.launch(request)
            except ValueError:
                return None

        with ThreadPoolExecutor(2) as pool:
            attempts = [pool.submit(start) for _ in range(2)]
            results = [attempt.result() for attempt in attempts]
        self.assertEqual(results.count(None), 1)
        winner = next(r for r in results if r)
        task, starts, head, notify = self.launch_state()
        self.assertEqual(starts, [winner["runId"]])
        self.assertEqual(task, winner["task"])
        self.assertEqual((task["stage"], task["budget"]), ("Working", 12))
        self.assertEqual((head["mode"], head["model"]), ("starting", task["model"]))
        self.assertTrue(notify)

    def test_lost_launch_reply_pauses_only_the_committed_request(self):
        invoke = host.invoke
        with host.transaction() as c:
            ready = host.task(c, 2)

        def drop(command, data):
            result = invoke(command, data)
            if command[-1] == "launch":
                raise subprocess.TimeoutExpired("launch", 8)
            return result

        data = {"op": "start", "id": 2, "rev": ready["rev"]}
        with (
            patch.object(host, "invoke", side_effect=drop),
            patch.object(host.threading, "Thread") as worker,
        ):
            paused = host.change(data)
            self.assertTrue(paused["paused"])
            worker.assert_not_called()
        with patch.object(host.threading, "Thread") as worker:
            working = host.change({**data, "op": "resume", "rev": paused["rev"]})
            with self.assertRaises(ValueError):
                host.schedule(data, ready)
            worker.assert_called_once()
        task, runs, _, _ = self.launch_state()
        self.assertEqual(len(runs), 2)
        self.assertEqual(working, task)
        self.assertEqual(task["stage"], "Working")

    def test_launch_rejects_a_stale_ready_revision(self):
        request = self.launch_request()
        with host.transaction(True) as c:
            board.apply(c, request["task"], "priority")
        before = self.launch_state()
        with self.assertRaises(ValueError):
            self.launch(request)
        self.assertEqual(self.launch_state(), before)

    def test_launch_rechecks_saved_model_in_storage(self):
        request = self.launch_request()
        request.update(
            session="continue",
            sessionMode="saved",
            sessionModel=request["task"]["model"],
        )
        with host.transaction(True) as c:
            c.execute(
                """INSERT INTO codex_sessions(task,model,mode,turns,thread,turn)
                   VALUES(2,'another-model','saved',1,?,?)""",
                (str(uuid4()), str(uuid4())),
            )
        before = self.launch_state()
        with self.assertRaises(ValueError):
            self.launch(request)
        self.assertEqual(self.launch_state(), before)

    def test_failed_matrix_route_rolls_back_launch_and_session(self):
        request = self.launch_request()
        with host.transaction(True) as c:
            c.execute(
                """CREATE TRIGGER reject_route BEFORE INSERT ON matrix_runs
                   BEGIN SELECT RAISE(ABORT, 'test'); END"""
            )
        with self.assertRaises(subprocess.CalledProcessError):
            self.launch(request)
        self.assertEqual(self.launch_state(), (request["task"], [], None, False))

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
        host.change(
            {
                "op": "guide",
                "id": 1,
                "rev": self.request["task"]["rev"],
                "text": "Review layout first",
            }
        )
        before = self.snapshot()
        self.submit("stale")
        self.assertEqual(self.snapshot(), before)

    def prepare_edit(self, *, ranged=False):
        files = {"a.txt": "Unseen neighbor\n" + CONTENT + "\n", "b.txt": "Before B\n"}
        task = self.request["task"]
        task["edit"] = True
        edit = {"path": "a.txt", "before": CONTENT, "after": "Edited Δ"}
        snapshots = host.snapshots(task, files, set(files))
        snapshots.append({"path": "ref", "text": "Private guide", "writable": False})
        if ranged:
            task["scope"] = "ranges-0123456789abcdef"
            snapshots[0]["visible"] = [2]
            step = {"action": "replace", "line": 2, **edit}
        else:
            second = {"path": "b.txt", "before": "Before B", "after": "Edited B"}
            step = {"action": "patch", "edits": [edit, second]}
        self.request.update(text=host.dump(step), snapshots=snapshots)
        with host.transaction(True) as c:
            c.execute(
                "UPDATE tasks SET data=?, files=? WHERE id=1",
                (host.dump(task), json.dumps(files)),
            )
        return files

    def files(self):
        with host.transaction() as c:
            return json.loads(
                c.execute("SELECT files FROM tasks WHERE id=1").fetchone()[0]
            )

    def save_edit(self, paths):
        reply = self.submit("saved")
        d = reply["decision"]
        self.assertEqual(d["effect"], "edit")
        self.assertEqual([change["path"] for change in d["changes"]], paths)
        self.assertTrue(all(not change["text"] for change in d["changes"]))
        self.assertEqual(d["following"][0]["text"], "")
        for private in (
            CONTENT,
            "Unseen neighbor",
            "Edited Δ",
            "Before B",
            "Edited B",
            "Private guide",
        ):
            self.assertNotIn(private, host.dump(reply))
        task, events, head = self.snapshot()
        self.assertEqual((task["rev"], task["turn"]), (self.request["rev"] + 2, 2))
        self.assertEqual((head["turns"], head["turn"]), (1, self.checkpoint["newTurn"]))
        self.assertEqual([e["kind"] for e in events], ["edit", "evidence"])
        return events[1]["text"]

    def test_patch_saves_both_files_and_keeps_the_diff_in_activity(self):
        files = self.prepare_edit()
        evidence = self.save_edit(["a.txt", "b.txt"])
        for name in files:
            self.assertIn(name, evidence)
        self.assertIn("Edited Δ", evidence)
        self.assertEqual(
            self.files(),
            {"a.txt": "Unseen neighbor\nEdited Δ\n", "b.txt": "Edited B\n"},
        )

    def test_ranged_replace_returns_only_the_path_and_hides_adjacent_lines(self):
        files = self.prepare_edit(ranged=True)
        evidence = self.save_edit(["a.txt"])
        self.assertEqual(evidence, "Updated a.txt. Read it again before another edit.")
        self.assertEqual(
            self.files(), {**files, "a.txt": "Unseen neighbor\nEdited Δ\n"}
        )

    def test_changed_file_or_mismatched_writable_set_rejects_edit(self):
        files = self.prepare_edit(ranged=True)
        before = self.snapshot()
        self.request["snapshots"][1]["writable"] = False
        self.submit("stale")
        self.assertEqual(self.files(), files)
        self.request["snapshots"][1]["writable"] = True
        files["b.txt"] = "Concurrent change"
        with host.transaction(True) as c:
            c.execute("UPDATE tasks SET files=? WHERE id=1", (host.dump(files),))
        self.submit("stale")
        self.assertEqual(self.files(), files)
        self.assertEqual(self.snapshot(), before)

    def reject_evidence(self):
        with host.transaction(True) as c:
            c.execute(
                """CREATE TRIGGER reject_evidence BEFORE INSERT ON events
                   WHEN NEW.kind='evidence' BEGIN SELECT RAISE(ABORT, 'test'); END"""
            )

    def test_evidence_failure_rolls_back_read_task_and_session(self):
        before = self.snapshot()
        self.reject_evidence()
        self.submit(3)
        self.assertEqual(self.snapshot(), before)

    def test_evidence_failure_rolls_back_patch_task_events_and_session(self):
        files = self.prepare_edit()
        before = self.snapshot()
        self.reject_evidence()
        self.submit(3)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.files(), files)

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
                board.event(c, 1, "note", "é" * 240 + phrase + str(i) + "z" * 300)
            for kind in ("reference", "recall", "suggestion", "skill"):
                board.event(c, 1, kind, phrase + " private")
            board.event(c, 2, "note", phrase + " another task")
        matches = host.matches(1, phrase)[:4]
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
        exchange = host.worker_pipe.exchange
        dropped = []

        def drop_reply(proc, payload):
            result = exchange(proc, payload)
            if payload.get("state") == "answer" and result["op"] == "prepare":
                dropped.append(proc)
                raise OSError("lost acknowledgment")
            return result

        reply = host.dump({"action": "read", "path": "theme.css"})
        with (
            patch.object(host.worker_pipe, "exchange", side_effect=drop_reply),
            patch.object(
                host,
                "saved_reply",
                return_value=(
                    reply,
                    self.checkpoint["newThread"],
                    self.checkpoint["newTurn"],
                ),
            ) as provider,
            patch.object(host, "completion") as fallback,
        ):
            host.work(1, self.run_id)
        (proc,) = dropped
        self.assertIsNotNone(proc.poll())
        provider.assert_called_once()
        fallback.assert_not_called()
        task, events, head = self.snapshot()
        self.assertEqual(task["stage"], "Blocked")
        self.assertEqual([r["kind"] for r in events], ["read", "evidence", "blocked"])
        self.assertEqual((head["turns"], head["mode"]), (1, "fork"))
        self.assertEqual(head["turn"], self.checkpoint["newTurn"])

    def test_concurrent_workers_queue_commits_without_serializing_model_calls(self):
        size = 6
        starts = []
        for i in range(size):
            t = host.new("Sundial", f"Review {i}", assignment=host.adapters.LOCAL)
            with host.transaction(True) as c:
                board.apply(c, t, "start")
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
