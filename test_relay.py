"""End-to-end engine tests against temporary copies. No model calls or MCP writes."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import host
from adapters import MODELS, PROJECTS


class Relay(unittest.TestCase):
    def setUp(self):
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
        with host.transaction(True) as c:
            host.event(c, 1, "user", "Z" * 2900 + phrase + " is 320px")
            for i in range(15):
                host.event(c, 1, "assistant", "other")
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

    def test_review_and_learning(self):
        with patch.object(
            host,
            "completion",
            side_effect=map(
                json.dumps,
                [
                    {"action": "read", "path": "theme.css"},
                    {
                        "action": "replace",
                        "path": "theme.css",
                        "before": "480px",
                        "after": "0",
                    },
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
        for op in ("passed", "failed", "answer", "observed"):
            with self.assertRaises(ValueError):
                self.do(op)
        self.do("priority")
        with self.assertRaises(ValueError):
            host.change({"id": 1, "op": "note", "rev": 0, "text": "late"})
        with patch.object(
            host,
            "completion",
            return_value=json.dumps(
                {
                    "action": "replace",
                    "path": "theme.css",
                    "before": "480px",
                    "after": "0",
                }
            ),
        ):
            self.run_worker(edit=True)
        self.assertEqual(self.view()["task"]["stage"], "Blocked")
        self.assertEqual(self.view()["files"], PROJECTS["Sundial"])
