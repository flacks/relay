"""Disposable detached reviews. No board, user Git config or network required."""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
GIT = {
    "PATH": os.environ["PATH"],
    "LANG": "C.UTF-8",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_AUTHOR_NAME": "Test",
    "GIT_AUTHOR_EMAIL": "test@example.test",
    "GIT_COMMITTER_NAME": "Test",
    "GIT_COMMITTER_EMAIL": "test@example.test",
}
TOOLS = os.getenv("RELAY_BUILD_TOOLS")


def run(argv, payload=None, env=GIT, cwd=None):
    return subprocess.run(
        argv,
        cwd=cwd,
        check=True,
        text=True,
        capture_output=True,
        timeout=400,
        env=env,
        input="" if payload is None else json.dumps(payload) + "\n",
    ).stdout


class NativeVerify(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        for name in ("relay-verify", "relay", "relay-git", "relay-runner"):
            source = ROOT / name
            if not source.is_file():
                source = ROOT / "build" / name
            (self.root / name).symlink_to(source)
        self.binary = self.root / "relay-verify"
        self.config = json.loads(run([self.binary, "manifest"]))
        self.repo = self.root / "repo"

    def git(self, *args):
        return run(
            ["git", "-c", "core.hooksPath=/dev/null", *args], cwd=self.repo
        ).strip()

    def seed(self, project, snapshot=None, scope=""):
        if snapshot is None:
            snapshot = self.config["projects"][project] | self.config["fixed"].get(
                project, {}
            )
        self.repo.mkdir()
        self.git("init", "-q", "--initial-branch=main", "--object-format=sha1")
        for path, text in snapshot.items():
            dest = self.repo / path
            dest.parent.mkdir(exist_ok=True, parents=True)
            dest.write_text(text)
        self.git("add", ".")
        self.git("commit", "-q", "-m", "Initial")
        self.base = self.git("rev-parse", "HEAD")
        self.task = {"id": 1, "base": self.base, "project": project, "scope": scope}

    def check(self, files, *, edit=False, error=None, tools=TOOLS):
        env = GIT | ({"RELAY_BUILD_TOOLS": tools} if tools else {})
        data = {
            "task": dict(self.task, edit=edit),
            "repo": str(self.repo),
            "files": files,
        }
        reply = json.loads(run([self.binary, self.root], data, env))
        self.assertEqual(self.git("rev-parse", "HEAD"), self.base)
        self.assertEqual(self.git("status", "--porcelain"), "")
        self.assertEqual(
            self.git("worktree", "list", "--porcelain").count("worktree "), 1
        )
        if error:
            self.assertIn(error, reply["error"])
            return
        self.assertEqual(reply.get("op"), "done", reply)
        report = reply["result"]
        self.assertEqual(report["base"], self.base)
        return report

    def test_timer_diff_and_read_only_review(self):
        self.seed("Cadence")
        original = self.config["projects"]["Cadence"]["presets.json"]
        files = {"presets.json": original.replace(": 25,", ": 1500,")}
        report = self.check(files, edit=True, tools=None)
        self.assertTrue(report["passed"])
        self.assertEqual(report["summary"], "3 of 3 timer tests passed.")
        self.assertFalse(report["before"][0]["pass"])
        self.assertEqual(report["patches"][0]["diff"], report["diff"])
        self.assertFalse(self.check(files)["passed"])
        self.check({"other": ""}, error="Unregistered snapshot")

    def test_docs(self):
        files = {"README.md": "# Hi\n", "peek/README.md": "# About\n"}
        self.seed("Relay docs", files)
        report = self.check(
            dict(files, **{"README.md": "# New\n"}), edit=True, tools=None
        )
        self.assertTrue(report["passed"])
        self.assertEqual(report["suite"], "Markdown checks")

    def test_registration_and_syntax(self):
        files = {"frontend/package.json": '{"name":"demo"}\n', "README.md": "# Demo\n"}
        self.seed("Demo", files)
        raw = run(
            [self.root / "relay-git", self.repo, "select"], {"files": list(files)}
        )
        key = json.loads(raw)["result"]["id"]
        for prefix in ["files-", "ranges-"]:
            self.task["scope"] = prefix + key
            self.assertTrue(self.check(files, tools=None)["passed"])
            updated = files | {"frontend/package.json": "{bad}"}
            self.assertFalse(self.check(updated, edit=True)["passed"])
            self.check({"README.md": "other"}, error="Selected paths differ")
        self.task["scope"] = "files"
        self.check(files, error="No registered checks")

    def test_missing_manifest_aborts_and_removes_checkout(self):
        self.seed("Folio")
        self.check(
            self.config["projects"]["Folio"], tools=None, error="No isolated build"
        )

    def test_changed_harness_aborts_and_removes_checkout(self):
        files = self.config["projects"]["Parcel"]
        snapshot = files | self.config["fixed"]["Parcel"] | {"main.blood": "changed"}
        self.seed("Parcel", snapshot)
        self.check(files, error="Blood harness differs", tools="/unused")

    @unittest.skipUnless(TOOLS, "No isolated Blood tools")
    def test_folio(self):
        self.seed("Folio")
        body = self.config["projects"]["Folio"]["pages.blood"]
        body = body.replace(
            "items / 20", "if items == 0 { return 0 }\n    1 + (items - 1) / 20"
        )
        report = self.check({"pages.blood": body}, edit=True)
        self.assertTrue(report["passed"])
        self.assertEqual(len(report["before"]), 6)

    @unittest.skipUnless(TOOLS, "No isolated Blood tools")
    def test_parcel(self):
        self.seed("Parcel")
        files = self.config["projects"]["Parcel"]
        fee, due = "src/shipping.blood", "src/checkout.blood"
        files[fee] = files[fee].replace("> 5000", ">= 5000")
        files[due] = files[due].replace(
            "    subtotal", "    subtotal + shipping_cents(subtotal)"
        )
        report = self.check(files, edit=True)
        self.assertTrue(report["passed"])
        self.assertEqual([p["path"] for p in report["patches"]], [due, fee])

    @unittest.skipUnless(TOOLS, "No isolated Blood tools")
    def test_policy(self):
        src = {
            "policy/routing.blood": (
                'namespace policy\n@export("subq_apply")\n'
                "pub fn apply(kind: u32, input: [u8], mut output: [u8]) -> u64 { 0 }\n"
            )
        }
        package = 'Package { name: "policy", ffi: Ffi { symbols: ["subq_*"] } }\n'
        self.seed("Offline", src | {"policy/package.blood": package}, "subq-routing")
        report = self.check(src)
        self.assertFalse(report["passed"])
        self.assertTrue(report["tests"][0]["pass"])
        self.assertEqual(len(report["tests"]), 22)

    @unittest.skipUnless(TOOLS, "No isolated Blood tools")
    def test_combined_relay(self):
        source = {p: (ROOT / p).read_text() for p in self.config["inputs"]}
        self.seed("Relay code", source, "expanded-111111")
        files = {p: source[p] for p in self.config["expandable"]}
        report = self.check(files)
        self.assertTrue(report["passed"], report["summary"])
        self.assertEqual(report["tests"], report["before"])
