"""Test the one-shot integration socket helper with disposable Git checkouts."""

import json
import os
import shlex
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

APP = Path(os.getenv("RELAY_NATIVE_DIR", Path(__file__).resolve().parent / "build"))
ENV = {
    "PATH": os.environ["PATH"],
    "LANG": "C.UTF-8",
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_CONFIG_NOSYSTEM": "1",
}
NAME = "Local Author"
EMAIL = "author@example.test"


def git(repo, *args, data=None):
    return subprocess.run(
        ["git", "-C", repo, *args],
        input=data,
        text=True,
        capture_output=True,
        check=True,
        env=ENV,
        timeout=10,
    ).stdout


class Landing(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.repo = self.root / "checkout"
        self.repo.mkdir()
        self.args = ["master"]
        self.config = self.root / "identity"
        self.config.write_text(f"[user]\n name = {NAME}\n email = {EMAIL}\n")
        self.env = {**ENV, "RELAY_GIT_CONFIG": str(self.config)}
        self.base = {"README.md": "# Intro\n", "peek/README.md": "# Details\n"}
        self.updated = {"README.md": "# Better intro\n", "peek/README.md": "# Café\n"}
        self.seed()

    def seed(self):
        git(self.repo, "init", "-q", "-b", self.args[0])
        for name, text in self.base.items():
            path = self.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        git(self.repo, "add", "--all")
        self.commit("Initial")
        self.old = git(self.repo, "rev-parse", "HEAD").strip()

        # Simulate a different repository containing an approved edit.
        scratch = self.root / self.repo.name.replace("checkout", "review")
        git(self.root, "clone", "--no-local", self.repo, scratch)
        for name, text in self.updated.items():
            (scratch / name).write_text(text)
        git(scratch, "add", "--all")
        before = {p: git(scratch, "rev-parse", f"HEAD:{p}").strip() for p in self.base}
        after = {p: git(scratch, "rev-parse", f":{p}").strip() for p in self.base}
        self.review = {
            "op": "preview",
            "id": 7,
            "project": self.args[1] if len(self.args) > 1 else "Relay docs",
            "source": self.old,
            "commit": "a" * 40,
            "head": "",
            "branch": "",
            "identity": "",
            "before": before,
            "after": after,
            "diff": git(scratch, "diff", "--cached"),
        }

    def commit(self, message):
        git(
            self.repo,
            "-c",
            f"user.name={NAME}",
            "-c",
            f"user.email={EMAIL}",
            "commit",
            "-q",
            "-m",
            message,
        )

    def call(self, **fields):
        data = {**self.review, **fields}
        child = subprocess.run(
            [APP / "relay-land", self.repo, *self.args],
            cwd=self.root,
            umask=0o077,
            input=json.dumps(data, ensure_ascii=False) + "\n",
            env=self.env,
            check=True,
            capture_output=True,
            text=True,
            timeout=12,
        )
        self.assertEqual(child.stderr, "")
        return json.loads(child.stdout)

    def preview(self):
        reply = self.call()
        self.assertEqual(reply.get("status"), "ready", reply)
        self.assertEqual(reply["identity"], f"{NAME} <{EMAIL}>")
        return {k: v for k, v in reply.items() if k != "status"}

    def apply(self, preview):
        reply = self.call(op="apply", **preview)
        self.assertEqual(reply.get("status"), "integrated", reply)
        return reply

    def snapshot(self):
        return {
            p.relative_to(self.repo): (p.stat().st_mtime_ns, p.read_bytes())
            for p in self.repo.rglob("*")
            if p.is_file()
        }

    def selected_project(self):
        self.args = ["master", "Sample", *self.base]
        self.review = {
            "op": "snapshot",
            "project": "Sample",
            "source": self.old,
            "files": list(reversed(self.base)),
            "head": "",
        }
        return self.advance(self.updated)

    def advance(self, files):
        for name, text in files.items():
            (self.repo / name).write_text(text)
        git(self.repo, "add", "--all")
        self.commit("Committed changes")
        return git(self.repo, "rev-parse", "HEAD").strip()

    def test_status_reads_only_the_mapped_branch_without_exporting_blobs(self):
        head = self.selected_project()
        binary = shlex.quote(shutil.which("git"))
        shim = self.root / "git"
        shim.write_text(
            "#!/bin/sh\n"
            "for arg do\n"
            '  case "$arg" in config|check-ref-format|for-each-ref) '
            f'exec {binary} "$@";; esac\n'
            "done\n"
            "exit 1\n"
        )
        shim.chmod(0o755)
        self.env["PATH"] = str(self.root) + os.pathsep + ENV["PATH"]
        before = self.snapshot()
        expected = {
            "branch": "master",
            "head": head,
            "files": {},
            "before": {},
            "diff": "",
        }
        self.assertEqual(self.call(op="status"), expected)
        self.assertEqual(self.call(op="status", source="c" * 40), expected)
        self.assertIn("error", self.call(op="status", head=head))
        self.assertIn("error", self.call(op="status", source="HEAD"))
        self.assertIn("error", self.call(op="status", files=["README.md"]))
        self.assertIn("error", self.call(op="status", project="Another"))
        self.assertIn("error", self.call(op="snapshot"))
        self.assertEqual(self.snapshot(), before)

    def test_snapshot_exports_only_mapped_commits_while_checkout_is_busy(self):
        self.selected_project()
        head = self.advance({"private.txt": "Other committed text\n"})
        patch = git(self.repo, "diff", "--full-index", self.old, head, "--", *self.base)
        git(self.repo, "switch", "-c", "other")
        self.advance({"README.md": "On another branch\n"})
        (self.repo / "peek/README.md").write_text("Staged\n")
        (self.repo / ".gitattributes").write_text("* -diff\n")
        git(self.repo, "add", "--all")
        (self.repo / "peek/README.md").write_text("Unstaged\n")
        (self.repo / "notes").write_text("Untracked\n")
        (self.repo / ".git/index.lock").touch()
        del self.env["RELAY_GIT_CONFIG"]
        expected = {
            "branch": "master",
            "head": head,
            "before": self.base,
            "files": self.updated,
            "diff": patch,
        }
        before = self.snapshot()
        self.assertEqual(self.call(), expected)
        self.assertEqual(self.call(head=head), expected)
        self.assertEqual(
            self.call(source=head),
            {**expected, "before": {}, "files": {}, "diff": ""},
        )
        self.assertEqual(self.snapshot(), before)
        # A snapshot must not even require a readable live index.
        (self.repo / ".git/index").write_bytes(b"not an index")
        self.assertEqual(self.call(), expected)

    def test_snapshot_requires_exact_external_mapping(self):
        self.selected_project()
        before = self.snapshot()
        for fields in [
            {"project": "Another"},
            {"op": "apply"},
            {"head": "master"},
            {"source": "HEAD"},
            {"files": ["README.md"]},
            {"files": ["README.md", "README.md"]},
            {"files": [*self.base, "other.txt"]},
            {"files": ["README.md", ".git/config"]},
            {"branch": "other"},
        ]:
            with self.subTest(fields=fields):
                self.assertIn("error", self.call(**fields))
        for path in (
            "peek",
            "peek/",
            "../README.md",
            ".git/config",
            "peek/*",
            "README.md",
        ):
            self.args[-1] = path
            self.assertIn("error", self.call(files=["README.md", path]))
        self.args = ["master"]
        self.assertIn("error", self.call())
        self.assertEqual(self.snapshot(), before)

    def test_snapshot_rechecks_ancestry_and_expected_head(self):
        head = self.selected_project()
        new = self.advance({"README.md": "More work\n"})
        self.assertIn("moved", self.call(head=head)["error"])
        self.assertEqual(self.call(head=new)["head"], new)
        git(self.repo, "branch", "topic/child", head)
        self.args[0] = "topic"
        self.assertIn("error", self.call())
        self.args[0] = "master"
        git(self.repo, "switch", "--orphan", "unrelated")
        other = self.advance({"README.md": "Unrelated history\n"})
        tree = git(self.repo, "rev-parse", f"{head}^{{tree}}").strip()
        for source in (other, tree, "c" * 40):
            self.assertIn("error", self.call(source=source))

    def test_snapshot_refuses_branch_movement_during_export(self):
        head = self.selected_project()
        git(self.repo, "switch", "-c", "later")
        new = self.advance({"README.md": "Later changes\n"})
        # Advance master once inside diff-tree, between the two tip reads.
        binary = shlex.quote(shutil.which("git"))
        repo = shlex.quote(str(self.repo))
        shim = self.root / "git"
        shim.write_text(
            "#!/bin/sh\n"
            "for arg do\n"
            '  if [ "$arg" = diff-tree ]; then\n'
            f"    {binary} -C {repo} update-ref refs/heads/master {new} {head} || exit 1\n"
            "  fi\n"
            "done\n"
            f'exec {binary} "$@"\n'
        )
        shim.chmod(0o755)
        self.env["PATH"] = str(self.root) + os.pathsep + ENV["PATH"]
        self.assertIn("moved", self.call(head=head)["error"])
        self.assertEqual(git(self.repo, "rev-parse", "master").strip(), new)

    def test_snapshot_refuses_unsafe_tree_entries_and_non_text(self):
        self.selected_project()
        path = self.repo / "README.md"
        path.chmod(0o755)
        git(self.repo, "add", "--all")
        self.commit("Executable")
        executable = git(self.repo, "rev-parse", "HEAD").strip()
        self.assertIn("error", self.call())
        path.unlink()
        path.symlink_to("peek/README.md")
        git(self.repo, "add", "--all")
        self.commit("Link")
        self.assertIn("error", self.call())
        path.unlink()
        git(self.repo, "add", "--all")
        self.commit("Deletion")
        self.assertIn("error", self.call())
        for data in (b"\xff", b"text\x00more"):
            path.write_bytes(data)
            git(self.repo, "add", "--all")
            self.commit("Invalid text")
            self.assertIn("UTF-8", self.call()["error"])
        self.advance(self.base)
        self.assertIn("error", self.call(source=executable))

    def test_snapshot_bounds_each_revision_patch_and_encoded_response(self):
        self.selected_project()
        count = 131072 - len(self.updated["peek/README.md"].encode())
        old = self.advance({"README.md": "\n" * (count + 1)})
        self.assertIn("128 KiB", self.call()["error"])
        lines = self.advance({"README.md": "\n" * count})
        self.assertIn("128 KiB", self.call(source=old)["error"])
        self.assertEqual(self.call()["head"], lines)
        self.advance({"README.md": "x\n" * (count // 2)})
        self.assertIn("patch limit", self.call(source=lines)["error"])
        self.advance({"README.md": "\x01" * 100000})
        self.assertIn("response limit", self.call()["error"])

    def test_preview_is_read_only_and_apply_is_bound_to_real_parent(self):
        # Make a fresh index refresh tempting to git status.
        # Move across seconds even on filesystems with coarse timestamps.
        path = self.repo / "README.md"
        then = path.stat().st_mtime_ns - 60_000_000_000
        os.utime(path, ns=(then, then))
        (self.repo / "README.md").chmod(0o644)
        before = self.snapshot()
        preview = self.preview()
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(preview["head"], self.old)
        reply = self.apply(preview)
        head = git(self.repo, "rev-parse", "HEAD").strip()
        self.assertEqual(head, reply["landed"])
        self.assertEqual((self.repo / "README.md").stat().st_mode & 0o777, 0o644)
        self.assertEqual(git(self.repo, "rev-parse", "HEAD^").strip(), self.old)
        self.assertEqual(git(self.repo, "status", "--porcelain"), "")
        for path, text in self.updated.items():
            self.assertEqual((self.repo / path).read_text(), text)
        for who in ("%an <%ae>", "%cn <%ce>"):
            self.assertEqual(
                git(self.repo, "show", "-s", f"--format={who}").strip(),
                preview["identity"],
            )
        self.assertEqual(self.call(), reply)
        self.assertEqual(self.apply(preview), reply)
        self.assertEqual(git(self.repo, "rev-parse", "HEAD").strip(), head)

    def test_allows_normalized_text_and_refuses_newline_conversion(self):
        attrs = self.repo / ".git/info/attributes"
        attrs.write_text("* text=auto eol=crlf\n")
        self.assertIn("error", self.call())
        attrs.write_text("* text=auto eol=lf\n")
        self.apply(self.preview())
        for name, expected in self.updated.items():
            self.assertEqual((self.repo / name).read_bytes(), expected.encode())

    def test_normalized_files_keep_reviewed_bytes_with_core_eol_override(self):
        git(self.repo, "config", "core.eol", "crlf")
        (self.repo / ".git/info/attributes").write_text("* text=auto\n")
        self.apply(self.preview())
        for name, expected in self.updated.items():
            self.assertEqual((self.repo / name).read_bytes(), expected.encode())

    def test_refuses_changed_head_and_replays_nonintersecting_history(self):
        old = self.preview()
        (self.repo / "other.txt").write_text("unrelated")
        git(self.repo, "add", "other.txt")
        self.commit("Extra")
        parent = git(self.repo, "rev-parse", "HEAD").strip()
        self.assertIn("error", self.call(op="apply", **old))
        self.assertEqual(git(self.repo, "rev-parse", "HEAD").strip(), parent)
        fresh = self.preview()
        self.assertEqual(fresh["head"], parent)
        applied = self.apply(fresh)
        self.assertEqual(git(self.repo, "rev-parse", "HEAD^").strip(), parent)
        self.assertEqual((self.repo / "other.txt").read_text(), "unrelated")
        (self.repo / "other.txt").write_text("later edit")
        git(self.repo, "add", "other.txt")
        self.commit("Later")
        self.assertEqual(self.call()["landed"], applied["landed"])
        # A receipt pointing to unrelated changes cannot authorize a retry.
        git(
            self.repo,
            "update-ref",
            "refs/relay/integrations/" + self.review["commit"],
            "HEAD",
        )
        self.assertIn("error", self.call())

    def test_checkout_and_actor_rechecked(self):
        preview = self.preview()
        self.assertIn("error", self.call(op="apply", **{**preview, "branch": "other"}))
        self.assertIn(
            "error", self.call(op="apply", **{**preview, "identity": "Changed"})
        )
        self.config.write_text("[user]\n name = New\n email = new@example.test\n")
        self.assertIn("error", self.call(op="apply", **preview))
        git(self.repo, "switch", "-c", "side")
        self.assertIn("error", self.call())
        git(self.repo, "switch", "--detach")
        self.assertIn("error", self.call())

    def test_refuses_untracked_staged_conflicted_or_locally_changed_files(self):
        preview = self.preview()

        def reject():
            self.assertIn("error", self.call())
            self.assertIn("error", self.call(op="apply", **preview))
            self.assertEqual(git(self.repo, "rev-parse", "HEAD").strip(), self.old)

        for path in (
            self.repo / "draft.txt",
            self.repo / ".git/MERGE_HEAD",
            self.repo / ".git/index.lock",
        ):
            path.write_text("unfinished")
            reject()
            self.assertEqual(path.read_text(), "unfinished")
            path.unlink()
        edited = self.repo / "peek/README.md"
        edited.write_text("my edits")
        reject()
        git(self.repo, "add", "peek/README.md")
        reject()
        self.assertEqual(edited.read_text(), "my edits")
        self.assertEqual(git(self.repo, "show", ":peek/README.md"), "my edits")

    def test_refuses_tampered_patches_and_missing_inputs(self):
        for changes in [
            {"diff": self.review["diff"].replace("Café", "Tea")},
            {"diff": self.review["diff"].split("diff --git a/peek/")[0]},
            {"source": "c" * 40},
            {"before": {"README.md": self.review["before"]["README.md"]}},
            {"after": {**self.review["after"], "other": "d" * 40}},
            {"after": {**self.review["after"], "README.md": "b" * 40}},
            {"project": "Other"},
            {"op": "apply"},
            {"id": 0},
            {"repo": str(self.root)},
            {"branch": "master"},
        ]:
            with self.subTest(fields=list(changes)):
                original = self.snapshot()
                self.assertIn("error", self.call(**changes))
                self.assertEqual(self.snapshot(), original)

    def test_refuses_new_input_even_when_patch_context_still_matches(self):
        doc = self.repo / "README.md"
        doc.write_text(doc.read_text() + "\nAdded by someone else.\n")
        git(self.repo, "add", "README.md")
        self.commit("Updated input")
        self.assertIn("README.md", self.call()["error"])

    def test_hooks_and_local_clean_filters_are_never_run(self):
        marker = self.root / "called"
        hook = self.repo / ".git/hooks/reference-transaction"
        hook.write_text(f"#!/bin/sh\ntouch {marker}\nexit 1\n")
        hook.chmod(0o755)
        git(self.repo, "config", "filter.test.clean", f"touch {marker}; cat")
        (self.repo / ".git/info/attributes").write_text("*.md filter=test\n")
        self.assertIn("error", self.call())
        self.assertFalse(marker.exists())
        (self.repo / ".git/info/attributes").unlink()
        git(self.repo, "config", "--remove-section", "filter.test")
        self.apply(self.preview())
        self.assertFalse(marker.exists())

    def test_selected_project_requires_explicit_admin_mapping(self):
        self.repo = self.root / "checkout-other"
        self.repo.mkdir()
        self.base = {"README.md": "Title\n", "web/Cargo.toml": "[package]\n"}
        self.updated = {"README.md": "New title\n"}
        self.args = ["dev", "Sample", "README.md", "web/Cargo.toml"]
        self.seed()
        self.assertIn("error", self.call(project="Another"))
        for path in ("../unexpected", ".git/config", "/tmp/outside", "README.md"):
            self.args[-1] = path
            self.assertIn("error", self.call())
        self.args[-1] = "web/Cargo.toml"
        preview = self.preview()
        self.assertEqual(preview["branch"], "dev")
        self.apply(preview)
        self.assertEqual((self.repo / "README.md").read_text(), "New title\n")

    def test_relay_code_checks_every_pinned_compiler_input(self):
        self.repo = self.root / "checkout-code"
        self.repo.mkdir()
        # The real manifest defines independent writable and build inputs.
        manifest = json.loads(
            subprocess.check_output([APP / "relay-verify", "manifest"], env=ENV)
        )
        self.base = {name: "before\n" for name in manifest["inputs"]}
        self.updated = {"docs.blood": "after\n"}
        self.seed()
        self.review["project"] = "Relay code"
        preview = self.preview()
        protected = {**self.review["after"], "package.blood": "b" * 40}
        self.assertIn("error", self.call(after=protected))
        path = self.repo / "tests.blood"
        path.write_text("updated test")
        git(self.repo, "add", path)
        self.commit("Update fixture")
        self.assertIn("tests.blood", self.call()["error"])
        self.assertIn("error", self.call(op="apply", **preview))

    def test_requires_explicit_identity(self):
        del self.env["RELAY_GIT_CONFIG"]
        self.assertIn("error", self.call())
