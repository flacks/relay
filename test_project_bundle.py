"""Exercise the offline project boundary with disposable repositories."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import project_bundle as bundle
from git_project import git

PROFILE = "subq-routing"
PROJECT = "SubQ Proxy"
FILES = {
    "policy/package.blood": "package demo\n",
    "policy/routing.blood": "// Confidential 🍎\n",
}


class ProjectBundle(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.root / "export.json"
        self.data = {
            "project": PROJECT,
            "revision": "b" * 40,
            "profile": PROFILE,
            "files": FILES,
        }

    def repo(self):
        repo = self.root / "fixture"
        repo.mkdir()
        git(repo, "init", "-q", "--object-format=sha1")
        (repo / "policy").mkdir()
        for path, source in FILES.items():
            (repo / path).write_text(source)
        (repo / "policy/private.blood").write_text("Excluded")
        git(repo, "add", ".")
        git(repo, "commit", "-qm", "Base")
        self.data["revision"] = git(repo, "rev-parse", "HEAD").strip()
        return repo

    def test_exact_commit_and_profile(self):
        repo = self.repo()
        rev = self.data["revision"]
        file = repo / "policy/routing.blood"
        file.write_text("later")
        git(repo, "commit", "-qam", "Newer")
        git(repo, "replace", rev, "HEAD")
        file.write_text("uncommitted")
        self.assertEqual(bundle.export(repo, rev, PROJECT, PROFILE), self.data)
        self.assertEqual(file.read_text(), "uncommitted")
        for wrong in ["HEAD", rev[:12], git(repo, "rev-parse", "HEAD^{tree}").strip()]:
            with self.assertRaises(ValueError):
                bundle.export(repo, wrong, PROJECT, PROFILE)

    def test_refuses_wrong_inputs_at_export(self):
        repo = self.repo()
        file = repo / "policy/routing.blood"
        for body in [b"\xff", b"line\r\n", b"abc\0", b"x" * 13000, None, "link"]:
            file.unlink(missing_ok=True)
            if body == "link":
                file.symlink_to("private.blood")
            elif body is not None:
                file.write_bytes(body)
            git(repo, "add", "-A")
            git(repo, "commit", "-qm", "Invalid input")
            with self.assertRaises(ValueError):
                bundle.export(
                    repo, git(repo, "rev-parse", "HEAD").strip(), PROJECT, PROFILE
                )

    def test_load_exact_shape_and_byte_boundaries(self):
        files = {**FILES, "policy/routing.blood": "é" * 6493 + "x"}
        valid = {**self.data, "files": files}
        self.path.write_text(json.dumps(valid, ensure_ascii=False))
        self.assertEqual(bundle.load(self.path), valid)
        for value in [
            None,
            [],
            {**self.data, "repo": "path"},
            {**self.data, "revision": "A" * 40},
            {**self.data, "profile": "unknown"},
            {**self.data, "profile": []},
            *(
                {**self.data, "project": name}
                for name in [
                    1,
                    "x" * 49,
                    "../project",
                    "Ó",
                    "A/B",
                    " Hello",
                    "A  B",
                    "A\n",
                ]
            ),
            *(
                {**self.data, "files": fs}
                for fs in [
                    [],
                    {},
                    {**FILES, "../a": "body"},
                    *(
                        {**FILES, "policy/routing.blood": v}
                        for v in [1, "x\ry", "a\0", "x\u007f", "é" * 6494, "\ud800"]
                    ),
                ]
            ),
        ]:
            self.path.write_text(json.dumps(value, ensure_ascii=True))
            with self.assertRaises(ValueError):
                bundle.load(self.path)

    def test_reject_duplicate_keys_and_oversized_json(self):
        raw = json.dumps(self.data)
        for body in [
            raw.replace("{", '{"project":"other",', 1),
            raw.replace('"files": {', '"files": {"policy/package.blood":"other",'),
            raw + " " * 32768,
            "[" * 4000,
        ]:
            self.path.write_text(body)
            with self.assertRaises(ValueError):
                bundle.load(self.path)

    def test_named_scope_is_stable_and_only_covers_selected_paths(self):
        selection = {"docs/example.md": "abc", "src/file.go": "file"}
        paths = tuple(selection)
        scope = bundle.files_scope(selection)
        self.assertEqual(bundle.file_paths(reversed(paths)), paths)
        self.assertRegex(scope, r"^files-[0-9a-f]{16}$")
        self.assertEqual(scope, bundle.files_scope(reversed(paths)))
        self.assertNotEqual(scope, bundle.files_scope(paths[:1]))
        self.assertEqual(len(bundle.file_paths([f"x{i}.nix" for i in range(8)])), 8)
        for names in (
            (),
            None,
            [1],
            [*paths, paths[0]],
            ["a.md", "a.md/b.md"],
            [f"p{i}.ts" for i in range(9)],
        ):
            with self.subTest(names=names), self.assertRaises(ValueError):
                bundle.files_scope(names)

    def test_named_paths_checked_again_at_load(self):
        for name in (
            ".env",
            ".git/config.json",
            "src/.config/foo.toml",
            "../a.md",
            "x/../a.py",
            "x/./a.rs",
            "/src/main.go",
            "src//file.go",
            "-x.ts",
            "src/--help.py",
            "dir\\name.css",
            "a\nb.html",
            "src/*.py",
            "x[0].md",
            "x:23.go",
            "bin/proxy",
            "a.pem",
            "id_rsa.txt",
            "cloud/API_key.json",
            "App/credentials.TOML",
            "secrets/host.yaml",
            "token.json",
            "a" * 118 + ".js",
        ):
            with self.subTest(name=name):
                files = {name: "x"}
                self.path.write_text(
                    json.dumps({**self.data, "profile": "files", "files": files})
                )
                with self.assertRaises(ValueError):
                    bundle.load(self.path)
                with self.assertRaises(ValueError):
                    bundle.file_paths(files)

    def test_named_budget_includes_utf8_source_and_paths(self):
        name = "a" * 117 + ".js"
        body = "é" * 6440
        data = {**self.data, "profile": "files", "files": {name: body}}
        self.path.write_text(json.dumps(data, ensure_ascii=False))
        self.assertEqual(bundle.load(self.path), data)
        data["files"][name] += "x"
        self.path.write_text(json.dumps(data, ensure_ascii=False))
        with self.assertRaises(ValueError):
            bundle.load(self.path)

    def test_named_export_uses_only_selected_blobs(self):
        repo = self.repo()
        selected = "policy/routing.blood"
        (repo / selected).write_text("unsaved")
        rev = self.data["revision"]
        data = bundle.export(repo, rev, PROJECT, "files", [selected])
        self.assertEqual(
            data,
            {**self.data, "profile": "files", "files": {selected: FILES[selected]}},
        )
        for names in (["missing.md"], ["*.md"], []):
            with self.assertRaises(ValueError):
                bundle.export(repo, rev, PROJECT, "files", names)
        with self.assertRaises(ValueError):
            bundle.export(repo, rev, PROJECT, PROFILE, [selected])
        (repo / "link.md").symlink_to(selected)
        git(repo, "add", "link.md")
        git(repo, "commit", "-qm", "Symlink")
        with self.assertRaises(ValueError):
            bundle.export(
                repo,
                git(repo, "rev-parse", "HEAD").strip(),
                PROJECT,
                "files",
                ["link.md"],
            )

    def test_cli_private_output_and_no_overwrite(self):
        repo = self.repo()

        def invoke(*args, profile=PROFILE):
            return subprocess.run(
                [
                    sys.executable,
                    "-B",
                    Path(bundle.__file__),
                    "--repo",
                    repo,
                    "--project",
                    PROJECT,
                    "--profile",
                    profile,
                    "--revision",
                    self.data["revision"],
                    *args,
                ],
                capture_output=True,
                check=False,
                text=True,
                timeout=10,
            )

        preview = invoke("--dry-run")
        self.assertEqual(preview.returncode, 0, preview.stderr)
        self.assertIn(self.data["revision"], preview.stdout)
        self.assertNotIn("Confidential", preview.stderr + preview.stdout)
        self.assertEqual(list(self.root.iterdir()), [repo])
        self.assertNotEqual(invoke("--dry-run", "--output", self.path).returncode, 0)
        result = invoke("--output", self.path)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(bundle.load(self.path), self.data)
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        self.path.write_text("original")
        self.assertNotEqual(invoke("--output", self.path).returncode, 0)
        self.assertEqual(self.path.read_text(), "original")
        self.assertEqual(set(self.root.iterdir()), {repo, self.path})
        self.assertNotEqual(invoke("--dry-run", profile="files").returncode, 0)
        args = [arg for name in FILES for arg in ["--file", name]]
        self.assertNotEqual(invoke(*args, "--dry-run").returncode, 0)
        result = invoke(*args, "--output", self.root / "named", profile="files")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("Confidential", result.stdout)
        self.assertEqual(
            bundle.load(self.root / "named"), {**self.data, "profile": "files"}
        )
