"""The source viewer has no access to a mutable checkout or to worker dispatch."""

import gzip
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import source_export
from testsupport import git_project, host


class Source(unittest.TestCase):
    def test_compressed_credential_is_bounded_after_expansion(self):
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "relay-source"
        data = {
            "name": "Relay",
            "files": [{"path": "a", "text": "x" * 1200}],
            "revision": "a" * 40,
            "routes": [],
            "history": [],
        }
        raw = json.dumps(data).encode()
        for content in [raw, gzip.compress(raw)]:
            path.write_bytes(content)
            self.assertEqual(host.load_source(path), data)
        path.write_bytes(gzip.compress(raw + b" " * source_export.LIMIT))
        with self.assertRaisesRegex(ValueError, "Oversized"):
            host.load_source(path)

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
            # Local replacement refs must not change either the tree or history.
            git("replace", base, "HEAD")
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
            with self.assertRaises(ValueError) as error:
                source_export.anchor(body, "match")
            self.assertNotIn("match", str(error.exception))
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

    def test_inventories(self):
        latest = source_export.FILES
        self.assertTrue(set(source_export.APPLICATION_FILES) <= set(latest))
        self.assertNotIn("host.py", latest)
        self.assertNotIn("web/providers.js", latest)
        self.assertEqual(len(set(latest)), len(latest))
        for path in [
            "web/source.js",
            "native/host/source.blood",
            "native/host/providers.blood",
            "native/bridge/main.blood",
            "native/bridge/sessions.blood",
            "test_codex_rpc.py",
            "native/bridge/matrix.blood",
            "native/http/main.blood",
            "native/git/checks.blood",
            "native/runner/build.blood",
            "native/runner/context.blood",
            "native/runner/fixtures.blood",
            "native/runner/isolation.blood",
            "native/runner/main.blood",
            "native/runner/navigation.blood",
            "native/runner/policy.blood",
            "native/runner/package.blood",
            "native/runner/process.blood",
            "native/runner/verify.blood",
            "test_runner.py",
            "native/git/export.blood",
            "native/git/registration.blood",
            "native/git/catalog.blood",
            "native/git/repository.blood",
            "test_catalog.py",
            "native/git/seed.blood",
            "native/git/history.blood",
            "native/git/scope.blood",
            "native/git/checkout.blood",
            "native/git/objects.blood",
            "native/git/process.blood",
            "native/git/cli/main.blood",
            "native/git/cli/package.blood",
            "test_checkout.py",
            "test_repository.py",
            "native/http/transport.blood",
            "test_http.py",
            "test_sessions.py",
            "native/skills/checkout.blood",
            "browser/providers.blood",
            "peek/view.blood",
            "peek/board.blood",
            "peek/detail.blood",
            "web/board_test.cjs",
            "web/detail_test.cjs",
            "native/main.blood",
            "native/board.blood",
            "native/web/main.blood",
            "native/web/commands.blood",
            "native/web/actions.blood",
            "test_commands.py",
            "native/web/routes.blood",
            "native/host/main.blood",
            "native/worker/recovery.blood",
            "native/worker/schema.blood",
            "native/worker/outbox.blood",
            "test_schema.py",
            "native/worker/launch.blood",
            "native/worker/storage.blood",
            "native/worker/detail.blood",
            "native/worker/packet.blood",
            "native/worker/citations.blood",
            "native/worker/continuity.blood",
            "native/worker/references.blood",
            "native/worker/passages.blood",
            "native/worker/learning.blood",
            "native/worker/lesson.blood",
            "native/worker/memory.blood",
            "native/worker/related.blood",
            "native/http/memory.blood",
            "test_memory.py",
            "web/learning_test.cjs",
            "peek/learning.blood",
            "native/worker/actions.blood",
            "native/worker/history.blood",
            "native/worker/scope.blood",
            "native/worker/activity.blood",
            "native/worker/snapshot.blood",
            "native/worker/drive.blood",
            "native/worker/completion.blood",
            "native/worker/demo.blood",
            "native/worker/suggestion.blood",
            "test_completion.py",
            "native/worker/grants.blood",
            "native/host/channel.blood",
            "test_worker_pipe.py",
        ]:
            self.assertIn(path, latest)
        self.assertNotIn("build/tools.json", latest)
        self.assertNotIn("cadence_check.py", latest)
        self.assertNotIn("reviews.py", latest)
        self.assertNotIn("continuity.py", latest)
        self.assertNotIn("subq_checks.py", latest)

    def test_private_preview(self):
        before = {
            "name": "Relay",
            "revision": "a" * 40,
            "files": [
                {"path": "host.py", "text": "private previous"},
                {"path": "source.blood", "text": "private unchanged"},
                {"path": "web/source.js", "text": "private removed"},
                {"path": "cadence_check.py", "text": "private retired"},
                {"path": "reviews.py", "text": "private reviews"},
                {"path": "continuity.py", "text": "private handoffs"},
            ],
        }
        now = {
            "name": "Relay",
            "revision": "b" * 40,
            "files": [
                {"path": "host.py", "text": "private new"},
                {"path": "source.blood", "text": "private unchanged"},
                {"path": "source_ask.py", "text": "private added"},
            ],
        }
        summary = source_export.preview(now, before)
        self.assertIn(before["revision"], summary)
        self.assertIn(now["revision"], summary)
        self.assertNotIn("private", summary)
        for row in [
            "changed host.py",
            "unchanged source.blood",
            "removed web/source.js",
            "removed cadence_check.py",
            "removed reviews.py",
            "removed continuity.py",
            "added source_ask.py",
        ]:
            self.assertIn(row, summary.splitlines())
        with self.assertRaises(ValueError):
            source_export.preview(now, {"name": "Other"})
        with self.assertRaises(ValueError):
            source_export.preview(now, {**before, "revision": 10**39})
        for path in ["host.py", "private/unlisted.py"]:
            row = {"path": path, "text": "private"}
            with self.assertRaises(ValueError):
                source_export.preview(now, {**before, "files": before["files"] + [row]})

    @unittest.skipUnless(
        (Path(__file__).parent / ".git").exists(), "Needs a Relay checkout"
    )
    def test_dry_run_and_export(self):
        script = Path(source_export.__file__)

        def invoke(*args):
            return subprocess.run(
                [sys.executable, "-B", script, *args],
                capture_output=True,
                check=False,
                text=True,
                timeout=20,
            )

        revision = git_project.git(script.parent, "rev-parse", "HEAD").strip()
        with tempfile.TemporaryDirectory() as tmp:
            bundle = Path(tmp) / "source.json"
            self.assertNotEqual(invoke("HEAD", "--dry-run").returncode, 0)
            self.assertNotEqual(invoke(revision, bundle, "--dry-run").returncode, 0)
            dry = invoke(revision, "--dry-run")
            self.assertEqual(dry.returncode, 0, dry.stderr)
            self.assertIn(revision, dry.stdout)
            self.assertIn("native/host/source.blood", dry.stdout.splitlines())
            self.assertEqual(list(Path(tmp).iterdir()), [])
            written = invoke(revision, bundle)
            self.assertEqual(written.returncode, 0, written.stderr)
            self.assertEqual(bundle.stat().st_mode & 0o777, 0o600)
            with patch.object(host, "SOURCE", host.load_source(bundle)):
                grant = host.choose_project(git_project.DOCS, "", revision)
                files = {
                    f["path"]: f["text"]
                    for f in host.SOURCE["files"]
                    if f["path"] in grant["files"]
                }
                self.assertTrue(
                    files, "Keep Relay docs available in the project picker"
                )
                checks = host.engine(
                    "docs", snapshots=[{"path": k, "text": v} for k, v in files.items()]
                )
                self.assertTrue(all(row["pass"] for row in checks), checks)
            original = bundle.read_bytes()
            self.assertEqual(json.loads(original)["revision"], revision)
            dry = invoke(revision, "--dry-run", "--previous", bundle)
            self.assertEqual(dry.returncode, 0, dry.stderr)
            self.assertIn("unchanged native/host/main.blood", dry.stdout.splitlines())
            self.assertNotIn("def ", dry.stdout)
            self.assertEqual(list(Path(tmp).iterdir()), [bundle])
            self.assertNotEqual(invoke(revision, bundle).returncode, 0)
            self.assertEqual(bundle.read_bytes(), original)
