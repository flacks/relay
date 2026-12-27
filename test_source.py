"""The source viewer has no access to a mutable checkout or to worker dispatch."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import git_project
import host
import source_export


class Source(unittest.TestCase):
    def test_revision_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)

            def git(*args):
                return git_project.git(repo, *args)

            git("init", "-q", "--object-format=sha1")
            (repo / "hello.blood").write_text("fn hello() {}\n")
            (repo / "unlisted.txt").write_text("Excluded.")
            (repo / "link").symlink_to("hello.blood")
            git("add", ".")
            git("commit", "-qm", "First version")
            base = git("rev-parse", "HEAD").strip()
            (repo / "hello.blood").write_text("fn changed() {}\n")
            git("commit", "-qam", "Second version")
            (repo / "hello.blood").write_text("Not yet committed.")
            (repo / "untracked.txt").write_text("Untracked.")
            before = git("status", "--porcelain")
            snapshot = source_export.extract(repo, base, ["hello.blood"])
            self.assertEqual(
                snapshot["files"], [{"path": "hello.blood", "text": "fn hello() {}\n"}]
            )
            self.assertEqual(
                [c["title"] for c in snapshot["history"]], ["First version"]
            )
            for paths in [["link"], ["untracked.txt"], ["../other"]]:
                with self.assertRaises(ValueError):
                    source_export.extract(repo, base, paths)
            with self.assertRaises(ValueError):
                source_export.extract(repo, "HEAD", ["hello.blood"])
            self.assertEqual(before, git("status", "--porcelain"))

    def test_line_anchors(self):
        for body in ("nothing", "match\nmatch"):
            with self.assertRaises(ValueError):
                source_export.anchor(body, "match")
        self.assertEqual(source_export.anchor("first\nsecond match", "match"), 2)

    def test_view_is_separate(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(host, "DB", Path(tmp) / "test.db"),
        ):
            host.init()
            with patch.object(host, "SOURCE", None), self.assertRaises(ValueError):
                host.read("/api/source")
            with (
                patch.object(host, "SOURCE", {"name": "Relay", "revision": "a" * 40}),
                patch.object(host, "completion", side_effect=AssertionError),
            ):
                self.assertEqual(host.read("/api/source")["name"], "Relay")
                self.assertNotIn("Relay", host.read("/api/settings")["projects"])
                with self.assertRaises(ValueError):
                    host.change({"op": "add", "project": "Relay", "text": "Do work"})
                self.assertEqual(host.read("/api/board"), [])
