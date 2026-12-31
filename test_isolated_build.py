"""Run with a locally resolved tool manifest. All projects are temporary."""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import board_fixture as board
import test_runner as probe_runner
from testsupport import git_project, host
from testsupport import isolated_build as build


def inspect_namespace(cmd):
    # Test-only command inside the real runner's validated namespace prefix.
    status = subprocess.run(
        cmd,
        check=False,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        cwd="/",
        env={},
        text=True,
        timeout=5,
    )
    return status.returncode, status.stdout, status.stderr


def exercise(tid, replacement):
    with board.write() as c:
        board.apply(c, board.task(c, tid), "start", confirm=True, edit=True)
        run = board.last_start(c, tid)
    steps = [
        {"action": "read", "path": build.FILE},
        {
            "action": "replace",
            "path": build.FILE,
            "before": "items / 20",
            "after": replacement,
        },
        {"action": "finish", "summary": "Fixed the page count."},
    ]
    with patch.object(host, "completion", side_effect=map(json.dumps, steps)):
        host.work(tid, run)
    return host.read(f"/api/task/{tid}")


class BuildConfig(unittest.TestCase):
    def test_no_unsandboxed_fallback(self):
        with (
            patch.dict(os.environ, RELAY_BUILD_TOOLS=""),
            self.assertRaises(ValueError),
        ):
            build.configuration()


@unittest.skipUnless(
    os.environ.get("RELAY_BUILD_TOOLS"), "Sandbox tool manifest not configured"
)
class IsolatedBuild(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.config = build.configuration()
        p = patch.object(host, "DB", self.root / "relay.sqlite3")
        p.start()
        self.addCleanup(p.stop)
        host.init()
        self.task = host.change(
            {"op": "add", "project": build.PROJECT, "text": "Count partial pages"}
        )

    def assert_namespaces(self, status):
        ids = json.loads(status)
        for namespace in ("net", "mnt", "pid", "ipc", "uts"):
            self.assertNotEqual(
                ids[namespace + "-namespace"],
                Path("/proc/self/ns/" + namespace).stat().st_ino,
            )

    def test_compiler_and_program_boundaries(self):
        # Synthetic marker, no access to real accounts or credentials.
        (self.root / "canary").write_text("outside")
        probe = probe_runner.namespace(self.config, compile_stage=True) + [
            "--info-fd",
            "2",
            "--remount-ro",
            "/",
            "--",
            "/bin/sh",
            "-c",
            (
                'test ! -e "$1" && test ! -e /home && test ! -e /run && test ! -e /var && '
                'test ! -w / && test -z "$RELAY_CANARY" && test -z "$CREDENTIALS_DIRECTORY"'
            ),
            "sh",
            str(self.root / "canary"),
        ]
        with patch.dict(os.environ, RELAY_CANARY="outside"):
            rc, _, ids = inspect_namespace(probe)
            self.assertEqual(rc, 0, ids)
            self.assert_namespaces(ids)
        (self.root / build.FILE).write_text(build.INITIAL)
        (self.root / "package.blood").write_text(build.FIXED["package.blood"])
        (self.root / "main.blood").write_text(
            r"""namespace folio
pub fn main() needs { std.sys.Env, std.sys.Fs, std.sys.Stdio } fails { std.sys.IoError } {
    if std.sys.Env.var("RELAY_CANARY").is_some() { return }
    for path in ["/src", "/out", "/proc", "/home", "/run", "/var", "/tmp", "/bin/sh", "MARKER"] {
        if std.sys.Fs.exists(path)? { return }
    }
    std.sys.Stdio.write_out("isolated")?
}
""".replace("MARKER", str(self.root / "canary"))
        )
        dest = self.root / "out"
        dest.mkdir()
        rc, out, err = probe_runner.compile_fixture(self.config, self.root, dest)
        self.assertEqual(rc, 0, out + err)
        with patch.dict(os.environ, RELAY_CANARY="outside"):
            rc, out, err = probe_runner.execute(self.config, dest / "folio", 0)
            self.assertEqual((rc, out, err), (0, "isolated", ""))
        runtime = probe_runner.namespace(self.config, compile_stage=False) + [
            "--ro-bind",
            dest / "folio",
            "/folio",
            "--info-fd",
            "2",
            "--remount-ro",
            "/",
            "--",
            "/folio",
        ]
        rc, out, ids = inspect_namespace(runtime)
        self.assertEqual((rc, out), (0, "isolated"), ids)
        self.assert_namespaces(ids)

    def test_working_commit(self):
        v = exercise(
            self.task["id"], "if items == 0 { return 0 }\n    1 + (items - 1) / 20"
        )
        self.assertEqual(v["task"]["stage"], "Review", v["events"][-1])
        self.assertEqual(
            [t["pass"] for t in v["review"]["before"]],
            [True, True, False, True, False, False],
        )
        self.assertTrue(all(t["pass"] for t in v["review"]["tests"]))
        self.assertTrue(v["task"]["commit"])
        repo = git_project.repository(self.root, build.PROJECT)
        self.assertEqual(
            git_project.git(repo, "rev-parse", "main").strip(), self.task["base"]
        )
        self.assertEqual(
            git_project.git(repo, "worktree", "list", "--porcelain").count("worktree "),
            1,
        )

    def test_one_repair_after_incorrect_edit(self):
        tid = self.task["id"]
        with board.write() as c:
            board.apply(c, board.task(c, tid), "assign", **host.adapters.LOCAL)
            board.apply(c, board.task(c, tid), "start", edit=True, repair=True)
            run = board.last_start(c, tid)
        steps = [
            {"action": "read", "path": build.FILE},
            {
                "action": "replace",
                "path": build.FILE,
                "before": "items / 20",
                "after": "items / 10",
            },
            {
                "action": "finish",
                "summary": "First attempt",
                "lesson": "Do not learn this",
            },
            {
                "action": "replace",
                "path": build.FILE,
                "before": "items / 10",
                "after": "if items == 0 { return 0 }\n    1 + (items - 1) / 20",
            },
            {
                "action": "finish",
                "summary": "Corrected",
                "lesson": "Check the upper bound",
            },
        ]
        with patch.object(
            host, "completion", side_effect=map(json.dumps, steps)
        ) as worker:
            host.work(tid, run)
        v = host.read(f"/api/task/{tid}")
        self.assertEqual(v["task"]["stage"], "Review", v["events"][-1])
        self.assertEqual(worker.call_count, 5)
        self.assertIn(
            "Checks failed", worker.call_args_list[3].args[1]["messages"][0]["content"]
        )
        self.assertEqual([e["kind"] for e in v["events"]].count("repair"), 1)
        self.assertEqual(len(v["previews"]), 1)
        self.assertEqual(
            [s["text"] for s in host.read("/api/settings")["skills"]],
            ["Check the upper bound"],
        )
        self.assertIn("items / 20", v["review"]["diff"])
        self.assertNotIn("items / 10", v["review"]["diff"])

    def test_build_failure_skips_runs(self):
        v = exercise(self.task["id"], "this is a compilation error")
        self.assertEqual(v["task"]["stage"], "Blocked")
        self.assertFalse(v["task"]["commit"])
        self.assertFalse(v["review"]["tests"][0]["pass"])
        self.assertTrue(all(t["skipped"] for t in v["review"]["tests"][1:]))

    def test_no_execution_after_harness_change(self):
        repo = git_project.repository(self.root, build.PROJECT)
        (repo / "main.blood").write_text("changed")
        with self.assertRaises(ValueError):
            build.tests(repo)


if __name__ == "__main__":
    unittest.main()
