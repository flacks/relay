"""End-to-end engine tests against temporary copies. No model calls or MCP writes."""

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import board_fixture as board
from testsupport import host
from testsupport.adapters import MODELS, PROJECTS


class Relay(unittest.TestCase):
    def setUp(self):
        self.read_clock = {"action": "read", "path": "theme.css"}
        self.resize_clock = {
            "action": "replace",
            "path": "theme.css",
            "before": "480px",
            "after": "0",
        }

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for p in [
            patch.object(host, "DB", Path(tmp.name) / "test.sqlite3"),
            patch.dict(
                os.environ,
                RELAY_STRATA="mock",
                RELAY_CODEX_SOCKET="",
                RELAY_SUBQ_URL="",
            ),
        ]:
            p.start()
            self.addCleanup(p.stop)
        host.init(seed=True)

    def view(self, i=1, before=2**63 - 1):
        return host.read(f"/api/task/{i}", before)

    def do(self, op, i=1, **kw):
        t = self.view(i)["task"]
        return host.change(dict(op=op, id=i, rev=t["rev"], **kw))

    def run_worker(self, i=1, edit=False, confirm=False):
        with patch.object(host.threading, "Thread") as th:
            self.do("start", i, edit=edit, confirm=confirm)
            th.call_args.kwargs["target"](*th.call_args.kwargs["args"])

    def test_missing_worker_blocks_startup_before_database_changes(self):
        target = host.DB.parent / "new" / "import.sqlite3"
        with patch.object(host, "WORKER", None), patch.object(host, "DB", target):
            with self.assertRaisesRegex(ValueError, "relay-worker"):
                host.init(seed=True)
            self.assertFalse(target.parent.exists())
            # The importer uses the worker for schema setup and import.
            with self.assertRaisesRegex(ValueError, "relay-worker"):
                host.init(recover=False)
            self.assertFalse(target.parent.exists())
        with (
            patch.object(host, "DB", target),
            patch.object(host, "invoke", wraps=host.invoke) as calls,
        ):
            host.init(recover=False)
            self.assertEqual(
                [call.args[0][-1] for call in calls.call_args_list], ["initialize"]
            )
            self.assertEqual(host.read("/api/board"), [])

    def test_missing_worker_cannot_launch_or_change_ready_task(self):
        before = self.view()
        with (
            patch.object(host, "WORKER", host.DB.parent / "absent-worker"),
            patch.object(host.threading, "Thread") as thread,
            self.assertRaisesRegex(ValueError, "relay-worker"),
        ):
            self.do("start")
        thread.assert_not_called()
        self.assertEqual(self.view(), before)

    def test_worker_removed_after_launch_stops_before_inference(self):
        with patch.object(host.threading, "Thread") as thread:
            self.do("start")
        with (
            patch.object(host, "WORKER", None),
            patch.object(host, "completion") as infer,
        ):
            thread.call_args.kwargs["target"](*thread.call_args.kwargs["args"])
        infer.assert_not_called()
        self.assertEqual(self.view()["task"]["stage"], "Blocked")

    def test_recovery_can_use_a_removed_worker_without_a_second_alert(self):
        executable = host.DB.parent / "temporary-worker"
        shutil.copy(host.WORKER, executable)
        with (
            executable.open("rb") as backup,
            patch.object(host, "WORKER", executable),
            patch.object(host, "recovery_fd", return_value=backup.fileno()),
            patch.object(host.threading, "Thread") as thread,
            patch.object(host, "completion") as infer,
        ):
            self.do("start")
            executable.unlink()
            args = thread.call_args.kwargs["args"]
            host.work(*args)
            host.work(*args)
        infer.assert_not_called()
        view = self.view()
        self.assertEqual(view["task"]["stage"], "Blocked")
        self.assertEqual(len(view["previews"]), 1)

    def test_premature_worker_completion_cannot_strand_a_task(self):
        # Even a cleanly exited child can speak an incompatible protocol.
        for tid, frames in [
            (1, [{"op": "done"}]),
            (2, [{"op": "prepare"}, {"op": "done"}]),
        ]:
            with (
                self.subTest(tid=tid),
                patch.object(host.worker_pipe, "connect") as connect,
                patch.object(host, "completion") as infer,
            ):
                connect.return_value.__enter__.return_value.side_effect = frames
                self.run_worker(tid)
                self.assertEqual(self.view(tid)["task"]["stage"], "Blocked")
                infer.assert_not_called()

    def test_large_transcript_and_fork(self):
        # More than 320,000 words. Omitted payloads must never reach the task log.
        def row(role, text):
            return json.dumps(
                {
                    "timestamp": "2026-09-01",
                    "type": "response_item",
                    "payload": {
                        "type": "message",
                        "role": role,
                        "content": [
                            {
                                "type": "input_text"
                                if role == "user"
                                else "output_text",
                                "text": text,
                            }
                        ],
                    },
                }
            )

        lines = [
            row("user", "rollover decision: 00:00"),
            row("system", "excluded"),
            json.dumps(
                {
                    "type": "response_item",
                    "payload": {"type": "function_call_output", "output": "excluded"},
                }
            ),
        ]
        lines.extend(row("assistant", "word " * 800) for i in range(401))
        lines.append(row("assistant", "last reply"))
        t = host.import_transcript("Sundial", "rollover", "\n".join(lines).encode())
        v = self.view(t["id"])
        self.assertTrue(v["more"])
        self.assertEqual(len(v["events"]), 60)
        prompt = v["context"]
        self.assertIn("rollover decision: 00:00", prompt)
        self.assertIn("last reply", prompt)
        self.assertLessEqual(len(prompt.encode()), 20000)
        rows = v["events"]
        while v["more"]:
            v = self.view(t["id"], rows[0]["seq"])
            rows = v["events"] + rows
        self.assertEqual(len(rows), 405)
        self.assertNotIn("excluded", str(rows))
        self.assertEqual(len({r["seq"] for r in rows}), 405)
        child = self.do("fork", t["id"], text="rollover follow-up")
        self.assertEqual(child["stage"], "Ready")
        self.do("note", child["id"], text="child only")
        self.assertNotIn("child only", self.view(t["id"])["context"])
        self.assertIn("rollover decision", self.view(child["id"])["context"])

    def test_recall_and_direction(self):
        phrase = "the narrow size"
        with board.write() as c:
            board.event(c, 1, "user", "Z" * 2900 + phrase + " is 320px")
            for i in range(15):
                board.event(c, 1, "assistant", "other")
        calls = []

        def model(worker, request):
            prompt = request["messages"][0]["content"]
            calls.append(prompt)
            if len(calls) == 1:
                return json.dumps({"action": "recall", "path": phrase})
            if len(calls) == 2:
                self.do("guide", text="check the label too")
                return json.dumps({"action": "finish", "summary": "stale report"})
            return json.dumps({"action": "finish", "summary": "fresh report"})

        with patch.object(host, "completion", side_effect=model):
            self.run_worker()
        self.assertEqual(len(calls), 3)
        self.assertNotIn("320px", calls[0])
        self.assertIn("320px", calls[1])
        self.assertIn("check the label too", calls[2])
        self.assertNotIn("stale report", str(self.view()["events"]))
        self.assertIn("fresh report", str(self.view()["events"]))

    def test_fenced_read_and_finish_share_one_native_worker(self):
        replies = [
            f"```json\n{json.dumps(self.read_clock)}\n```",
            '~~~json\n{"action":"finish","summary":"Checked widths."}\n~~~',
        ]
        exchange = host.worker_pipe.exchange
        processes, models, answers = set(), [], []

        def trace(proc, payload):
            processes.add(proc)
            response = exchange(proc, payload)
            if response["op"] == "model":
                models.append(response["request"])
            if payload.get("state") == "answer":
                answers.append(response["op"])
            return response

        with (
            patch.object(host, "completion", side_effect=replies) as provider,
            patch.object(host, "engine", wraps=host.engine) as engine,
            patch.object(host.worker_pipe, "exchange", side_effect=trace),
        ):
            self.run_worker()
        # The preview is its own read. Both model turns must still belong
        # to one persistent driver, and both processes must have exited.
        self.assertCountEqual([p.args[-1] for p in processes], ["detail", "drive"])
        for proc in processes:
            self.assertIsNotNone(proc.poll())
        self.assertEqual(answers, ["prepare", "done"])
        self.assertEqual(provider.call_count, 2)
        self.assertEqual(models, [call.args[1] for call in provider.call_args_list])
        self.assertNotIn("480px", models[0]["messages"][0]["content"])
        self.assertIn("480px", models[1]["messages"][0]["content"])
        ops = {
            call.args[0] if call.args else call.kwargs.get("op")
            for call in engine.call_args_list
        }
        self.assertFalse(ops & {"request", "worker", "observed", "checkout", "passed"})
        v = self.view()
        t = v["task"]
        self.assertEqual((t["stage"], t["rev"], t["turn"]), ("Review", 5, 2))
        self.assertEqual(t["progress"], "1 tool completed · Last read theme.css")
        self.assertEqual(
            [e["kind"] for e in v["events"][-5:]],
            ["started", "read", "evidence", "report", "checks"],
        )
        self.assertIn("480px", v["events"][-3]["text"])

    def test_failed_evidence_write_rolls_back_read_and_progress(self):
        with board.write() as c:
            c.execute(
                """CREATE TRIGGER reject_evidence BEFORE INSERT ON events
                   WHEN NEW.kind='evidence' BEGIN SELECT RAISE(ABORT, 'test'); END"""
            )
        with patch.object(host, "completion", return_value=json.dumps(self.read_clock)):
            self.run_worker()
        v = self.view()
        t = v["task"]
        self.assertEqual((t["stage"], t["rev"], t["turn"]), ("Blocked", 2, 1))
        self.assertEqual(t["progress"], "")
        self.assertEqual([e["kind"] for e in v["events"][-2:]], ["started", "blocked"])
        self.assertIn("Rejected", v["events"][-1]["text"])

    def test_review_and_learning(self):
        with patch.object(
            host,
            "completion",
            side_effect=map(
                json.dumps,
                [
                    self.read_clock,
                    self.resize_clock,
                    {
                        "action": "finish",
                        "summary": "Looks good",
                        "lesson": "Always recheck widths",
                    },
                ],
            ),
        ):
            self.run_worker(edit=True)
        v = self.view()
        self.assertEqual(v["task"]["stage"], "Review")
        self.assertIn("min-width: 0;", v["files"]["theme.css"])
        self.assertIn("480px", PROJECTS["Sundial"]["theme.css"])
        alert = json.loads(v["previews"][0]["data"])
        self.assertEqual(set(alert), {"ID", "Project", "Reason"})
        self.assertEqual(alert["Reason"], "Testing requested")

        def skill(action, rev, **kw):
            return host.change(dict(op="skill", id=1, rev=rev, action=action, **kw))

        self.assertNotIn("Always recheck", v["context"])
        with self.assertRaises(ValueError):
            skill("memory", 0)
        skill("enable", 0)
        self.assertIn("Approved project skill: Always recheck", self.view()["context"])
        self.assertNotIn("Always recheck", self.view(2)["context"])
        self.assertEqual(skill("memory", 1)["params"]["name"], "store_memory")
        self.assertEqual(
            skill("save", 1, text="Inspect all widths")["state"], "Suggested"
        )
        self.assertNotIn("Inspect all widths", self.view()["context"])
        with self.assertRaises(ValueError):
            skill("enable", 1)
        self.do("accept")
        self.assertEqual(self.view()["task"]["stage"], "Done")

    def test_provider_confirmation_and_memory(self):
        self.do("memory")
        self.assertIn("Selected memory:", self.view()["context"])
        self.assertNotIn("Selected memory:", self.view(2)["context"])
        self.do("memory")
        self.assertNotIn("Selected memory:", self.view()["context"])
        for i, provider in enumerate(("openai", "subq"), 1):
            self.do("assign", i, worker=provider, model=MODELS[provider][0])
            with self.assertRaises(ValueError):
                self.do("start", i)
            self.run_worker(i, confirm=True)
            self.assertEqual(self.view(i)["task"]["stage"], "Review")
            self.assertIn("Simulated response", str(self.view(i)["events"]))

    def test_budget_pauses_before_applying_a_final_tool(self):
        steps = [self.read_clock] * 11 + [self.resize_clock]
        start = board.cli(["start", "1", "0", "--budget", "12"])
        with (
            patch.object(host.threading, "Thread") as thread,
            patch.object(
                host, "completion", side_effect=map(json.dumps, steps)
            ) as model,
        ):
            host.change({**start, "edit": True})
            host.work(*thread.call_args.kwargs["args"])
        self.assertEqual(model.call_count, 12)
        v = self.view()
        t = v["task"]
        self.assertEqual(
            (t["stage"], t["paused"], t["turn"], t["budget"]), ("Blocked", True, 12, 12)
        )
        self.assertIn("theme.css", t["progress"])
        self.assertNotIn("480px", t["progress"])
        peek = next(row for row in host.read("/api/peek")["tasks"] if row["id"] == 1)
        self.assertEqual(peek["stage"], "Paused")
        self.assertNotIn("progress", peek)
        self.assertEqual(v["files"], PROJECTS["Sundial"])
        self.assertFalse(any(e["kind"] == "edit" for e in v["events"]))

    def test_invalid_budgets_do_not_launch_a_worker(self):
        with patch.object(host.threading, "Thread") as thread:
            for budget in (0, 7, 25, True, 12.0, "12"):
                with self.subTest(budget=budget), self.assertRaises(ValueError):
                    self.do("start", budget=budget)
            for flags in (["--budget"], ["--budget", "12", "--budget", "24"]):
                with self.subTest(flags=flags), self.assertRaises(ValueError):
                    host.change(board.cli(["start", "1", "0", *flags]))
            thread.assert_not_called()
        self.assertEqual(self.view()["task"]["rev"], 0)

    def test_stop_or_guide_during_prompt_build_precedes_dispatch(self):
        exchange = host.worker_pipe.exchange
        actions = iter(["stop", "guide", None])
        prompts = []

        def intercept(proc, payload):
            result = exchange(proc, payload)
            if result["op"] == "model":
                prompts.append(result["request"]["messages"][0]["content"])
                action = next(actions)
                if action:
                    self.do(action, text="Check small screens")
            return result

        finish = json.dumps({"action": "finish", "summary": "Checked"})
        with (
            patch.object(host.worker_pipe, "exchange", side_effect=intercept),
            patch.object(host, "completion", return_value=finish) as provider,
            patch.object(host.threading, "Thread") as thread,
        ):
            self.run_worker()
            provider.assert_not_called()
            self.assertTrue(self.view()["task"]["paused"])
            self.do("resume")
            host.work(*thread.call_args.kwargs["args"])
            provider.assert_called_once()
            self.assertEqual(len(prompts), 3)
            self.assertNotIn("Check small screens", prompts[1])
            self.assertIn("Check small screens", prompts[2])
            self.assertEqual(
                provider.call_args.args[1]["messages"][0]["content"], prompts[2]
            )
            self.assertEqual(self.view()["task"]["turn"], 1)

    def test_late_response_after_stop_and_resume_is_discarded(self):
        def restart(worker, request):
            self.do("stop")
            self.do("resume", budget=24)
            return json.dumps({"action": "finish", "summary": "superseded report"})

        with patch.object(host.threading, "Thread") as thread:
            self.do("start")
            first = thread.call_args.kwargs["args"]
            with patch.object(host, "completion", side_effect=restart):
                host.work(*first)
            second = thread.call_args.kwargs["args"]
        self.assertNotEqual(first, second)
        task = self.view()["task"]
        self.assertEqual(
            (task["stage"], task["turn"], task["budget"]), ("Working", 1, 24)
        )
        self.assertNotIn("superseded report", str(self.view()["events"]))
        host.work(*second)  # Fixture provider finishes the new run.
        self.assertEqual(self.view()["task"]["stage"], "Review")

    def test_restart_keeps_edits_and_operator_checkpoint_until_explicit_resume(self):
        brief = "Preserve the clock color"
        self.do("checkpoint", text=brief)
        steps = iter([self.read_clock, self.resize_clock])

        def interrupt(worker, request):
            step = next(steps, None)
            if step:
                return json.dumps(step)
            host.init()
            return json.dumps({"action": "finish", "summary": "lost response"})

        with patch.object(host, "completion", side_effect=interrupt) as model:
            self.run_worker(edit=True)
        self.assertEqual(model.call_count, 3)
        paused = self.view()
        t = paused["task"]
        self.assertEqual(
            (t["stage"], t["paused"], t["brief"]), ("Blocked", True, brief)
        )
        self.assertIn("min-width: 0;", paused["files"]["theme.css"])
        self.assertIn("theme.css", t["progress"])
        with patch.object(host.threading, "Thread") as thread:
            host.init()
            thread.assert_not_called()
            self.assertEqual(self.view(), paused)
            self.do("resume", edit=True, budget=6)
            with patch.object(
                host,
                "completion",
                return_value=json.dumps(
                    {"action": "finish", "summary": "Check the new width"}
                ),
            ) as model:
                host.work(*thread.call_args.kwargs["args"])
        prompt = model.call_args.args[1]["messages"][0]["content"]
        self.assertIn(brief, prompt)
        self.assertIn(t["progress"], prompt)
        self.assertEqual(self.view()["task"]["stage"], "Review")

    def test_paused_worker_note_survives_activity_without_spending_a_call(self):
        note = "Check the low contrast variant before finishing."
        with patch.object(host.threading, "Thread") as thread:
            self.do("start")
            with patch.object(
                host,
                "completion",
                return_value=json.dumps({"action": "pause", "summary": note}),
            ):
                host.work(*thread.call_args.kwargs["args"])
            for i in range(15):
                self.do("note", text=f"Background {i}")
            self.do("guide", text="Keep the original font")
            self.do("resume", budget=12)
            with patch.object(
                host,
                "completion",
                return_value=json.dumps(
                    {"action": "finish", "summary": "Checked contrast."}
                ),
            ) as worker:
                host.work(*thread.call_args.kwargs["args"])
            worker.assert_called_once()
            prompt = worker.call_args.args[1]["messages"][0]["content"]
            self.assertIn("Call 1 of 12", prompt)
            self.assertEqual(prompt.count(note), 1)
            self.assertIn("Keep the original font", prompt)

    def test_final_call_steering_preserves_latest_instruction(self):
        with patch.object(host.threading, "Thread") as thread:
            self.do("start")

            def distract(*_):
                if self.view()["task"]["turn"] == 6:
                    self.do("guide", text="Preserve all the margins")
                    return json.dumps({"action": "finish", "summary": "Obsolete"})
                return json.dumps(self.read_clock)

            with patch.object(host, "completion", side_effect=distract) as worker:
                host.work(*thread.call_args.kwargs["args"])
            self.assertEqual(worker.call_count, 6)
            v = self.view()
            self.assertTrue(v["task"]["paused"])
            self.assertNotIn("Obsolete", str(v["events"]))
            self.assertIn("Direction changed", v["events"][-1]["text"])
            self.assertIn("Preserve all the margins", v["context"])

    def test_late_work_and_restart(self):
        with patch.object(host.threading, "Thread") as th:
            self.do("start")
            old = th.call_args.kwargs["args"]
            self.do("stop")
            self.do("revise", text="Try again")
            self.do("start")
            with patch.object(host, "completion") as model:
                host.work(*old)
                model.assert_not_called()
            host.init()
            self.assertEqual(self.view()["task"]["stage"], "Blocked")

    def test_boundaries(self):
        for op in (
            "passed",
            "failed",
            "answer",
            "observed",
            "worker",
            "redirect",
            "checkout",
        ):
            with self.assertRaises(ValueError):
                self.do(op)
        self.do("priority")
        with self.assertRaises(ValueError):
            host.change({"id": 1, "op": "note", "rev": 0, "text": "late"})
        with patch.object(
            host,
            "completion",
            return_value=json.dumps(self.resize_clock),
        ):
            self.run_worker(edit=True)
        self.assertEqual(self.view()["task"]["stage"], "Blocked")
        self.assertEqual(self.view()["files"], PROJECTS["Sundial"])
