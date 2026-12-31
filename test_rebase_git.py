"""The task rebase helper works on committed copies in private scratch space."""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

APP = Path(os.getenv("RELAY_NATIVE_DIR", Path(__file__).resolve().parent / "build"))
ENV = {
    "PATH": os.environ["PATH"],
    "LANG": "C.UTF-8",
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_AUTHOR_NAME": "Test",
    "GIT_AUTHOR_EMAIL": "test@example.org",
    "GIT_COMMITTER_NAME": "Test",
    "GIT_COMMITTER_EMAIL": "test@example.org",
}


class RebaseGit(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.repo = self.root / "project"
        self.repo.mkdir()
        self.parent = self.root / "stage"
        self.parent.mkdir()
        self.git("init", "-q", "-b", "main")
        self.original = {"web/guide.md": "One\nTwo\nThree\n", "a.txt": "Old\n"}
        (self.repo / "web").mkdir()
        for name, body in self.original.items():
            (self.repo / name).write_text(body)
        self.request = {
            "base": self.commit(),
            "files": self.original,
            "incoming": self.original,
            "parent": str(self.parent),
        }

    def git(self, *args):
        return subprocess.check_output(
            ["git", *args], cwd=self.repo, env=ENV, timeout=10, text=True
        ).strip()

    def commit(self):
        self.git("add", ".")
        self.git("commit", "-qm", "Snapshot")
        return self.git("rev-parse", "HEAD")

    def snapshot(self):
        return {
            p.relative_to(self.root): (p.stat().st_mtime_ns, p.read_bytes())
            for p in self.root.rglob("*")
            if p.is_file()
        }

    def call(self, *, raw=None, **kwargs):
        data = raw or json.dumps({**self.request, **kwargs})
        saved = self.snapshot()
        reply = subprocess.run(
            [APP / "relay-git", self.repo, "rebase"],
            cwd=self.root,
            env=ENV,
            input=data + "\n",
            capture_output=True,
            text=True,
            timeout=15,
            check=True,
        )
        self.assertEqual(saved, self.snapshot())
        self.assertEqual(reply.stderr, "")
        self.assertEqual(list(self.parent.iterdir()), [])
        result = json.loads(reply.stdout)
        self.assertEqual(result["op"], "done")
        return result["result"]

    def test_source_diff_is_sorted_and_reads_only_seed_objects(self):
        target = {"web/guide.md": "Café\nTwo\nThree\n", "a.txt": "No final newline"}
        (self.repo / "a.txt").write_text("Staged edit")
        self.git("add", ".")
        (self.repo / "a.txt").write_text("Local edit")
        (self.repo / ".git/index.lock").touch()
        result = self.call(incoming=target)
        self.assertEqual(result.get("files"), ["a.txt", "web/guide.md"], result)
        self.assertEqual(result["patchFiles"], [])
        self.assertEqual(result["patch"], "")
        self.assertEqual(result["merged"], target)
        diff = result["diff"]
        self.assertIn("diff --git a/a.txt b/a.txt", diff)
        self.assertIn("--- a/web/guide.md\n+++ b/web/guide.md\n", diff)
        self.assertIn("-One\n+Café\n", diff)
        self.assertNotIn("edit", diff)
        self.assertNotIn(str(self.root), diff)
        self.assertEqual(result, self.call(incoming=dict(reversed(target.items()))))

    def test_unchanged_source_can_advance_without_a_diff(self):
        self.assertEqual(
            self.call(),
            {
                "diff": "",
                "files": [],
                "patch": "",
                "patchFiles": [],
                "merged": self.original,
            },
        )

    def test_bad_inputs_fail_before_writing(self):
        for files in (
            {},
            {"a.txt": "Old\n"},
            {**self.original, "extra.txt": "new"},
            {"../a.txt": "bad", "web/guide.md": "bad"},
            {**self.original, "a.txt": "\r\n"},
            {**self.original, "a.txt": "\x00"},
            {**self.original, "a.txt": "x" * 131072},
        ):
            self.assertIn("error", self.call(files=files))
            self.assertIn("error", self.call(incoming=files))
        raw = json.dumps(self.request)
        self.assertIn(
            "error", self.call(raw=raw.replace('"a.txt":', '"a.txt":"x","a.txt":', 1))
        )
        self.assertIn("error", self.call(raw=raw.replace("One", r"\ud800", 1)))
        for base in ("HEAD", "a" * 40, self.git("rev-parse", "HEAD^{tree}")):
            self.assertIn("error", self.call(base=base))
        self.assertIn("error", self.call(parent=str(self.repo)))
        self.assertIn("error", self.call(parent=str(self.repo / "web")))
        self.assertIn("error", self.call(command="invalid"))

    def test_only_the_exact_main_seed_is_accepted(self):
        (self.repo / "a.txt").write_text("Another edit\n")
        later = self.commit()
        self.assertIn("error", self.call())
        self.git("branch", "other", later)
        self.git("symbolic-ref", "refs/heads/main", "refs/heads/other")
        self.assertIn("error", self.call(base=later))

    def test_refuses_extra_and_nonregular_base_files(self):
        extra = self.repo / "extra.txt"
        extra.write_text("Not selected")
        self.assertIn("error", self.call(base=self.commit()))
        extra.unlink()
        path = self.repo / "a.txt"
        path.chmod(0o755)
        self.assertIn("error", self.call(base=self.commit()))
        path.unlink()
        path.symlink_to("web/guide.md")
        self.assertIn("error", self.call(base=self.commit()))
        path.unlink()
        path.write_bytes(b"not text\x00")
        self.assertIn("error", self.call(base=self.commit()))

    def test_incoming_and_task_edits_on_different_lines(self):
        files = {"a.txt": "Carried é\n", "web/guide.md": "One\nTwo\nTask line\n"}
        incoming = {**self.original, "web/guide.md": "Source line\nTwo\nThree\n"}
        expected = {**files, "web/guide.md": "Source line\nTwo\nTask line\n"}
        result = self.call(files=files, incoming=incoming, original=self.original)
        self.assertEqual(result.get("merged"), expected, result)
        self.assertEqual(result["files"], ["web/guide.md"])
        self.assertEqual(result["patchFiles"], ["a.txt", "web/guide.md"])
        self.assertIn("-One\n+Source line\n", result["diff"])
        self.assertNotIn("Task line", result["diff"])
        self.assertNotIn("Carried", result["diff"])
        self.assertIn("--- a/a.txt\n+++ b/a.txt\n", result["patch"])
        self.assertIn("-Old\n+Carried é\n", result["patch"])
        self.assertIn(" Source line\n Two\n-Three\n+Task line\n", result["patch"])
        self.assertNotIn(str(self.root), result["patch"])
        self.assertEqual(result, self.call(files=files, incoming=incoming))
        # The exact approved residual patch applies on the incoming copy.
        target = self.root / "apply"
        (target / "web").mkdir(parents=True)
        for name, body in incoming.items():
            (target / name).write_text(body)
        subprocess.run(
            ["git", "apply", "--no-index", "-"],
            input=result["patch"],
            text=True,
            cwd=target,
            timeout=10,
            env=ENV,
            check=True,
        )
        for name, body in expected.items():
            self.assertEqual((target / name).read_bytes(), body.encode())

    def test_identical_upstream_edit_never_duplicates(self):
        files = {**self.original, "web/guide.md": "Added\nOne\nTwo\nThree\n"}
        for incoming in (
            files,
            {**files, "web/guide.md": "Added\nOne\nTwo\nUpstream\n"},
        ):
            result = self.call(files=files, incoming=incoming)
            self.assertEqual(result.get("merged"), incoming, result)
            self.assertEqual(result["patch"], "")
            self.assertEqual(result["patchFiles"], [])
            self.assertNotIn("<<<<<<<", result["diff"])

    def test_conflicts_name_the_path_without_returning_partial_work(self):
        result = self.call(
            files={"a.txt": "Updated\n", "web/guide.md": "Task edit\nTwo\nThree\n"},
            incoming={**self.original, "web/guide.md": "Upstream change\nTwo\nThree\n"},
        )
        self.assertEqual(set(result), {"error"})
        self.assertIn("conflict", result["error"].lower())
        self.assertIn("web/guide.md", result["error"])
        self.assertNotIn("Task edit", result["error"])
        self.assertNotIn("Upstream change", result["error"])

    def test_matches_optional_original_by_content_and_path(self):
        for original in (
            None,
            {},
            {"a.txt": "Old\n"},
            {**self.original, "extra.txt": ""},
            {**self.original, "a.txt": "Old "},
            {**self.original, "a.txt": "old\n"},
        ):
            self.assertIn("error", self.call(original=original))
        original = dict(reversed(self.original.items()))
        self.assertEqual(self.call(), self.call(original=original))

    def test_merged_total_and_diff_limits(self):
        files = {**self.original, "a.txt": "A" * 70000}
        incoming = {**self.original, "web/guide.md": "B" * 70000}
        self.assertIn("error", self.call(files=files, incoming=incoming))
        (self.repo / "a.txt").write_text("\n" * 128000)
        new = self.commit()
        old = {**self.original, "a.txt": "\n" * 128000}
        replacement = {**self.original, "a.txt": "B\n" * 64000}
        self.assertIn("error", self.call(base=new, files=old, incoming=replacement))
        self.assertIn("error", self.call(base=new, files=replacement, incoming=old))

    def test_all_conflicts_are_reported_in_path_order(self):
        result = self.call(
            files={"a.txt": "Task\n", "web/guide.md": "Task\nTwo\nThree\n"},
            incoming={"a.txt": "Incoming\n", "web/guide.md": "Incoming\nTwo\nThree\n"},
        )
        self.assertEqual(set(result), {"error"})
        self.assertIn("a.txt, web/guide.md", result["error"])
        self.assertNotIn("Incoming", result["error"])
        self.assertNotIn("Task", result["error"])

    def test_never_reuses_an_existing_staging_directory(self):
        busy = self.root / "busy"
        (busy / "rebase").mkdir(parents=True)
        (busy / "rebase" / "prior.txt").write_text("Do not remove")
        self.assertIn("error", self.call(parent=str(busy)))
        link = self.root / "link"
        link.symlink_to(self.parent, target_is_directory=True)
        self.assertIn("error", self.call(parent=str(link)))

    def fork(self):
        self.git("switch", "-qc", "review")
        files = {**self.original, "web/guide.md": "One\nTwo\nInherited\n"}
        (self.repo / "web/guide.md").write_text(files["web/guide.md"])
        return {
            "base": self.commit(),
            "files": files,
            "original": self.original,
            "forked": True,
        }

    def test_reviewed_fork_carries_inherited_and_new_edits_from_the_seed(self):
        fork = self.fork()
        self.git("update-ref", "refs/relay/reviews/4/8", fork["base"])
        fork["files"]["a.txt"] = "New task edit\n"
        incoming = {**self.original, "web/guide.md": "Current\nTwo\nThree\n"}
        result = self.call(**fork, incoming=incoming)
        self.assertEqual(
            result.get("merged"),
            {
                "a.txt": "New task edit\n",
                "web/guide.md": "Current\nTwo\nInherited\n",
            },
            result,
        )
        self.assertNotIn("Inherited", result["diff"])
        self.assertIn("-Three\n+Inherited\n", result["patch"])
        self.assertEqual(result["patchFiles"], ["a.txt", "web/guide.md"])
        incoming["web/guide.md"] = "One\nTwo\nAlready changed\n"
        self.assertIn("web/guide.md", self.call(**fork, incoming=incoming)["error"])

    def test_fork_requires_explicit_consent_original_and_direct_review_ref(self):
        fork = self.fork()
        self.assertIn("error", self.call(**fork))
        for suffix in ("1", "7/2/3", "t/2", "0/2", "2/0", "01/2", "2/01"):
            self.git("update-ref", "refs/relay/reviews/" + suffix, fork["base"])
            self.assertIn("error", self.call(**fork))
        self.git("symbolic-ref", "refs/relay/reviews/8/1", "refs/heads/review")
        self.assertIn("error", self.call(**fork))
        tag = "tagged"
        self.git("tag", "-a", "-m", "tag", tag, fork["base"])
        self.git("update-ref", "refs/relay/reviews/8/2", self.git("rev-parse", tag))
        self.assertIn("error", self.call(**fork))
        self.git("update-ref", "refs/relay/reviews/8/3", fork["base"])
        self.assertNotIn("error", self.call(**fork))
        for field in ("forked", "original"):
            self.assertIn(
                "error", self.call(**{k: v for k, v in fork.items() if k != field})
            )
        self.assertIn("error", self.call(**{**fork, "forked": False}))
        self.assertIn("error", self.call(**{**fork, "original": fork["files"]}))

    def test_review_ref_alone_cannot_authorize_unrelated_or_changed_trees(self):
        fork = self.fork()
        guide = self.repo / "web/guide.md"
        guide.chmod(0o755)
        fork["base"] = self.commit()
        self.git("update-ref", "refs/relay/reviews/9/1", fork["base"])
        self.assertIn("error", self.call(**fork))
        guide.chmod(0o644)
        (self.repo / "extra.txt").write_text("Not selected\n")
        fork["base"] = self.commit()
        self.git("update-ref", "refs/relay/reviews/9/2", fork["base"])
        self.assertIn("error", self.call(**fork))
        self.git("switch", "-q", "--orphan", "unrelated")
        (self.repo / "web").mkdir()
        for name, text in fork["files"].items():
            (self.repo / name).write_text(text)
        fork["base"] = self.commit()
        self.git("update-ref", "refs/relay/reviews/9/3", fork["base"])
        self.assertIn("error", self.call(**fork))
