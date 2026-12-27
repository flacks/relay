"""Question handling must stay separate from all task work and delivery."""

import json
import os
import unittest
from pathlib import Path
from unittest.mock import patch

import host
import source_ask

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
                host, "transaction", side_effect=AssertionError("No DB access")
            ),
        ):
            p.start()
            self.addCleanup(p.stop)
        mock = patch.object(host, "completion")
        self.addCleanup(mock.stop)
        self.complete = mock.start()

    def test_local_only(self):
        self.complete.return_value = json.dumps(
            {"points": [{"text": "It returns 400.", "refs": [1]}]}
        )
        result = host.ask_source(REQ)
        self.assertEqual(result["revision"], SOURCE["revision"])
        self.assertEqual(result["points"][0]["refs"], [1])
        ref = result["sources"][0]
        self.assertEqual((ref["path"], ref["line"]), ("rules.blood", 2))
        self.complete.assert_called_once()
        worker, request = self.complete.call_args.args
        self.assertEqual((worker, request["model"]), ("strata", host.STRATA))
        self.assertIn("400", json.dumps(request))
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
        for refs in [[], [False], [0], [-1], [2], ["1"], [1, 1]]:
            self.complete.return_value = json.dumps(
                {"points": [{"text": "Claim", "refs": refs}]}
            )
            with self.assertRaisesRegex(ValueError, "citation"):
                host.ask_source(REQ)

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
        self.complete.return_value = '{"points":[]}'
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
        self.complete.return_value = '{"points":[]}'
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
