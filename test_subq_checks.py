"""Offline policy checks use a disposable export with no project or provider access."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from testsupport import isolated_build as checks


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

    def test_reject_linked_inputs(self):
        self.routing.unlink()
        self.routing.symlink_to("package.blood")
        with (
            self.assertRaises(ValueError),
            patch.object(checks, "_runner") as launch,
        ):
            checks.policy_tests(self.root)
        launch.assert_not_called()

    @unittest.skipUnless(os.environ.get("RELAY_BUILD_TOOLS"), "No Blood build manifest")
    def test_build_failure_hides_output_and_skips_checks(self):
        self.routing.write_text("private compiler diagnostic")
        result = checks.policy_tests(self.root)
        self.assertEqual(len(result), 22)
        self.assertEqual(result[0]["name"], "Blood build")
        self.assertFalse(any(row["pass"] for row in result))
        self.assertTrue(all(row["skipped"] for row in result[1:]))
        self.assertNotIn("private", str(result))

    @unittest.skipUnless(os.environ.get("RELAY_BUILD_TOOLS"), "No Blood build manifest")
    def test_timeout_stops_the_policy_suite(self):
        self.routing.write_text(
            self.routing.read_text().replace(
                "if kind != 4",
                "provide { std.sys.Clock.Live } { std.time.sleep(std.time.seconds(9)) }\n    if kind != 4",
            )
        )
        result = checks.policy_tests(self.root)
        self.assertTrue(result[0]["pass"], result)
        self.assertEqual(result[1]["detail"], "Policy check timed out")
        self.assertFalse(any(row["pass"] for row in result[1:]))
        self.assertTrue(all(row["skipped"] for row in result[2:]))
        self.assertEqual(result[-1]["detail"], "Skipped after timeout")

    @unittest.skipUnless(os.environ.get("RELAY_BUILD_TOOLS"), "No Blood build manifest")
    def test_sandboxed_export(self):
        # A malformed extra source must never enter either compiler namespace.
        (self.src / "unlisted.blood").write_text("invalid")
        result = checks.policy_tests(self.root)
        self.assertEqual(
            [row["name"] for row in result if row["pass"]],
            ["Blood build", "Catalog without access"],
        )
        self.assertFalse(any(row.get("skipped") for row in result))
        self.routing.write_text(
            self.routing.read_text().replace(
                '{"object":"list","data":[]}', '{"error":"private"}'
            )
        )
        result = checks.policy_tests(self.root)
        self.assertTrue(result[0]["pass"])
        self.assertFalse(any(row["pass"] for row in result[1:]))
        self.assertNotIn("private", str(result))
