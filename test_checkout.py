"""Detached checks and review receipts against a disposable, registered Git project."""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from testsupport import git_project as project
from testsupport import host


class Checkout(unittest.TestCase):
    def setUp(self):
        self.state = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(host, "DB", self.state / "board.db"))
        self.enterContext(patch.object(host, "SOURCE", None))
        self.files = {
            "settings.json": '{"count":1}\n',
            "index.md": "Unchanged\n",
            "docs/guide.md": "Original\n",
        }
        self.edits = {
            **self.files,
            "settings.json": '{"count":2}\n',
            "docs/guide.md": "Café 桜",
        }
        bundle = {
            "project": "Workshop",
            "profile": "files",
            "revision": "a" * 40,
            "files": self.files,
        }
        self.enterContext(patch.object(host, "PROJECT_BUNDLES", {"Workshop": bundle}))
        host.init(recover=False)
        self.task = host.new(
            "Workshop",
            "Update the guide and settings",
            source_rev=bundle["revision"],
            scope=host.registered_projects()[0]["scopes"][0]["id"],
        )
        self.task["edit"] = True
        self.repo = project.task_repository(self.state, self.task)

    def test_noop_edit_returns_baseline_without_python_checks_or_a_review(self):
        with patch.object(project, "file_checks", side_effect=AssertionError):
            review = project.verify(self.state, self.task, self.files)
        self.assertEqual([row["name"] for row in review["before"]], sorted(self.files))
        self.assertTrue(all(row["pass"] for row in review["before"]))
        self.assertEqual(review["tests"], review["before"])
        self.assertEqual(review["diff"], "")
        self.assertEqual(review["patches"], [])
        self.assertFalse(review["passed"])
        self.assertIn("No changes to review", review["summary"])
        with self.assertRaises(ValueError):
            project.pin(self.state, self.task, 1, review)

    def test_selected_edit_checks_nested_numbers_and_conflicts_in_checkout(self):
        edits = {
            **self.files,
            "settings.json": '{"counts":[1,-Infinity]}\n',
            "docs/guide.md": "Example\n>>>>>>> incoming\n",
        }
        with patch.object(project, "file_checks", side_effect=AssertionError):
            review = project.verify(self.state, self.task, edits)
        self.assertTrue(all(row["pass"] for row in review["before"]))
        self.assertFalse(review["passed"])
        self.assertEqual(
            {row["name"]: row["detail"] for row in review["tests"] if not row["pass"]},
            {
                "settings.json": "Invalid or deeply nested JSON",
                "docs/guide.md": "Resolve conflict markers",
            },
        )

    def test_static_checks_distinguish_syntax_from_text(self):
        tree = self.state / "static"
        tree.mkdir()
        files = {
            "bad.JSON": '{"count":Infinity}',
            "ok.json": '["NaN","Infinity",-1.2e3]',
            "bad.TOML": "[build]\nx=1\nx=2\n",
            "ok.toml": '[build.release]\ntags = ["stable", "桜"]\n',
            "conflict.json": "{\n<<<<<<< incoming\n",
            "example.md": "    <<<<<<< quoted example\n",
        }
        for name, body in files.items():
            (tree / name).write_text(body)
        rows = project.file_checks(tree, list(files))
        self.assertEqual([row["name"] for row in rows], list(files))
        self.assertEqual(
            [row["pass"] for row in rows], [False, True, False, True, False, True]
        )
        self.assertEqual(rows[2]["detail"], "Invalid or deeply nested TOML")
        self.assertEqual(rows[4]["detail"], "Resolve conflict markers")

    def test_too_deep_json_keeps_the_diff_and_leaves_the_base_intact(self):
        original = project.git(self.repo, "worktree", "list", "--porcelain")
        for depth in (128, 129):
            text = "[" * depth + "0" + "]" * depth + "\n"
            review = project.verify(
                self.state, self.task, {**self.files, "settings.json": text}
            )
            self.assertEqual(review["passed"], depth == 128)
            self.assertIn(text, review["diff"])
        self.assertEqual(review["tests"][-1]["detail"], "Invalid or deeply nested JSON")
        with self.assertRaises(ValueError):
            project.pin(self.state, self.task, 1, review)
        self.assertEqual(
            project.git(self.repo, "worktree", "list", "--porcelain"), original
        )
        self.assertEqual(
            project.git(self.repo, "rev-parse", "main").strip(), self.task["base"]
        )

    def test_static_toml_integer_bounds(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Path(tmp)
            for value in (-(2**63), 2**63 - 1, -(2**63) - 1, 2**63):
                (tree / "limits.toml").write_text(f"limit = {value}\n")
                result = project.file_checks(tree, ["limits.toml"])
                self.assertEqual(result[0]["pass"], -(2**63) <= value < 2**63)

    def test_timer_edit_requires_three_distinct_fields_and_integer_durations(self):
        task = host.new(project.PROJECT, "Check the durations")
        task["edit"] = True
        base = project.tests(project.task_repository(self.state, task))
        self.assertEqual(
            [row["name"] for row in base], ["Focus", "Short break", "Long break"]
        )
        self.assertEqual([row["pass"] for row in base], [False, True, True])
        valid = project.INITIAL.replace("25,", "1500,")
        with patch.object(project, "tests", side_effect=AssertionError):
            review = project.verify(self.state, task, {project.FILE: valid})
            self.assertEqual(review["before"], base)
            self.assertTrue(review["passed"])
            for value in ("1500.0", "1.5e3", '"1500"', "true"):
                with self.subTest(value=value):
                    body = valid.replace("1500", value)
                    review = project.verify(self.state, task, {project.FILE: body})
                    self.assertFalse(review["passed"])
                    rows = review["tests"]
                    self.assertEqual([row["pass"] for row in rows], [False, True, True])
                    self.assertEqual(
                        rows[0]["detail"], "Expected 1500 s, got invalid s"
                    )
            for extra in ('"extra": 1', r'"focus_\u0073econds": 1500'):
                with self.subTest(extra=extra):
                    body = valid.replace("{", "{" + extra + ",")
                    review = project.verify(self.state, task, {project.FILE: body})
                    self.assertFalse(review["passed"])
                    self.assertEqual(
                        [row["pass"] for row in review["tests"]], [False] * 3
                    )

    def test_suite_exception_after_staging_releases_detached_checkout(self):
        worktrees = project.git(self.repo, "worktree", "list", "--porcelain")
        seen = []

        def suite(tree):
            seen.append((tree / "docs/guide.md").read_text())
            if len(seen) == 2:
                raise RuntimeError("interrupted checks")
            return project.file_checks(tree, sorted(self.files))

        with self.assertRaisesRegex(RuntimeError, "interrupted checks"):
            project.compare(self.repo, self.task, self.edits, suite, "text checks")
        self.assertEqual(seen, ["Original\n", "Café 桜"])
        self.assertEqual(
            project.git(self.repo, "worktree", "list", "--porcelain"), worktrees
        )
        self.assertEqual(project.git(self.repo, "status", "--porcelain"), "")

    def test_export_binds_each_patch_to_its_path_and_reviewed_tree(self):
        review = project.verify(self.state, self.task, self.edits)
        project.pin(self.state, self.task, 1, review)
        oid = review["commit"]
        done = dict(self.task, stage="Done", commit=oid)
        base = self.task["base"]
        expected = [
            {
                "path": name,
                "diff": project.git(self.repo, "diff", base, oid, "--", name),
            }
            for name in ("docs/guide.md", "settings.json")
        ]
        self.assertEqual(review["patches"], expected)
        exported = project.approved_patch(self.state, done, 1, review, oid)
        self.assertEqual(exported, project.git(self.repo, "diff", base, oid))
        self.assertIn("+Café 桜", exported)
        first, second = expected
        for mismatch in (
            [dict(first, path=second["path"]), dict(second, path=first["path"])],
            [dict(first, diff=exported), dict(second, diff="")],
            [first, dict(second, diff=second["diff"] + "extra\n")],
        ):
            with self.subTest(patches=mismatch), self.assertRaises(ValueError):
                project.approved_patch(
                    self.state, done, 1, dict(review, patches=mismatch), oid
                )
        stale = dict(
            review, tree=project.git(self.repo, "rev-parse", base + "^{tree}").strip()
        )
        with self.assertRaises(ValueError):
            project.confirm(self.state, done, 1, stale, oid)

    def test_suite_cannot_change_the_approved_tree(self):
        initial = project.git(self.repo, "worktree", "list", "--porcelain")
        for stage in ("before", "after"):

            def suite(tree, stage=stage):
                target = tree / "docs/guide.md"
                if (target.read_text() == "Original\n") == (stage == "before"):
                    target.write_text("Unchecked change")
                return [{"name": "Check", "pass": True}]

            with (
                self.subTest(stage=stage),
                self.assertRaisesRegex(ValueError, "changed the .*checkout"),
            ):
                project.compare(self.repo, self.task, self.edits, suite, "text checks")
            self.assertEqual(
                project.git(self.repo, "worktree", "list", "--porcelain"), initial
            )

    def test_git_environment_and_literal_title(self):
        title = "   -m Fix ·  two files\n$(false)"
        task = dict(self.task, title=title)
        # A caller's Git selection must never reach the private command.
        with patch.dict(
            os.environ,
            GIT_DIR=str(self.state / "unrelated"),
            GIT_AUTHOR_NAME="Another user",
            GIT_INDEX_FILE=str(self.state / "unexpected-index"),
        ):
            review = project.verify(self.state, task, self.edits)
            project.pin(self.state, task, 7, review)
        self.assertEqual(
            project.git(self.repo, "show", "-s", "--format=%an%n%s", review["commit"]),
            "Relay Lab\n-m Fix · two files $(false)\n",
        )
        self.assertFalse((self.state / "unexpected-index").exists())

    def test_title_stays_off_git_command_line(self):
        binary = shutil.which("git")
        self.assertIsNotNone(binary)
        review = project.verify(self.state, self.task, self.edits)
        with tempfile.TemporaryDirectory(dir="/tmp") as directory:
            wrapper = Path(directory) / "git"
            capture = Path(directory) / "argv"
            wrapper.write_text(f"""#!{sys.executable}
import os, sys
if 'commit-tree' in sys.argv:
    with open({str(capture)!r},'w') as stream:
        stream.write(repr(sys.argv))
os.execv({binary!r},sys.argv)
""")
            wrapper.chmod(0o700)
            with patch.dict(
                project.GIT_ENV, PATH=directory + os.pathsep + project.GIT_ENV["PATH"]
            ):
                project.pin(self.state, self.task, 1, review)
            self.assertNotIn(self.task["title"], capture.read_text())
        self.assertEqual(
            project.git(
                self.repo, "show", "-s", "--format=%s", review["commit"]
            ).strip(),
            self.task["title"],
        )

    def test_legacy_review_without_file_boundaries_can_be_confirmed_but_not_exported(
        self,
    ):
        review = project.verify(self.state, self.task, self.edits)
        project.pin(self.state, self.task, 1, review)
        del review["patches"]
        done = dict(self.task, stage="Done", commit=review["commit"])
        project.confirm(self.state, done, 1, review, review["commit"])
        with self.assertRaises(ValueError):
            project.approved_patch(self.state, done, 1, review, review["commit"])

    def test_retry_cannot_replace_an_existing_run_ref(self):
        review = project.verify(self.state, self.task, self.edits)
        project.pin(self.state, self.task, 1, review)
        other = project.verify(
            self.state, self.task, {**self.edits, "index.md": "Retry\n"}
        )
        with self.assertRaises((ValueError, subprocess.CalledProcessError)):
            project.pin(self.state, self.task, 1, other)
        oid = review["commit"]
        project.confirm(self.state, dict(self.task, commit=oid), 1, review, oid)
