"""Read-only skills and references from a disposable, private Git checkout."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import board_fixture as board
from testsupport import host, library, library_export
from testsupport.git_project import git

REV = "f" * 40
SKILL = "testing/time"
DOC = (
    "---\nname: time\ndescription: 'Check calendars\n  and offsets.'\n---\n# Calendar\n"
)
REF = "references/learned/offset.md"
BODY = "# Zone rules\n\nPreserve offsets.\n\n" + "ü" * 500 + " İstanbul spät\n"


def bundle(*extras):
    return {
        "revision": REV,
        "files": [
            {"path": f"{SKILL}/SKILL.md", "text": DOC},
            {"path": f"{SKILL}/{REF}", "text": BODY},
            *extras,
        ],
    }


class Library(unittest.TestCase):
    def setUp(self):
        self.lib = library.Library(bundle())

    def test_load_search_and_read(self):
        self.assertEqual(
            self.lib.catalog["skills"],
            [
                {
                    "category": "testing",
                    "id": SKILL,
                    "name": "time",
                    "description": "Check calendars and offsets.",
                    "references": [REF],
                }
            ],
        )
        self.assertNotIn("Preserve offsets", str(self.lib.catalog))
        self.assertEqual(self.lib.read(REV, SKILL, REF)["text"], BODY)
        self.assertEqual(self.lib.read(REV, SKILL)["text"], DOC)
        hits = self.lib.search(REV, "SPÄT", host.engine)
        self.assertEqual(hits["total"], 1)
        hit = hits["hits"][0]
        self.assertEqual((hit["path"], hit["line"]), (REF, 5))
        self.assertIn("spät", hit["snippet"])
        self.assertLess(len(hit["snippet"]), 300)
        self.assertEqual(
            self.lib.search(REV, "time", host.engine)["hits"][0]["path"], "SKILL.md"
        )
        self.assertEqual(self.lib.search(REV, "missing", host.engine)["hits"], [])

    def test_bound_results_and_rank_late_matches(self):
        docs = [
            {"path": f"{SKILL}/references/test-{i}.md", "text": "Prefer elapsed."}
            for i in range(140)
        ]
        lib = library.Library(
            bundle(*docs, {"path": f"{SKILL}/references/elapsed.md", "text": "# Guide"})
        )
        result = lib.search(REV, "elapsed", host.engine)
        self.assertEqual(result["total"], 141)
        self.assertEqual(len(result["hits"]), 40)
        self.assertEqual(result["hits"][0]["path"], "references/elapsed.md")

    def test_scope_and_version(self):
        for query in ("", "x" * 121, 1, "a\x00b"):
            with self.assertRaises(ValueError):
                self.lib.search(REV, query, host.engine)
        with self.assertRaises(ValueError):
            self.lib.search("e" * 40, "time", host.engine)
        for rev, skill, path in [
            ("a" * 40, SKILL, REF),
            (REV, "another/time", REF),
            (REV, SKILL, "../SKILL.md"),
            (REV, SKILL + "/references", "learned/offset.md"),
            (REV, SKILL, "scripts/build.sh"),
            (REV, SKILL, "/tmp/test"),
        ]:
            with self.assertRaises(ValueError):
                self.lib.read(rev, skill, path)
        for path in (
            "testing/other/references/a.md",
            f"{SKILL}/SKILL.md",
            f"{SKILL}/references/../a.md",
            f"{SKILL}/scripts/a.md",
            f"{SKILL}/.env",
            f"{SKILL}/references/a.sh",
        ):
            with self.assertRaises(ValueError):
                library.Library(bundle({"path": path, "text": "private"}))
        for text in ("\0", "\x1b]8;;bad", "a" * 300000):
            with self.assertRaises(ValueError):
                library.Library(
                    bundle({"path": f"{SKILL}/references/a.md", "text": text})
                )

    def test_board_and_worker_do_not_import_the_library(self):
        with (
            tempfile.TemporaryDirectory() as scratch,
            patch.object(host, "DB", Path(scratch) / "db"),
            patch.object(host, "LIBRARY", None),
            patch.object(host, "completion", side_effect=AssertionError),
        ):
            host.init(seed=True)
            before = host.read("/api/task/1")
            with self.assertRaises(ValueError):
                host.read("/api/library")
            with patch.object(host, "LIBRARY", self.lib):
                self.assertEqual(host.read("/api/library"), self.lib.catalog)
                self.assertEqual(
                    host.read("/api/settings")["library"], {"revision": REV, "count": 1}
                )
                self.assertEqual(host.read("/api/task/1"), before)
                with board.read() as c:
                    for table in ("lessons", "previews"):
                        self.assertEqual(
                            c.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 0
                        )

    def test_export_uses_reviewed_regular_docs_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            git(repo, "init", "-q", "--object-format=sha1")
            base = repo / SKILL
            (base / REF).parent.mkdir(parents=True)
            (base / "SKILL.md").write_text(DOC)
            (base / REF).write_text(BODY)
            (base / "other.md").write_text("NO")
            (base / "scripts").mkdir()
            (base / "scripts/run.sh").write_text("NO")
            git(repo, "add", ".")
            git(repo, "commit", "-qm", "Initial")
            rev = git(repo, "rev-parse", "HEAD").strip()
            (base / REF).write_text("DIRTY")
            data = library_export.export(repo, rev)
            self.assertEqual(data, {**bundle(), "revision": rev})
            out = repo / "bundle.json"
            library_export.write(data, out)
            self.assertEqual(out.stat().st_mode & 0o777, 0o600)
            self.assertEqual(json.loads(out.read_text()), data)
            self.assertEqual(library.load(out).read(rev, SKILL, REF)["text"], BODY)
            with self.assertRaises(FileExistsError):
                library_export.write(data, out)
            for target in ("HEAD", "f" * 39):
                with self.assertRaises(ValueError):
                    library_export.export(repo, target)
            (base / "references/link.md").symlink_to(base / "other.md")
            git(repo, "add", "testing")
            git(repo, "commit", "-qm", "Link")
            with self.assertRaises(ValueError):
                library_export.export(repo, git(repo, "rev-parse", "HEAD").strip())

    def test_name_variants_and_prioritize_guides(self):
        lib = library.Library(
            bundle(
                {
                    "path": "docs/fixed-clock/SKILL.md",
                    "text": "---\nname: fixed-clock\n---\n# Fixed clock\n",
                },
                {
                    "path": "docs/alpha/SKILL.md",
                    "text": "# Example\nA clock appears here.",
                },
            )
        )
        for value in ("fixed_clock", "fixed clock", "clock"):
            first = lib.search(REV, value, host.engine)["hits"][0]
            self.assertEqual(first["id"], "docs/fixed-clock")
            self.assertGreater(first["line"], 1)

    def test_parent_name_is_not_a_match_on_every_reference(self):
        lib = library.Library(
            bundle(
                {
                    "path": f"{SKILL}/references/new.md",
                    "text": "# Introduction\n\nLook at time.\n",
                }
            )
        )
        hits = lib.search(REV, "time", host.engine)["hits"]
        self.assertEqual(
            [(h["path"], h["line"]) for h in hits],
            [("SKILL.md", 6), ("references/new.md", 3)],
        )
        hits = lib.search(REV, "time offsets", host.engine)["hits"]
        self.assertEqual({h["path"]: h["line"] for h in hits}, {"SKILL.md": 4, REF: 3})
        self.assertEqual(
            lib.search(REV, f"{SKILL}/{REF}", host.engine)["hits"][0]["path"], REF
        )

    def test_casefold_expansion_preserves_original_snippet(self):
        lib = library.Library(
            bundle(
                {"path": f"{SKILL}/references/unicode.md", "text": "ß" * 155 + "Needle"}
            )
        )
        hit = lib.search(REV, "needle", host.engine)["hits"][0]
        self.assertIn("Needle", hit["snippet"])
