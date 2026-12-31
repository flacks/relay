"""Fixture-only checks for the pinned release build and engine protocols."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import test_runner
from testsupport import git_project as project
from testsupport import isolated_build as build

ROOT = Path(__file__).resolve().parent
SUITES = ("markdown", "navigation", "context", "source")


class ApprovedScope(unittest.TestCase):
    def test_exact_files_and_persisted_order(self):
        paths = ("tools.blood", "docs.blood", "source.blood")
        key = project.expansion_key(reversed(paths))
        self.assertEqual(key, "expanded-101100")
        self.assertNotIn(key, project.SCOPES)
        self.assertTrue(project.ranged(key))
        self.assertFalse(project.external(key))
        self.assertEqual(project.writable(project.CODE, key), tuple(sorted(paths)))
        task = {"project": project.CODE, "scope": key}
        scope = project.task_scope(task, paths)
        self.assertIn("Markdown", scope.checks)
        self.assertIn("search", scope.checks)
        self.assertIn("Range permissions", scope.checks)
        self.assertNotIn("prompts", scope.checks)
        for bad in [(), ("docs.blood",) * 2, ("engine.blood",), ("../tools.blood",)]:
            with self.assertRaises(ValueError):
                project.expansion_key(bad)
        for bad in [
            "expanded-000000",
            "expanded-1",
            "expanded-11111X",
            "expanded-1111111",
        ]:
            self.assertFalse(project.ranged(bad))
            with self.assertRaises(ValueError):
                project.code_scope(bad)
        with self.assertRaises(ValueError):
            project.task_scope(task, (*paths, "navigation.blood"))

    def test_expansion_preserves_base_and_limits_history(self):
        rev = "a" * 40
        paths = ("docs.blood", "context.blood")
        snapshot = {path: "sample\n" for path in build.RELAY_SOURCES}
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            base = project.seed(state, project.CODE, rev, snapshot, "markdown")
            task = {
                "project": project.CODE,
                "scope": project.expansion_key(paths),
                "base": base,
                "sourceRev": rev,
            }
            history = project.history(state, task)
            self.assertEqual(history[0]["oid"], base)
            self.assertCountEqual(history[0]["paths"], paths)
            with self.assertRaises(ValueError):
                project.verify(state, task, snapshot)

    @unittest.skipUnless(os.environ.get("RELAY_BUILD_TOOLS"), "No Blood build manifest")
    def test_combined_suites_compile_once(self):
        key = project.expansion_key(project.EXPANDABLE)
        with patch.object(build, "_runner", wraps=build._runner) as runner:
            checks = project.code_scope(key).run(ROOT)
            runner.assert_called_once()
            self.assertEqual(runner.call_args.args[1], "verify")
            self.assertEqual(runner.call_args.kwargs["suites"], SUITES)
            self.assertEqual(len(checks), 29)
        self.assertTrue(
            all(c["pass"] for c in checks), [c for c in checks if not c["pass"]]
        )
        names = [c["name"] for c in checks]
        self.assertEqual(len(names), len(set(names)))
        self.assertLessEqual(
            {
                "Blood build",
                "Ordinary link",
                "Plain read",
                "Selected evidence",
                "Editable excerpt",
                "Reference excerpt",
            },
            set(names),
        )


class SourceBuild(unittest.TestCase):
    def test_input_bounded_before_launch(self):
        with patch.object(build, "_runner") as launch:
            with self.assertRaises(ValueError):
                test_runner.execute(None, Path("folio"), "engine", payload=b"x" * 4097)
            launch.assert_not_called()

    def test_reject_unregistered_checks(self):
        with patch.object(build, "_runner") as launch:
            for suites in ([], ["policy"], ["other"], ["context", "policy"]):
                with self.assertRaises(ValueError):
                    build.run_engine_cases(ROOT, suites)
            launch.assert_not_called()

    @unittest.skipUnless(os.environ.get("RELAY_BUILD_TOOLS"), "No Blood build manifest")
    def test_compile_failure_skips_cases_and_hides_output(self):
        with tempfile.TemporaryDirectory() as folder:
            src = Path(folder)
            for path in build.RELAY_SOURCES:
                (src / path).write_text("private compiler diagnostic")
            checks = build.run_engine_cases(src, SUITES)
            self.assertEqual(len(checks), 29)
            self.assertFalse(checks[0]["pass"])
            self.assertTrue(all(c["skipped"] and not c["pass"] for c in checks[1:]))
            self.assertNotIn("private", str(checks))

    @unittest.skipUnless(os.environ.get("RELAY_BUILD_TOOLS"), "No Blood build manifest")
    def test_runtime_errors_never_appear_in_review(self):
        # Time out only the OpenAI case. The Strata case should still run.
        with tempfile.TemporaryDirectory() as folder:
            src = Path(folder)
            for path in build.RELAY_SOURCES:
                (src / path).write_text("namespace relay\n")
            (src / "package.blood").write_text((ROOT / "package.blood").read_text())
            (src / "main.blood").write_text(r"""namespace relay
pub fn main() needs { std.sys.Stdio, std.sys.Clock } fails { std.sys.IoError, std.Malformed } {
    let request = std.sys.Stdio.read_all_bytes(4096)?.to_str()?
    std.sys.Stdio.write_out("private answer")?
    if request.contains("openai") { std.time.sleep(std.time.seconds(9)) }
    std.sys.Stdio.write_err_bytes("private warning")?
}
""")
            checks = build.context_tests(src)
            self.assertTrue(checks[0]["pass"], checks)
            self.assertEqual(checks[1]["detail"], "Engine check timed out")
            self.assertEqual(checks[2]["detail"], "Engine check failed to run")
            self.assertTrue(all(not c["pass"] for c in checks[1:]))
            self.assertNotIn("private", str(checks))

    def test_disallow_linked_inputs(self):
        with (
            tempfile.TemporaryDirectory() as root,
            patch.object(build, "_runner") as compiler,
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

    @unittest.skipUnless(os.environ.get("RELAY_BUILD_TOOLS"), "No Blood build manifest")
    def test_sandboxed_context_protocol(self):
        checks = build.context_tests(ROOT)
        self.assertGreaterEqual(len(checks), 3)
        self.assertTrue(all(row["pass"] for row in checks), checks)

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
