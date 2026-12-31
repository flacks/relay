"""Exercise the editor against a temporary checkout and local bare remote."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import board_fixture as board
from testsupport import host, library_git
from testsupport.git_project import git

SKILL = "testing/time"
GUIDE = "SKILL.md"
REF = "references/learned/clock.md"
DOC = "---\nname: time\ndescription: Check time.\n---\n# Calendar\n"
EDIT = DOC + "Use a fixed clock.\n"


class Editor(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.repo = root / "skills"
        self.origin = root / "origin.git"
        git(root, "init", "-q", "-b", "main", "--object-format=sha1", "skills")
        self.git("config", "user.name", "Test Editor")
        self.git("config", "user.email", "editor@example.test")
        self.doc = self.repo / SKILL / GUIDE
        self.ref = self.repo / SKILL / REF
        self.ref.parent.mkdir(parents=True)
        self.doc.write_text(DOC)
        self.ref.write_text("Initial notes\n")
        (self.repo / SKILL / "other.md").write_text("Unlisted\n")
        self.git("add", ".")
        self.git("commit", "-qm", "Initial")
        self.base = self.git("rev-parse", "HEAD")
        self.target = {"revision": self.base, "id": SKILL, "path": GUIDE}

    def git(self, *args):
        return git(self.repo, *args).strip()

    def request(self, action, **data):
        return library_git.request(self.repo, action, data)

    def review(self, **changes):
        edit = {**self.target, "text": EDIT, **changes}
        preview = self.request("preview", **edit)
        self.assertEqual(preview["revision"], edit["revision"])
        return {**edit, "token": preview["token"]}

    def test_exact_local_commit_and_restore(self):
        self.doc.chmod(0o640)
        self.git("clone", "--bare", ".", str(self.origin))
        self.git("remote", "add", "origin", str(self.origin))
        self.git("fetch", "origin")
        self.git("branch", "--set-upstream-to=origin/main")
        preview = self.request("preview", **self.target, text=EDIT)
        self.assertIn("+Use a fixed clock.", preview["diff"])
        self.assertEqual(self.git("status", "--porcelain"), "")
        self.assertEqual(self.git("rev-parse", "HEAD"), self.base)
        result = self.request(
            "commit", **self.target, text=EDIT, token=preview["token"]
        )
        head = self.git("rev-parse", "main")
        self.assertEqual(self.git("rev-parse", "main^"), self.base)
        self.assertEqual(result["revision"], head)
        self.assertEqual(self.request("snapshot"), result)
        self.assertEqual(self.git("diff", "--name-only", self.base), f"{SKILL}/{GUIDE}")
        self.assertEqual(self.doc.read_text(), EDIT)
        self.assertEqual(self.doc.stat().st_mode & 0o777, 0o640)
        self.assertEqual(self.git("status", "--porcelain"), "")
        for fmt in ("%an <%ae>", "%cn <%ce>"):
            self.assertEqual(
                self.git("log", "-1", "--format=" + fmt),
                "Test Editor <editor@example.test>",
            )
        target = {**self.target, "revision": head}
        versions = self.request("history", **target)["versions"]
        self.assertEqual([v["commit"] for v in versions], [head, self.base])
        old = self.request("version", **target, commit=self.base)
        self.assertEqual(old["text"], DOC)
        self.request("commit", **self.review(**target, text=old["text"]))
        self.assertEqual(self.git("rev-parse", "main^"), head)
        self.assertEqual(self.git("diff", self.base, "main"), "")
        self.assertEqual(self.doc.read_text(), DOC)
        self.assertEqual(self.doc.stat().st_mode & 0o777, 0o640)
        self.assertEqual(git(self.origin, "rev-parse", "main").strip(), self.base)

    def test_review_is_specific_to_file_text_and_revision(self):
        edit = self.review()
        for change in ({"path": REF}, {"text": EDIT + "More\n"}, {"token": ""}):
            with self.assertRaises(ValueError):
                self.request("commit", **{**edit, **change})
        text = "Check rollover → midnight.\n"
        current = self.request("commit", **self.review(path=REF, text=text))
        for rev in (self.base, current["revision"]):
            with self.assertRaises(ValueError):
                self.request("commit", **{**edit, "revision": rev})
        self.assertEqual(self.doc.read_text(), DOC)
        self.assertEqual(self.ref.read_text(), text)
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_protected_metadata_and_scope(self):
        for change in (
            {"text": DOC},
            {"text": DOC + "\0"},
            {"text": DOC.replace("Check time", "Changed")},
            {"text": "# No header\n"},
            {"path": "other.md"},
            {"path": "references/new.md"},
            {"path": "references/../SKILL.md"},
        ):
            with self.assertRaises(ValueError):
                self.review(**change)

    def test_preserve_user_changes_and_require_main(self):
        edit = self.review()
        self.git("switch", "-qc", "other")
        with self.assertRaises(ValueError):
            self.request("commit", **edit)
        self.git("switch", "-q", "main")
        self.doc.write_text("Draft\n")
        with self.assertRaises(ValueError):
            self.request("commit", **edit)
        self.assertEqual(self.doc.read_text(), "Draft\n")
        self.doc.write_text(DOC)
        self.ref.write_text("Staged\n")
        with self.assertRaises(ValueError):
            self.request("commit", **edit)
        self.git("add", ".")
        with self.assertRaises(ValueError):
            self.request("commit", **edit)
        self.assertEqual(self.git("show", f":{SKILL}/{REF}"), "Staged")
        self.assertEqual(self.doc.read_text(), DOC)
        self.assertEqual(self.git("rev-parse", "main"), self.base)

    def test_host_requires_preview_and_refreshes_after_external_commit(self):
        def editor(action, data):
            return library_git.request(self.repo, action, data)

        def api(action, data):
            return host.library_request("/api/library/" + action, data)

        with patch.multiple(
            host, LIBRARY_EDITOR=editor, LIBRARY=None, LIBRARY_REVIEWS={}
        ):
            self.assertTrue(host.read("/api/library")["editable"])
            edit = {**self.target, "text": EDIT}
            with self.assertRaises(ValueError):
                api("commit", self.review())
            token = api("preview", edit)["token"]
            with self.assertRaises(ValueError):
                api("commit", {**edit, "text": EDIT + "Oops", "token": token})
            with self.assertRaises(ValueError):
                api("commit", {**edit, "token": token})
            self.assertEqual(self.git("rev-parse", "main"), self.base)
            new = api("commit", {**edit, "token": api("preview", edit)["token"]})
            self.assertEqual(
                api("read", {**self.target, "revision": new["revision"]})["text"], EDIT
            )
            self.ref.write_text("Edited locally.\n")
            self.git("commit", "-am", "Outside")
            self.assertEqual(
                host.read("/api/library")["revision"], self.git("rev-parse", "main")
            )
            history = board.cli_request(["library", "history", SKILL])
            self.assertEqual(history["versions"][0]["commit"], new["revision"])
