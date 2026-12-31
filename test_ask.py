"""Only an explicit handoff can turn a source question into a task."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import board_fixture as board
from testsupport import host, source_ask

SOURCE = {
    "revision": "a" * 40,
    "name": "Relay",
    "history": [],
    "files": [
        {
            "path": "rules.blood",
            "text": "namespace demo\nfn unit_cost() -> u64 {\n    400\n}\n",
        },
        {"path": "unrelated.blood", "text": "NEVER SEND THIS\n"},
    ],
    "routes": [],
}
REQ = {"revision": SOURCE["revision"], "question": "What does unit_cost return?"}


class Investigation(unittest.TestCase):
    def setUp(self):
        for p in (
            patch.object(host, "SOURCE", SOURCE),
            patch.dict(os.environ, RELAY_STRATA="live"),
            patch.object(
                host, "require_worker", side_effect=AssertionError("No DB access")
            ),
        ):
            p.start()
            self.addCleanup(p.stop)
        mock = patch.object(host, "completion")
        self.addCleanup(mock.stop)
        self.complete = mock.start()

    def test_local_only(self):
        self.complete.return_value = '[1] It returns 400. The ellipsis is "…".'

        result = host.ask_source(REQ)
        self.assertEqual(result["revision"], SOURCE["revision"])
        self.assertEqual(result["points"][0]["refs"], [1])
        ref = result["sources"][0]
        self.assertEqual((ref["path"], ref["line"]), ("rules.blood", 2))
        self.complete.assert_called_once()
        worker, request = self.complete.call_args.args
        self.assertEqual((worker, request["model"]), ("strata", host.adapters.STRATA))
        self.assertIn("3 |     400", request["messages"][-1]["content"])
        self.assertNotIn("NEVER SEND", json.dumps(request))
        self.assertNotIn("tools", request)

    def test_no_provider(self):
        for invalid in [
            dict(REQ, revision="b" * 40),
            dict(REQ, worker="openai"),
            dict(REQ, question=" "),
            dict(REQ, question="x" * 1001),
            dict(REQ, path="outside", line=3),
            dict(REQ, path="rules.blood", line=4000),
        ]:
            with self.assertRaises(ValueError):
                host.ask_source(invalid)
        self.assertFalse(
            host.ask_source(dict(REQ, question="unmatchable123"))["points"]
        )
        self.complete.assert_not_called()

    def test_unsupported_citations(self):
        for refs in ["", "false", "0", "-1", "2", '"1"', "1,1", "1,", "1]\n[2"]:
            self.complete.return_value = f"[{refs}] Claim"
            with self.assertRaisesRegex(ValueError, "citation"):
                host.ask_source(REQ)

    def test_quoted_text_and_distinct_references(self):
        text = 'The escape "…" needs three bytes | keep this part.'
        raw = f"[1, 3] {text}\n[2] Another claim."
        self.assertEqual(
            source_ask.points(raw, 3),
            [{"refs": [1, 3], "text": text}, {"refs": [2], "text": "Another claim."}],
        )
        for invalid in (
            "[1] Valid\nuncited",
            "[1] " + "a" * 651,
            "[1,2,3,4] Too many",
            "[1] Same\n" * 5,
        ):
            with self.assertRaises(ValueError):
                source_ask.points(invalid, 4)

    def test_bad_output_does_not_leak(self):
        for bad in ["private error", '{"action":"replace","path":"foo"}', None]:
            self.complete.return_value = bad
            with self.assertRaises(ValueError) as caught:
                host.ask_source(REQ)
            self.assertNotIn("private", str(caught.exception))
        self.complete.side_effect = ValueError("private error")
        with self.assertRaisesRegex(ValueError, "unavailable"):
            host.ask_source(REQ)

    def test_busy_and_insufficient_evidence(self):
        with source_ask.SLOT, self.assertRaisesRegex(ValueError, "running"):
            host.ask_source(REQ)
        self.complete.assert_not_called()
        self.complete.return_value = "NO_EVIDENCE"
        self.assertEqual(host.ask_source(REQ)["points"], [])

    def test_simulation_and_long_focus(self):
        with patch.dict(os.environ, RELAY_STRATA="mock"):
            answer = host.ask_source(REQ)
            self.assertTrue(answer["simulated"])
        big = dict(SOURCE, files=[{"path": "doc", "text": "x" * 2200}])
        with (
            patch.object(host, "SOURCE", big),
            self.assertRaisesRegex(ValueError, "shorter"),
        ):
            host.ask_source(dict(REQ, path="doc", line=1))
        self.complete.assert_not_called()

    @unittest.skipUnless(
        os.environ.get("RELAY_TEST_SOURCE"), "Requires a source snapshot"
    )
    def test_skills_limit_has_definition(self):
        snapshot = host.load_source(Path(os.environ["RELAY_TEST_SOURCE"]))
        self.complete.return_value = "NO_EVIDENCE"
        with patch.object(host, "SOURCE", snapshot):
            result = host.ask_source(
                {
                    "revision": snapshot["revision"],
                    "question": "How are enabled skills selected for the project and included in the worker prompt?",
                }
            )
        self.assertLessEqual(len(result["sources"]), 8)
        prompt = self.complete.call_args.args[1]["messages"][-1]["content"]
        for snippet in [
            "SELECT text FROM lessons",
            "clip(input.skills",
            "fn clip(text:",
            "floor_char_boundary",
        ]:
            self.assertIn(snippet, prompt)


class SourceTask(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for p in (
            patch.object(host, "DB", Path(tmp.name) / "lab.db"),
            patch.object(host, "SOURCE", SOURCE),
            patch.object(host, "completion", side_effect=AssertionError),
            patch.object(host.threading, "Thread", side_effect=AssertionError),
        ):
            p.start()
            self.addCleanup(p.stop)
        host.init()
        self.data = {
            "op": "from-source",
            "key": "f3413700-4305-4da8-b64a-29b27234b962",
            "query": REQ,
            "text": "Verify the cost",
            "refs": [1],
        }

    def test_frozen_evidence_and_retry(self):
        card = host.change(self.data)
        tid = card["id"]
        self.assertEqual(
            (card["project"], card["stage"], card["worker"]),
            ("Relay", "Ready", "strata"),
        )
        self.assertEqual(host.change(self.data), card)
        with self.assertRaises(ValueError):
            host.change(dict(self.data, text="Changed request"))
        self.assertEqual(len(host.read("/api/board")), 1)
        original = host.read(f"/api/task/{tid}")
        self.assertEqual(original["investigation"]["question"], REQ["question"])
        self.assertEqual(original["investigation"]["revision"], SOURCE["revision"])
        self.assertEqual(original["readonly"], list(original["files"]))
        self.assertEqual(len(original["readonly"]), 1)
        self.assertIn("3 |     400", original["context"])
        self.assertNotIn("3 | ", next(iter(original["files"].values())))
        self.assertIn(REQ["question"], original["context"])
        self.assertNotIn("NEVER SEND", json.dumps(original))
        self.assertEqual(original["previews"], [])
        self.assertEqual([e["kind"] for e in original["events"]], ["created"])
        with patch.object(host, "SOURCE", None):
            host.init()
            clone = host.change({"op": "fork", "id": tid, "rev": 0, "text": "Recheck"})
            self.assertEqual(host.read(f"/api/task/{tid}"), original)
            copy = host.read(f"/api/task/{clone['id']}")
            for k in ("readonly", "files", "investigation"):
                self.assertEqual(copy[k], original[k])
            self.assertIn(
                "400", board.cli_request(["read", str(tid), original["readonly"][0]])
            )

    def test_focus_survives_handoff(self):
        query = dict(REQ, question="Explain this line", path="rules.blood", line=3)
        card = host.change(dict(self.data, query=query))
        detail = host.read(f"/api/task/{card['id']}")
        self.assertEqual(
            detail["investigation"]["focus"], {"path": "rules.blood", "line": 3}
        )
        self.assertIn("Selected line: rules.blood:3", detail["context"])

    def test_refuse_bad_handoffs(self):
        for args in [
            {"refs": v} for v in ([], [0], [1, 1], [True], [2], ["1"], None)
        ] + [
            {"query": dict(REQ, revision="f" * 40)},
            {"query": dict(REQ, question=" ")},
            {"query": dict(REQ, path="unknown", line=1)},
            {"files": {"fake": "contents"}},
            {"edit": True},
            {"worker": "subq"},
            {"key": ""},
            {"text": "   "},
        ]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                host.change(dict(self.data, **args))
        with self.assertRaises(ValueError):
            host.change({"op": "add", "project": "Relay", "text": "No evidence"})
        self.assertEqual(host.read("/api/board"), [])

    def test_local_readonly_review(self):
        card = host.change(self.data)
        tid = card["id"]
        for bad in [
            {"op": "assign", "worker": "openai", "model": "unknown"},
            {"op": "start", "edit": True},
            {"op": "start", "repair": True},
            {"op": "memory"},
        ]:
            with self.assertRaises(ValueError):
                host.change(dict(bad, id=tid, rev=0))
        with board.write() as c:
            board.apply(c, card, "start")
            run = board.last_start(c, tid)
        answer = json.dumps({"action": "finish", "summary": "The cost is 400."})
        with (
            patch.object(host, "SOURCE", None),
            patch.object(host, "completion", return_value=answer) as model,
        ):
            host.work(tid, run)
            model.assert_called_once()
            worker, request = model.call_args.args
            self.assertEqual(worker, "strata")
            prompt = request["messages"][0]["content"]
            self.assertIn(REQ["question"], prompt)
            self.assertIn("400", prompt)
            self.assertNotIn("NEVER SEND", prompt)
            self.assertNotIn('"action":"replace"', prompt)
        report = host.read(f"/api/task/{tid}")
        self.assertEqual(report["task"]["stage"], "Review")
        self.assertIn("read-only", report["events"][-1]["text"].lower())
