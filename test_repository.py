"""Seed isolation and bounded history using only disposable Git repositories."""

import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

from testsupport import git_project as project
from testsupport.git_project import git


class Repository(unittest.TestCase):
    def setUp(self):
        self.state = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.repo = project.repository(self.state)

    def test_concurrent_seed_reuses_one_complete_snapshot(self):
        rev = "a" * 40
        docs = {"README.md": "Intro\n", "peek/README.md": "Résumé 桜"}
        start = Barrier(4)

        def create(_):
            start.wait(timeout=10)
            return project.seed(self.state, project.DOCS, rev, docs)

        with ThreadPoolExecutor(max_workers=4) as pool:
            bases = list(pool.map(create, range(4)))
        repo = project.repository(self.state, project.DOCS, rev)
        base = git(repo, "rev-parse", "refs/heads/main").strip()
        self.assertEqual(bases, [base] * 4)
        self.assertEqual(git(repo, "rev-list", "--count", base), "1\n")
        self.assertEqual(git(repo, "remote"), "")
        for path, body in docs.items():
            self.assertEqual(git(repo, "show", f"{base}:{path}"), body)
        with self.assertRaises(ValueError):
            project.seed(
                self.state, project.DOCS, rev, {**docs, "README.md": "Changed"}
            )

    def test_reuse_rejects_extra_paths_and_changed_modes_without_repair(self):
        for change in ("extra", "executable"):
            with self.subTest(change=change):
                state = self.state / change
                state.mkdir()
                project.seed(state, project.PROJECT)
                repo = project.repository(state)
                if change == "extra":
                    (repo / "extra.md").write_text("Unregistered")
                    git(repo, "add", "extra.md")
                else:
                    git(repo, "update-index", "--chmod=+x", project.FILE)
                git(repo, "commit", "-qm", change)
                tip = git(repo, "rev-parse", "main")
                with self.assertRaises(ValueError):
                    project.seed(state, project.PROJECT)
                self.assertEqual(git(repo, "rev-parse", "main"), tip)

    def test_empty_target_cannot_borrow_an_enclosing_repository(self):
        git(self.state, "init", "-q", "-b", "main", "--object-format=sha1")
        (self.state / project.FILE).write_text(project.INITIAL)
        git(self.state, "add", project.FILE)
        git(self.state, "commit", "-qm", "Unrelated parent")
        self.repo.mkdir()
        with self.assertRaises(ValueError):
            project.seed(self.state, project.PROJECT)
        self.assertEqual(list(self.repo.iterdir()), [])

    def test_approval_runs_related_suites_without_granting_sibling_files(self):
        for key, names, suites in [
            ("expanded-000100", ("source.blood",), ["navigation", "source"]),
            (
                "expanded-101101",
                ("docs.blood", "tools.blood", "source.blood", "contracts.blood"),
                ["markdown", "navigation", "context", "source"],
            ),
        ]:
            with (
                self.subTest(key=key),
                patch.object(project.blood, "run_engine_cases") as run,
            ):
                self.assertEqual(project.expansion_key(reversed(names)), key)
                task = {"project": project.CODE, "scope": key}
                scope = project.task_scope(task, names)
                self.assertEqual(scope.files, tuple(sorted(names)))
                scope.run(self.state)
                run.assert_called_once_with(self.state, suites)
                with self.assertRaisesRegex(ValueError, "approved Relay scope"):
                    project.task_scope(task, (*names, "navigation.blood"))

    def test_history_limits_matching_commits_at_task_tip_and_clips_unicode(self):
        base = project.seed(self.state, project.PROJECT)
        git(self.repo, "checkout", "-q", "--detach", base)
        expected = []
        for i in range(9):
            title = "Update " + "桜" * 241 if i == 8 else f"Update {i}"
            (self.repo / project.FILE).write_text(f"[{i}]\n")
            (self.repo / "other.json").write_text(f"[{i}]\n")
            git(self.repo, "add", project.FILE, "other.json")
            git(self.repo, "commit", "-qm", title)
            oid = git(self.repo, "rev-parse", "HEAD").strip()
            expected.insert(
                0, {"oid": oid, "title": title[:240], "paths": [project.FILE]}
            )
        (self.repo / "other.json").write_text("[]\n")
        git(self.repo, "commit", "-qam", "Unrelated")
        tip = git(self.repo, "rev-parse", "HEAD").strip()
        (self.repo / project.FILE).write_text("[]\n")
        git(self.repo, "commit", "-qam", "Later work")
        task = {"project": project.PROJECT, "base": base, "commit": tip}
        self.assertEqual(project.history(self.state, task), expected[:8])
        self.assertEqual(
            project.recent_commits(self.repo, tip, [project.FILE]), expected[:8]
        )
