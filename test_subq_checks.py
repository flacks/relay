"""Offline policy checks use a disposable export with no project or provider access."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import subq_checks as checks


class SubqChecks(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.src = self.root / "policy"
        self.src.mkdir()
        (self.src / "package.blood").write_text(
            'Package { name: "policy", ffi: Ffi { symbols: ["subq_*"] } }\n'
        )
        self.routing = self.src / "routing.blood"
        self.routing.write_text("""namespace policy

@export("subq_apply")
pub fn apply(kind: u32, input: [u8], mut output: [u8]) -> u64 {
    if kind != 4 || input.len() == 0 { return 0 }
    let reply = r#"{"object":"list","data":[]}"#
    let _ = std.slice.copy_bytes(mut output, reply)
    reply.len()
}
""")

    def test_strict_replies(self):
        ok = {"parallel_tool_calls": False}
        self.assertTrue(checks.valid(json.dumps(ok), ok))
        for raw in [
            '{"parallel_tool_calls":0}',
            '{"parallel_tool_calls":true,"parallel_tool_calls":false}',
            "[]",
            "null",
            "private",
        ]:
            self.assertFalse(checks.valid(raw, ok))
        expected = ("background", "bool")
        for value in ["must be boolean", "background unsupported", "", {}, False, None]:
            self.assertFalse(checks.valid(json.dumps(value), expected))
        self.assertTrue(checks.valid('"background must be boolean"', expected))

    def test_reject_linked_inputs(self):
        self.routing.unlink()
        self.routing.symlink_to("package.blood")
        with (
            self.assertRaises(ValueError),
            patch.object(checks.build, "_runner") as launch,
        ):
            checks.tests(self.root)
        launch.assert_not_called()

    def test_build_failure_hides_output_and_skips_checks(self):
        with (
            patch.object(checks.build, "configuration", return_value={}),
            patch.object(checks, "compile_policy", return_value=None),
            patch.object(checks.build, "execute") as run,
        ):
            result = checks.tests(self.root)
        run.assert_not_called()
        self.assertEqual(result[0]["name"], "Blood build")
        self.assertFalse(any(row["pass"] for row in result))
        self.assertTrue(all(row["skipped"] for row in result[1:]))

    def test_runtime_never_returns_program_output(self):
        with (
            patch.object(checks.build, "configuration", return_value={}),
            patch.object(checks, "compile_policy", return_value=Path("runner")),
            patch.object(checks.build, "execute") as run,
        ):
            for response in [
                (-1, "", "private"),
                (0, "private", ""),
                (0, '{"error":"private"}', "private"),
            ]:
                run.return_value = response
                result = checks.tests(self.root)
                self.assertTrue(result[0]["pass"])
                self.assertFalse(any(row["pass"] for row in result[1:]))
                self.assertNotIn("private", str(result))

    @unittest.skipUnless(os.environ.get("RELAY_BUILD_TOOLS"), "No Blood build manifest")
    def test_sandboxed_export(self):
        # A malformed extra source must never enter either compiler namespace.
        (self.src / "unlisted.blood").write_text("invalid")
        result = checks.tests(self.root)
        self.assertEqual(
            [row["name"] for row in result if row["pass"]],
            ["Blood build", "Catalog without access"],
        )
        self.assertFalse(any(row.get("skipped") for row in result))
        self.routing.write_text("private compiler diagnostic")
        result = checks.tests(self.root)
        self.assertFalse(result[0]["pass"])
        self.assertNotIn("private", str(result))
