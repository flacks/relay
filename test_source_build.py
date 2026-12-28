"""Fixture-only checks for the pinned release build and engine protocols."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import isolated_build as build

ROOT = Path(__file__).resolve().parent
SUITES = (build.relay_tests, build.navigation_tests, build.context_tests)


class SourceBuild(unittest.TestCase):
    def test_input_bounded_before_launch(self):
        with patch.object(build.subprocess, "run") as launch:
            with self.assertRaises(ValueError):
                build.invoke([], 1, payload=b"x" * 4097)
            launch.assert_not_called()

    def test_output_rejects_truncation_and_invalid_bytes(self):
        def write_output(cmd, *, stdout, **kwargs):
            stdout.write(cmd[0])
            return build.subprocess.CompletedProcess(cmd, 0)

        with patch.object(build.subprocess, "run", side_effect=write_output):
            for data in [b"[]".ljust(4096) + b"extra", b'["\xff"]']:
                _, out, _ = build.invoke([data], 1, payload=b"{}")
                with self.assertRaises(ValueError):
                    json.loads(out)

    def test_compile_failure_skips_cases_and_hides_output(self):
        with (
            patch.object(build, "configuration", return_value={}),
            patch.object(build, "build", return_value=(1, "private", "private")),
            patch.object(build, "execute") as run,
        ):
            for suite in SUITES:
                checks = suite(ROOT)
                run.assert_not_called()
                self.assertFalse(checks[0]["pass"])
                self.assertGreater(len(checks), 1)
                self.assertTrue(all(c["skipped"] and not c["pass"] for c in checks[1:]))
                self.assertNotIn("private", str(checks))

    def test_protocol_fails_closed(self):
        rows = [
            {"name": label, "pass": True, "detail": "private"}
            for label in build.DOC_CHECKS
        ]
        good = json.dumps(rows)
        self.assertTrue(build.valid_doc_reply(good, True))
        self.assertFalse(build.valid_doc_reply(good, False))
        for raw in [
            "private",
            "null",
            json.dumps(rows[:-1]),
            json.dumps(rows[::-1]),
            good.replace("true", "1"),
            good.replace("true", 'true, "pass": true'),
            good.replace('"private"', '""'),
            good + "private",
        ]:
            self.assertFalse(build.valid_doc_reply(raw, True))

    def test_runtime_errors_never_appear_in_review(self):
        def compiled(_config, _tree, dest, _sources):
            (dest / "folio").touch()
            return 0, "", ""

        with (
            patch.object(build, "configuration", return_value={}),
            patch.object(build, "build", side_effect=compiled),
            patch.object(build, "execute") as run,
        ):
            for response in [
                (-1, "", "private"),
                (0, "private", ""),
                (0, "", "private"),
            ]:
                run.return_value = response
                for suite in SUITES:
                    checks = suite(ROOT)
                    self.assertTrue(checks[0]["pass"])
                    self.assertTrue(all(not c["pass"] for c in checks[1:]))
                    self.assertNotIn("private", str(checks))

    def test_disallow_linked_inputs(self):
        with (
            tempfile.TemporaryDirectory() as root,
            patch.object(build, "build") as compiler,
        ):
            src = Path(root)
            for path in build.RELAY_SOURCES:
                if path == "docs.blood":
                    (src / path).symlink_to("tools.blood")
                else:
                    (src / path).touch()
            with (
                patch.object(build, "configuration", return_value={}),
                self.assertRaises(ValueError),
            ):
                build.relay_tests(src)
            compiler.assert_not_called()

    @unittest.skipUnless(os.environ.get("RELAY_BUILD_TOOLS"), "No Blood build manifest")
    def test_sandboxed_relay_protocol(self):
        checks = build.relay_tests(ROOT)
        passed = {c["name"] for c in checks if c["pass"]}
        self.assertIn("Blood build", passed)
        self.assertIn("Ordinary link", passed)
        self.assertIn("Broken link", passed)
        self.assertIn("Broken link before code", passed)
        self.assertIn("Broken link after code", passed)
        self.assertIn("Mismatched closing run", passed)
        self.assertIn("Unclosed code span", passed)
        self.assertIn("Fenced example", passed)
        self.assertFalse(any(c.get("skipped") for c in checks))

    def test_context_protocol(self):
        for _, request, expected, _ in build.context_cases():
            self.assertLessEqual(len(json.dumps(request).encode()), 4096)
            worker, required = expected
            prompt = " ".join(required)
            if worker == "openai":
                field = "store"
                body = {
                    "input": prompt,
                    "effort": "medium",
                    "speed": "standard",
                    "max_output_tokens": 1800,
                }
            else:
                field = "stream"
                body = {
                    "messages": [{"role": "user", "content": prompt}],
                    "max_tokens": 1800,
                }
            reply = {**body, field: False, "model": request["task"]["model"]}
            good = json.dumps(reply)
            self.assertTrue(build.valid_context_reply(good, expected))
            for raw in [
                "[]",
                "null",
                good + "extra",
                *(
                    good.replace(term, "absent")
                    for term in ("Preserve units", required[-1])
                ),
                good.replace("1800", "1800.0"),
                good.replace(required[-1], required[-1] + " UNREQUESTED"),
                good.replace(required[-1], required[-1] + "桜" * 6667),
                json.dumps({**reply, field: 0}),
                json.dumps({**reply, "model": "other"}),
                json.dumps({**reply, "tools": []}),
                '{"model":"other",' + good[1:],
            ]:
                self.assertFalse(build.valid_context_reply(raw, expected))

    @unittest.skipUnless(os.environ.get("RELAY_BUILD_TOOLS"), "No Blood build manifest")
    def test_sandboxed_context_protocol(self):
        checks = build.context_tests(ROOT)
        self.assertGreaterEqual(len(checks), 3)
        self.assertTrue(all(row["pass"] for row in checks), checks)

    def test_navigation_protocol(self):
        reply = {
            "task": {"stage": "Working"},
            "effect": "read",
            "kind": "read",
            "step": {"path": "src/demo"},
            "result": "src/demo:3: OK",
            "opened": [],
            "changes": [],
            "error": "",
        }
        expected = ("read", "src/demo", lambda text: text == "src/demo:3: OK")
        self.assertTrue(build.valid_navigation_reply(json.dumps(reply), expected))
        for raw in [
            "null",
            "[]",
            "private",
            json.dumps(reply).replace('"Working"', '"Blocked"'),
            json.dumps({**reply, "step": {"path": "src/demo:3"}}),
            json.dumps({**reply, "effect": "replace"}),
            json.dumps({**reply, "changes": [{"path": "src/demo"}]}),
            json.dumps({**reply, "result": []}),
            json.dumps({**reply, "result": "private"}),
            json.dumps(reply).replace('"Working"', '"Ready", "stage": "Working"'),
        ]:
            self.assertFalse(build.valid_navigation_reply(raw, expected))

    @unittest.skipUnless(os.environ.get("RELAY_BUILD_TOOLS"), "No Blood build manifest")
    def test_sandboxed_navigation_protocol(self):
        checks = build.navigation_tests(ROOT)
        self.assertEqual(checks[0]["name"], "Blood build")
        self.assertFalse(any(c.get("skipped") for c in checks))
        expected = {
            "First line",
            "Numbered excerpt",
            "Bounded excerpt",
            "Late search match",
        }
        self.assertLessEqual(
            expected | {"Archived range", "Exact path first"},
            {c["name"] for c in checks},
        )
        self.assertLessEqual({c["name"] for c in checks if not c["pass"]}, expected)
