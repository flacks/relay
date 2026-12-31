"""Project catalog compatibility on an isolated board."""

import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from testsupport import git_project, host

PIN = "a" * 40


def repository(project, scope, references):
    """Reproduce the version saved with pre-migration repository approvals."""
    ordered = dict(sorted(references.items()))
    raw = json.dumps(
        [project, PIN, scope, ordered], ensure_ascii=False, separators=(",", ":")
    )
    return {
        "version": hashlib.sha256(raw.encode()).hexdigest(),
        "files": list(ordered),
        "bytes": sum(len(text.encode()) for text in ordered.values()),
    }


class Catalog(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(host, "DB", self.root / "db"))
        self.enterContext(patch.object(host, "SOURCE", None))
        self.enterContext(patch.object(host, "PROJECT_BUNDLES", {}))
        self.enterContext(
            patch.dict(
                os.environ,
                RELAY_BUILD_TOOLS="",
                RELAY_CODEX_SOCKET="",
                RELAY_SUBQ_URL="",
                RELAY_STRATA="mock",
            )
        )
        host.init(recover=False)

    def test_reference_consent_binds_sorted_text_even_at_the_same_revision(self):
        name = "Handbook"
        refs = {
            "z.md": 'HIDDEN\t"quoted" \\ path\n🌕\n',
            "A.md": "Café\u2028桜\u2029\n",
        }
        bundle = {
            "project": name,
            "profile": "files",
            "revision": PIN,
            "files": {"manual.md": "EDIT TARGET\n"},
            "references": refs,
        }
        (self.root / "relay-project-manual").write_text(json.dumps(bundle))
        host.PROJECT_BUNDLES.update(host.load_projects(self.root))
        settings = host.read("/api/settings")
        self.assertNotIn("HIDDEN", str(settings))
        self.assertNotIn("EDIT TARGET", str(settings))
        scope = settings["registered"][0]["scopes"][0]
        expected = repository(name, scope["id"], refs)
        self.assertEqual(scope["repository"], expected)

        add = {"op": "add", "project": name, "text": "Review instructions"}
        plain = host.change(host.command(add.copy()))
        self.assertFalse(host.project_snapshot("inspect", plain["id"])["repository"])
        consent = host.command({**add, "confirmRepository": True})
        self.assertEqual(consent["repository"], expected["version"])
        installed = host.PROJECT_BUNDLES[name]
        installed["references"] = dict(sorted(refs.items()))
        card = host.change(consent)
        saved = host.project_snapshot("inspect", card["id"])
        self.assertEqual(json.loads(saved["repository"]), refs)
        exchange = host.worker_pipe.exchange
        frames = []

        def record(*args, **kwargs):
            reply = exchange(*args, **kwargs)
            frames.append(reply)
            return reply

        with patch.object(host.worker_pipe, "exchange", side_effect=record):
            detail = host.read(f"/api/task/{card['id']}")
        self.assertNotIn("HIDDEN", str(detail))
        self.assertNotIn("HIDDEN", str(frames))
        self.assertEqual(json.loads(frames[0]["repository"]), expected)

        # Same length and pin, different bytes. Do not reuse previous consent.
        installed["references"]["z.md"] = refs["z.md"].replace("🌕", "🌑")
        with self.assertRaises(ValueError):
            host.change(consent)
        fresh = host.command({**add, "confirmRepository": True})
        self.assertNotEqual(fresh["repository"], expected["version"])
        self.assertEqual(len(host.read("/api/board")), 2)

    def test_code_repository_budget_is_per_scope_and_includes_path_bytes(self):
        self.enterContext(patch.dict(os.environ, RELAY_BUILD_TOOLS="mock"))
        files = {p: "LOCAL ONLY\n" for p in git_project.pinned_inputs(git_project.CODE)}
        target = "docs.blood"
        files[target] = "x" * (11000 - len(target) - 4) + "📝"
        rows = [{"path": path, "text": text} for path, text in files.items()]
        self.enterContext(
            patch.object(host, "SOURCE", {"revision": PIN, "files": rows})
        )

        def scopes():
            return {s["id"]: s for s in host.read("/api/settings")["scopes"]}

        initial = scopes()
        refs = {k: v for k, v in files.items() if k != target}
        self.assertEqual(
            initial["markdown"]["repository"],
            repository(git_project.CODE, "markdown", refs),
        )
        next(row for row in rows if row["path"] == target)["text"] += "x"
        changed = scopes()
        self.assertNotIn("repository", changed["markdown"])
        self.assertNotEqual(
            initial["navigation"]["repository"]["version"],
            changed["navigation"]["repository"]["version"],
        )
