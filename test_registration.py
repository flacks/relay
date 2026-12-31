"""Operator registration through the worker, review, and pinned follow-up."""

import hashlib
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import board_fixture as board
from testsupport import git_project, host, isolated_build

NAME = "Demo Gateway"
KEY = "subq-routing"
PATH = "policy/routing.blood"
FIXED = "policy/package.blood"
PIN = "a" * 40


def fixture(project=NAME, revision=PIN):
    return {
        "project": project,
        "revision": revision,
        "profile": KEY,
        "files": {PATH: "namespace policy\n// original\n", FIXED: "LOCAL BUILD ONLY\n"},
    }


def inspect(card):
    return host.read(f"/api/task/{card['id']}")


class Registration(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.dir = folder / "projects"
        self.dir.mkdir()
        (self.dir / "relay-project-test").write_text(json.dumps(fixture()))
        (self.dir / "unrelated").write_text("not a bundle")
        self.enterContext(patch.object(host, "DB", folder / "db"))
        self.enterContext(patch.object(host, "SOURCE", None))
        self.enterContext(
            patch.dict(
                os.environ,
                RELAY_BUILD_TOOLS="mock",
                RELAY_CODEX_SOCKET="",
                RELAY_SUBQ_URL="",
                RELAY_STRATA="mock",
            )
        )
        self.enterContext(
            patch.object(host, "PROJECT_BUNDLES", host.load_projects(self.dir))
        )
        host.init()
        self.action = board.cli(["add", NAME, "Review flags"])
        self.plan = {
            "op": "plan",
            "project": NAME,
            "title": "First milestone",
            "brief": "Keep red apples.",
            "rev": 0,
        }

    def test_catalog_and_fixed_scope(self):
        settings = host.read("/api/settings")
        self.assertIn(NAME, settings["projects"])
        self.assertIsNone(settings["source"])
        self.assertNotIn("LOCAL BUILD ONLY", str(settings))
        self.assertNotIn("// original", str(settings))
        self.assertEqual(settings["registered"][0]["revision"], PIN)
        self.assertEqual(self.action["scope"], KEY)
        self.assertEqual(self.action["sourceRev"], PIN)
        with self.assertRaises(ValueError):
            host.read("/api/source")
        for changed in [
            {"scope": "navigation"},
            {"sourceRev": "f" * 40},
            {"scope": ""},
            {"project": "Relay code"},
        ]:
            with self.assertRaises(ValueError):
                host.change({**self.action, **changed})
        card = host.change(self.action)
        view = inspect(card)
        self.assertEqual(view["scope"]["id"], KEY)
        self.assertEqual(view["files"], {PATH: fixture()["files"][PATH]})
        self.assertIn(fixture()["files"][PATH], view["context"])
        self.assertNotIn("LOCAL BUILD ONLY", str(view))
        self.assertFalse(
            git_project.git(git_project.task_repository(host.DB.parent, card), "remote")
        )
        for key in [None, "markdown"]:
            with self.assertRaises(ValueError):
                host.change(
                    {"op": "start", "id": card["id"], "rev": 0, "expectedScope": key}
                )
        with patch.object(host, "PROJECT_BUNDLES", {}):
            with self.assertRaises(ValueError):
                host.change(
                    board.cli(["start", str(card["id"]), "0", "--confirm-cloud"])
                )
            self.assertEqual(inspect(card)["scope"], view["scope"])

    def test_explicit_registration_and_distinct_names(self):
        extra = self.dir / "relay-project-second"
        for invalid in [
            NAME.lower(),
            "Relay",
            "RELAY DOCS",
            "Sundial",
            "Folio",
            "Parcel",
        ]:
            extra.write_text(json.dumps(fixture(invalid)))
            with self.assertRaises(ValueError):
                host.load_projects(self.dir)
        extra.write_text(json.dumps(fixture("Other Gateway")))
        with patch.object(host, "PROJECT_BUNDLES", host.load_projects(self.dir)):
            left = host.change(self.action)
            right = host.change({**self.action, "project": "Other Gateway"})
            self.assertNotEqual(
                git_project.task_repository(host.DB.parent, left),
                git_project.task_repository(host.DB.parent, right),
            )
        with patch.dict(os.environ, RELAY_BUILD_TOOLS=""):
            self.assertNotIn(NAME, host.read("/api/settings")["projects"])
            with self.assertRaises(ValueError):
                host.change(self.action)

    def test_plan_opt_in_snapshots_and_stale_rejection(self):
        plan = host.change(self.plan)
        first = host.change(self.action)
        stale = board.cli(["add", NAME, "Stale", "--plan", str(plan["rev"])])
        linked = host.change(stale)
        host.change({**self.plan, "brief": "Keep blue berries.", "rev": plan["rev"]})
        with self.assertRaises(ValueError):
            host.change(stale)
        with self.assertRaises(ValueError):
            host.change({**self.action, "planRev": True})
        with self.assertRaises(ValueError):
            host.change({**self.plan, "project": "Sundial"})
        self.assertEqual(len(host.read("/api/board")), 2)
        self.assertIsNone(inspect(first)["plan"])
        self.assertNotIn("apples", inspect(first)["context"])
        self.assertIn("First milestone", inspect(linked)["context"])
        self.assertIn("Keep red apples.", inspect(linked)["context"])
        self.assertNotIn("berries", inspect(linked)["context"])
        self.assertEqual(inspect(linked)["plan"]["rev"], 1)
        self.assertEqual(host.read("/api/settings")["plans"][0]["current"]["total"], 1)
        child = host.change(
            {"op": "fork", "id": linked["id"], "rev": 0, "text": "A new direction"}
        )
        self.assertIsNone(inspect(child)["plan"])
        self.assertNotIn("apples", inspect(child)["context"])

    def test_review_after_pin_change_and_milestone_progress(self):
        host.change(self.plan)
        card = host.change({**self.action, "planRev": 1})
        tid = card["id"]
        replies = [
            {
                "action": "replace",
                "path": PATH,
                "before": "original",
                "after": "updated",
            },
            {"action": "finish", "summary": "Ready for review"},
        ]

        def suite(wt):
            self.assertEqual((wt / FIXED).read_text(), "LOCAL BUILD ONLY\n")
            return [
                {
                    "name": "Flags",
                    "pass": "updated" in (wt / PATH).read_text(),
                    "detail": "Fixture",
                }
            ]

        rotated = fixture(revision="b" * 40)
        rotated["files"][PATH] += "// LATER PIN\n"
        with patch.object(host, "PROJECT_BUNDLES", {NAME: rotated}):
            with patch.object(host.threading, "Thread"):
                host.change(
                    {
                        **board.cli(["start", str(tid), "0", "--confirm-cloud"]),
                        "edit": True,
                        "repair": True,
                    }
                )
            with board.read() as c:
                run = board.last_start(c, tid)
            with (
                patch.object(
                    host, "completion", side_effect=map(json.dumps, replies)
                ) as model,
                patch.object(isolated_build, "policy_tests", side_effect=suite),
            ):
                host.work(tid, run)
            self.assertIn("Keep red apples.", str(model.call_args_list))
            self.assertNotIn("LOCAL BUILD ONLY", str(model.call_args_list))
            self.assertNotIn("LATER PIN", str(model.call_args_list))
            result = inspect(card)
            t = result["task"]
            self.assertEqual(t["stage"], "Review")
            self.assertEqual(
                host.read("/api/settings")["plans"][0]["current"]["done"], 0
            )
            with self.assertRaises(ValueError):
                host.download(tid, t["commit"])
            done = host.change(
                {"op": "accept", "id": tid, "rev": t["rev"], "oid": t["commit"]}
            )
            self.assertEqual(
                host.download(tid, done["commit"]), result["review"]["diff"]
            )
            self.assertEqual(
                host.read("/api/settings")["plans"][0]["current"]["done"], 1
            )
            child = host.change(
                {"op": "fork", "id": tid, "rev": done["rev"], "text": "Next"}
            )
            self.assertEqual(child["base"], t["commit"])
            self.assertEqual(child["sourceRev"], PIN)
            self.assertIn("updated", inspect(child)["files"][PATH])
            self.assertNotIn("apples", inspect(child)["context"])
            self.assertEqual(child["scope"], KEY)


class SelectedFiles(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(host, "DB", root / "state.db"))
        self.enterContext(patch.object(host, "SOURCE", None))
        self.enterContext(
            patch.dict(os.environ, RELAY_BUILD_TOOLS="", RELAY_CODEX_SOCKET="")
        )
        self.project = "Sample"
        self.files = {
            "docs/guide.md": "Section\n=======\n",
            "web/ui.json": '{"x":1}\n',
            "web/Cargo.toml": "x=1\n",
        }
        self.bundle = {
            "project": self.project,
            "profile": "files",
            "revision": PIN,
            "files": self.files,
        }
        (root / "relay-project-sample").write_text(json.dumps(self.bundle))
        self.enterContext(
            patch.object(host, "PROJECT_BUNDLES", host.load_projects(root))
        )
        host.init()
        self.add = board.cli(["add", self.project, "Review selected files"])
        self.key = self.add["scope"]

    def test_interrupted_runs_recover_atomically_across_pages(self):
        self.enterContext(patch.dict(os.environ, RELAY_MATRIX_SOCKET="local.sock"))
        a = host.change(self.add)
        with board.write() as c:
            for tid in range(2, 35):
                c.execute(
                    "INSERT INTO tasks VALUES(?,?,?)",
                    (tid, host.dump(dict(a, id=tid)), "{}"),
                )
        b = host.change(self.add)
        with (
            patch.object(host.adapters, "live", return_value=True),
            board.write() as c,
        ):
            for card in (a, b):
                board.apply(c, card, "start", confirm=True)
            c.execute("""CREATE TRIGGER reject_last BEFORE INSERT ON matrix_outbox
                WHEN (SELECT count(*) FROM matrix_outbox)=1
                BEGIN SELECT raise(ABORT,'simulated interruption'); END""")
        host.init(recover=False)
        with self.assertRaises(
            (subprocess.CalledProcessError, host.worker_pipe.Rejected)
        ):
            host.init()
        with board.write() as c:
            for card in (a, b):
                self.assertEqual(board.task(c, card["id"])["stage"], "Working")
            self.assertEqual(
                c.execute("SELECT count(*) FROM matrix_runs").fetchone()[0], 2
            )
            self.assertEqual(
                c.execute("SELECT count(*) FROM events WHERE kind='paused'").fetchone()[
                    0
                ],
                0,
            )
            self.assertEqual(
                c.execute("SELECT count(*) FROM previews").fetchone()[0], 0
            )
            c.execute("DROP TRIGGER reject_last")
        host.init()
        host.init()
        with board.read() as c:
            self.assertEqual(board.task(c, 2)["stage"], "Ready")
            self.assertEqual(
                c.execute("SELECT count(*) FROM matrix_outbox").fetchone()[0], 2
            )
            for card in (a, b):
                self.assertTrue(board.task(c, card["id"])["paused"])
                rows = c.execute(
                    "SELECT seq FROM events WHERE task=? AND kind='paused'",
                    (card["id"],),
                ).fetchall()
                self.assertEqual(len(rows), 1)
                preview = c.execute(
                    "SELECT data FROM previews WHERE task=?", (card["id"],)
                ).fetchone()[0]
                self.assertEqual(
                    json.loads(preview),
                    {
                        "ID": f"relay-{rows[0][0]}",
                        "Project": self.project,
                        "Reason": "Intervention required",
                    },
                )

    def test_matrix_recovery_uses_run_origin(self):
        self.enterContext(patch.dict(os.environ, RELAY_MATRIX_SOCKET="local.sock"))
        for live in (False, True):
            card = host.change(self.add)
            with (
                patch.object(host.adapters, "live", return_value=live),
                board.write() as c,
            ):
                board.apply(c, card, "start", confirm=True)
            with patch.object(host.adapters, "live", return_value=not live):
                host.init()
            preview = inspect(card)["previews"][0]
            self.assertEqual(preview["delivery"], "queued" if live else None)
            self.assertEqual(
                json.loads(preview["data"])["Reason"], "Intervention required"
            )

    def test_matrix_resumes_only_committed_alerts_after_restart(self):
        path = str(host.DB.parent / "notify.sock")
        self.enterContext(patch.dict(os.environ, RELAY_MATRIX_SOCKET=""))
        self.assertEqual(host.read("/api/settings")["matrixProjects"], [])
        os.environ["RELAY_MATRIX_SOCKET"] = path
        self.assertIn(self.project, host.read("/api/settings")["matrixProjects"])
        card = host.change(self.add)
        with patch.object(host.adapters, "live", return_value=True):
            with board.write() as c:
                started = board.apply(c, card, "start", confirm=True)["task"]
            with board.write() as c:
                board.apply(c, started, "failed", text="Private failure")
                c.rollback()
            self.assertIsNone(host.next_alert())
            with board.write() as c:
                board.apply(c, started, "passed", text="Private results")
        host.init()
        with (
            patch.object(host.adapters, "send_matrix", return_value=True) as send,
            patch.object(host.ALERTS, "wait", side_effect=[None, StopIteration]),
            self.assertRaises(StopIteration),
        ):
            host.deliver_alerts()
        send.assert_called_once_with(
            path,
            {"ID": "relay-3", "Project": self.project, "Reason": "Review requested"},
        )
        self.assertEqual(inspect(card)["previews"][0]["delivery"], "sent")

    def execute(self, t, edits=()):
        tid = t["id"]
        with patch.object(host.threading, "Thread"):
            host.change(
                {
                    **board.cli(["start", str(tid), str(t["rev"]), "--confirm-cloud"]),
                    "edit": bool(edits),
                }
            )
        with board.read() as c:
            run = board.last_start(c, tid)
        replies = ([{"action": "patch", "edits": edits}] if edits else []) + [
            {"action": "finish", "summary": "Fixture report"}
        ]
        with patch.object(host, "completion", side_effect=map(json.dumps, replies)):
            host.work(tid, run)
        return inspect(t)

    def repository(self):
        host.PROJECT_BUNDLES[self.project]["references"] = {
            "src/grid.ts": "unrequested prefix\n"
            + "/* 桜 */\n" * 1500
            + "function gridSize() {\n  return 24\n}\n",
            "src/unused.ts": 'unrequested sibling\t"桜"\\🌙\n',
        }
        cfg = host.read("/api/settings")
        self.assertNotIn("gridSize", str(cfg))
        return cfg["registered"][0]["scopes"][0]["repository"]

    def run_steps(self, card, replies, edit=False):
        tid = card["id"]
        flags = ["--repository"] if card.get("repository") else []
        start = board.cli(
            ["start", str(tid), str(card["rev"]), "--confirm-cloud", *flags]
        )
        with patch.object(host.threading, "Thread"):
            host.change({**start, "edit": edit})
        with board.read() as c:
            run = board.last_start(c, tid)
        with patch.object(
            host, "completion", side_effect=map(json.dumps, replies)
        ) as model:
            host.work(tid, run)
        self.assertEqual(model.call_count, len(replies))
        for call in model.call_args_list:
            self.assertNotIn("unrequested sibling", str(call.args[1]))
        return inspect(card)

    def propose(self, edit=False, reason="Keep the two limits in sync."):
        self.repository()
        task = host.change(
            board.cli(["add", self.project, "Review the grid", "--repository"])
        )
        steps = [
            {"action": "read", "path": "src/grid.ts:1503"},
            {
                "action": "request_scope",
                "paths": ["src/grid.ts"],
                "summary": reason,
            },
        ]
        if edit:
            steps.insert(
                0,
                {
                    "action": "replace",
                    "path": "web/ui.json",
                    "before": "1",
                    "after": "24",
                },
            )
        view = self.run_steps(task, steps, edit)
        paused = view["task"]
        alert = json.loads(view["previews"][0]["data"])
        self.assertRegex(alert.pop("ID"), r"^relay-[1-9][0-9]*$")
        self.assertEqual(
            alert, {"Project": self.project, "Reason": "Intervention required"}
        )
        preview = view["scopeRequest"]
        self.assertEqual(view["scope"]["id"], self.key)
        self.assertNotIn("src/grid.ts", view["files"])
        self.assertTrue(paused["paused"])
        self.assertEqual(preview["version"], paused["pendingScope"])
        self.assertEqual(
            preview["paths"],
            [
                {
                    "path": "src/grid.ts",
                    "bytes": len(
                        host.PROJECT_BUNDLES[self.project]["references"][
                            "src/grid.ts"
                        ].encode()
                    ),
                }
            ],
        )
        self.assertIn("JSON/TOML", preview["scope"]["checks"])
        self.assertNotIn(reason.splitlines()[0], str(host.read("/api/board")))
        decision = board.cli(
            ["approve-scope", str(task["id"]), str(paused["rev"]), preview["version"]]
        )
        return view, decision

    def test_approve_pending_request_written_by_python(self):
        reason = 'Keep "桜" in sync.\nCheck the path\tui\\grid 🧭'
        view, decision = self.propose(edit=True, reason=reason)
        task = view["task"]
        path = "src/grid.ts"
        remaining = host.PROJECT_BUNDLES[self.project]["references"].copy()
        body = remaining.pop(path)

        def compact(value):
            return json.dumps(value, ensure_ascii=False, separators=(",", ":"))

        # Old requests appended new targets to the ordered, saved files.
        # Only the list in the scope description was sorted again.
        targets = dict(sorted(self.files.items()))
        targets.update({"web/ui.json": '{"x":24}\n', path: body})
        key = hashlib.sha256("\0".join(sorted(targets)).encode()).hexdigest()[:16]
        preview = {
            "paths": [{"path": path, "bytes": len(body.encode())}],
            "reason": reason,
            "scope": {
                "id": "ranges-" + key,
                "label": "Selected ranges",
                "files": sorted(targets),
                "checks": "Text checks and JSON/TOML syntax only",
            },
            "totalBytes": sum(
                len(k.encode()) + len(v.encode()) for k, v in targets.items()
            ),
        }
        binding = [
            task["id"],
            task["base"],
            task["scope"],
            task["repository"],
            targets,
            preview,
        ]
        version = hashlib.sha256(compact(binding).encode()).hexdigest()
        preview["version"] = version
        self.assertEqual(decision["version"], version)
        with board.write() as db:
            db.execute(
                "UPDATE scope_requests SET data=? WHERE task=?",
                (compact(preview), task["id"]),
            )
            db.execute(
                "UPDATE tasks SET data=? WHERE id=?",
                (compact(dict(task, pendingScope=version)), task["id"]),
            )
        host.init()
        ready = host.change(decision)
        self.assertEqual(ready["scope"], preview["scope"]["id"])
        self.assertEqual(inspect(ready)["files"], targets)
        saved = compact([self.project, PIN, ready["scope"], remaining])
        self.assertEqual(
            ready["repository"], hashlib.sha256(saved.encode()).hexdigest()
        )
        self.assertEqual(
            host.project_snapshot("inspect", ready["id"])["repository"],
            compact(remaining),
        )

    def scope_rows(self):
        with board.read() as db:
            return {
                name: db.execute(f"SELECT * FROM {name} ORDER BY 1").fetchall()
                for name in (
                    "tasks",
                    "repository_snapshots",
                    "scope_requests",
                    "events",
                )
            }

    def test_failed_scope_event_rolls_back_files_snapshot_and_request(self):
        _, decision = self.propose(edit=True)
        before = self.scope_rows()
        with board.write() as db:
            db.execute("""CREATE TRIGGER reject_approval BEFORE INSERT ON events
                WHEN NEW.kind='scope-approved'
                BEGIN SELECT raise(ABORT,'test'); END""")
        with self.assertRaises(
            (subprocess.CalledProcessError, host.worker_pipe.Rejected)
        ):
            host.change(decision)
        self.assertEqual(self.scope_rows(), before)
        with board.write() as db:
            db.execute("DROP TRIGGER reject_approval")
        self.assertEqual(host.change(decision)["stage"], "Ready")

    def test_changed_snapshot_blocks_access_but_allows_denial(self):
        view, decision = self.propose()
        version = view["task"]["repository"]
        card = host.change({**self.add, "repository": version})
        tid = str(card["id"])
        start = board.cli(["start", tid, "0", "--confirm-cloud", "--repository"])
        fork = {"op": "fork", "id": card["id"], "rev": 0, "text": "Follow up"}
        with board.write() as db:
            db.execute(
                """UPDATE repository_snapshots SET files=replace(files,'24','25')
                   WHERE version=?""",
                (version,),
            )
        before = self.scope_rows()
        with (
            patch.object(host.threading, "Thread") as thread,
            patch.object(host, "completion") as model,
        ):
            for action in (start, fork, decision):
                with self.subTest(op=action["op"]), self.assertRaises(ValueError):
                    host.change(action)
            thread.assert_not_called()
            model.assert_not_called()
        with self.assertRaisesRegex(ValueError, "snapshot is unavailable"):
            board.cli_request(["read", tid, "src/grid.ts:1503"])
        self.assertEqual(self.scope_rows(), before)
        denied = host.change({**decision, "op": "deny-scope"})
        self.assertEqual(denied["stage"], "Ready")
        self.assertEqual(denied["scope"], self.key)

    def test_scope_rechecks_saved_inputs_after_preflight(self):
        invoke = host.invoke
        for sql, key in (
            (
                "UPDATE tasks SET data=json_set(data,'$.title','Changed') WHERE id=?",
                "id",
            ),
            ("UPDATE tasks SET files='{}' WHERE id=?", "id"),
            (
                "UPDATE repository_snapshots SET files='{}' WHERE version=?",
                "repository",
            ),
        ):
            with self.subTest(sql=sql):
                view, decision = self.propose()
                changed = None

                def race(command, payload, sql=sql, value=view["task"][key]):
                    nonlocal changed
                    if command[-1] == "scope":
                        self.assertIsNone(changed)
                        with board.write() as db:
                            row = db.execute(sql, (value,))
                            self.assertEqual(row.rowcount, 1)
                        changed = self.scope_rows()
                    return invoke(command, payload)

                with patch.object(host, "invoke", race), self.assertRaises(ValueError):
                    host.change(decision)
                self.assertIsNotNone(changed)
                self.assertEqual(self.scope_rows(), changed)

    def test_versioned_review_across_restart_and_denial(self):
        view, decision = self.propose()
        host.init()
        paused = view["task"]
        self.assertEqual(view["scopeRequest"], inspect(paused)["scopeRequest"])
        with patch.object(host.threading, "Thread") as thread:
            for change in [
                {"version": "0" * 64},
                {"rev": 0},
                {"paths": ["src/unused.ts"]},
                {"op": "fork", "text": "Skip review"},
                {"op": "revise", "text": "Skip review"},
                {"edit": True},
                {"op": "deny-scope", "version": None},
            ]:
                with self.assertRaises(ValueError):
                    host.change({**decision, **change})
            host.PROJECT_BUNDLES[self.project]["references"]["src/grid.ts"] = (
                "new contents"
            )
            with self.assertRaises(ValueError):
                host.change(decision)
            self.assertEqual(paused, inspect(paused)["task"])
            after = host.change({**decision, "op": "deny-scope"})
            thread.assert_not_called()
        result = inspect(after)
        self.assertEqual(after["stage"], "Ready")
        self.assertEqual(view["scope"], result["scope"])
        self.assertEqual(view["files"], result["files"])
        self.assertIsNone(result["scopeRequest"])
        self.assertIn("Declined", result["context"])
        self.assertEqual(after["base"], paused["base"])
        with self.assertRaises(ValueError):
            host.change(decision)

    def test_expand_selected_files_then_require_new_reads_and_run_checks(self):
        view, decision = self.propose(edit=True)
        with patch.object(host.threading, "Thread") as thread:
            ready = host.change(decision)
            thread.assert_not_called()
        saved = inspect(ready)
        self.assertEqual(ready["stage"], "Ready")
        self.assertFalse(ready["edit"])
        self.assertEqual(ready["registration"], self.key)
        self.assertIn("24", saved["files"]["web/ui.json"])
        self.assertIn("src/grid.ts", saved["files"])
        self.assertEqual(saved["scope"]["repository"]["files"], ["src/unused.ts"])
        self.assertNotEqual(ready["repository"], view["task"]["repository"])
        self.assertTrue(ready["scope"].startswith("ranges-"))
        self.assertIn("Scope decision", saved["context"])
        self.assertNotIn("unrequested prefix", saved["context"])
        with self.assertRaises(ValueError):
            host.change({**self.add, "scope": ready["scope"]})
        child = host.change(
            {
                "op": "fork",
                "id": ready["id"],
                "rev": ready["rev"],
                "text": "Check the grid",
            }
        )
        edit = {
            "action": "replace",
            "path": "src/grid.ts",
            "line": 1503,
            "before": "24",
            "after": "32",
        }
        self.assertEqual(
            self.run_steps(child, [edit], True)["task"]["stage"], "Blocked"
        )
        result = self.run_steps(
            ready,
            [
                {"action": "read", "path": "src/grid.ts:1503"},
                edit,
                {"action": "finish", "summary": "Changed both limits."},
            ],
            True,
        )
        self.assertEqual(result["task"]["stage"], "Review")
        self.assertTrue(result["review"]["passed"])
        self.assertEqual(
            {p["path"] for p in result["review"]["patches"]},
            {"web/ui.json", "src/grid.ts"},
        )
        self.assertNotIn("src/unused.ts", result["review"]["diff"])
        child = host.change(
            {
                "op": "fork",
                "id": result["task"]["id"],
                "rev": result["task"]["rev"],
                "text": "Withdrawn reference",
            }
        )
        del host.PROJECT_BUNDLES[self.project]["references"]["src/grid.ts"]
        with self.assertRaisesRegex(ValueError, "no longer registered"):
            self.run_steps(child, [])

    def test_only_worker_reads_in_this_run_allow_requests(self):
        self.repository()
        task = host.change(
            board.cli(["add", self.project, "Find limit", "--repository"])
        )
        board.cli_request(["read", str(task["id"]), "src/grid.ts"])
        view = self.run_steps(
            task,
            [
                {"action": "search", "query": "gridSize"},
                {
                    "action": "request_scope",
                    "paths": ["src/grid.ts"],
                    "summary": "Edit this.",
                },
            ],
        )
        self.assertEqual(view["task"]["stage"], "Blocked")
        self.assertIsNone(view["scopeRequest"])
        self.assertNotIn("src/grid.ts", view["files"])
        self.assertIn("Read each", view["events"][-1]["text"])

    def test_repository_requires_explicit_stable_consent(self):
        meta = self.repository()
        add = {**self.add, "repository": meta["version"]}
        plain = host.change(self.add)
        with self.assertRaises(ValueError):
            board.cli_request(["read", str(plain["id"]), "src/grid.ts"])
        with self.assertRaisesRegex(ValueError, "End lines"):
            board.cli_request(["read", str(plain["id"]), "docs/guide.md", "1"])
        card = host.change(add)
        tid = str(card["id"])
        self.assertEqual(inspect(card)["scope"]["repository"], meta)
        self.assertNotIn("gridSize", str(inspect(card)))
        start = board.cli(["start", tid, "0", "--confirm-cloud", "--repository"])
        self.assertEqual(start.pop("expectedRepository"), meta["version"])
        with patch.object(host.threading, "Thread") as thread:
            for fields in [{}, {"expectedRepository": "stale"}]:
                with self.assertRaises(ValueError):
                    host.change({**start, **fields})
            thread.assert_not_called()
        host.PROJECT_BUNDLES[self.project]["references"]["src/grid.ts"] = "rotated"
        with self.assertRaises(ValueError):
            host.change(add)
        child = host.change({"op": "fork", "id": card["id"], "rev": 0, "text": "Next"})
        self.assertEqual(inspect(child)["scope"]["repository"], meta)
        cid = str(child["id"])
        self.assertIn("src/grid.ts", board.cli_request(["files", cid]))
        self.assertIn(
            "src/grid.ts:1502", board.cli_request(["search", cid, "gridSize"])
        )
        self.assertIn("return 24", board.cli_request(["read", cid, "src/grid.ts:1503"]))
        line = board.cli_request(["read", cid, "src/grid.ts:1502", "1502"])
        self.assertIn("gridSize", line)
        self.assertNotIn("return 24", line)

    def test_worker_reads_only_requested_excerpts_and_cannot_patch_them(self):
        self.repository()
        for forbidden in [False, True]:
            card = host.change(
                board.cli(["add", self.project, "Update", "--repository"])
            )
            tid = card["id"]
            start = board.cli(
                ["start", str(tid), "0", "--confirm-cloud", "--repository"]
            )
            with patch.object(host.threading, "Thread"):
                host.change({**start, "edit": True})
            with board.read() as c:
                run = board.last_start(c, tid)
            edits = [{"path": "web/ui.json", "before": "1", "after": "24"}]
            if forbidden:
                edits.append({"path": "src/grid.ts", "before": "24", "after": "32"})
            replies = [
                {"action": "list", "path": "src/"},
                {"action": "search", "query": "gridSize"},
                {"action": "read", "path": "src/grid.ts:1503"},
                {"action": "patch", "edits": edits},
                {"action": "finish", "summary": "Checked the grid size."},
            ]
            with patch.object(
                host, "completion", side_effect=map(json.dumps, replies)
            ) as model:
                host.work(tid, run)
            prompts = [call.args[1]["input"] for call in model.call_args_list]
            for prompt in prompts:
                self.assertLessEqual(len(prompt.encode()), 20_000)
                self.assertNotIn("unrequested", prompt)
            self.assertNotIn("gridSize", prompts[0])
            self.assertIn("src/grid.ts", prompts[1])
            self.assertIn("src/grid.ts:1502", prompts[2])
            self.assertIn("return 24", prompts[3])
            result = inspect(card)
            if forbidden:
                self.assertEqual(result["task"]["stage"], "Blocked")
                self.assertEqual(result["files"], self.files)
                self.assertFalse(result["task"]["commit"])
            else:
                self.assertEqual(result["task"]["stage"], "Review")
                self.assertEqual(result["files"]["web/ui.json"], '{"x":24}\n')
                self.assertNotIn("src/grid.ts", result["review"]["diff"])

    def test_static_review_edit_and_follow_up(self):
        config = host.read("/api/settings")
        self.assertEqual(
            [item["project"] for item in config["registered"]], [self.project]
        )
        scope = config["registered"][0]["scopes"][0]
        self.assertRegex(scope["id"], "^files-[0-9a-f]{16}$")
        self.assertEqual(scope["id"], self.key)
        self.assertEqual(list(scope["files"]), sorted(self.files))
        self.assertNotIn("Section", str(config))
        host.change(
            {
                "op": "plan",
                "rev": 0,
                "project": self.project,
                "title": "Test",
                "brief": "Inspect both data files.",
            }
        )
        card = host.change({**self.add, "planRev": 1})
        view = inspect(card)
        self.assertEqual(view["files"], self.files)
        self.assertIn("no build or code execution", view["context"])
        self.assertEqual(view["scope"], scope)
        self.assertIn(
            "docs/guide.md", host.read(f"/api/commits/{card['id']}")[0]["paths"]
        )
        view = self.execute(
            card,
            [
                {"path": "web/ui.json", "before": "1", "after": "2"},
                {
                    "path": "docs/guide.md",
                    "before": "Section",
                    "after": "Updated section",
                },
            ],
        )
        t = view["task"]
        self.assertEqual(t["stage"], "Review")
        self.assertTrue(view["review"]["passed"])
        self.assertIn("no build", view["review"]["summary"])
        self.assertEqual(host.milestone(self.project)["tasks"][0]["passed"], 3)
        done = host.change(
            {"op": "accept", "id": t["id"], "rev": t["rev"], "oid": t["commit"]}
        )
        self.assertEqual(host.download(t["id"], t["commit"]), view["review"]["diff"])
        summary = host.milestone(self.project)
        self.assertEqual(summary["done"], 1)
        self.assertEqual(summary["tasks"][0]["files"], ["docs/guide.md", "web/ui.json"])
        child = host.change(
            {"op": "fork", "id": done["id"], "rev": done["rev"], "text": "Recheck"}
        )
        self.assertEqual(child["base"], t["commit"])
        follow = self.execute(child)
        self.assertEqual(follow["task"]["stage"], "Review")
        self.assertEqual(follow["files"]["web/ui.json"], '{"x":2}\n')
        self.assertNotIn("Inspect both data files.", follow["context"])
        self.assertEqual(summary, host.milestone(self.project, summary["id"]))

    def test_changing_selected_paths_at_same_pin_keeps_history_but_requires_new_consent(
        self,
    ):
        old = host.change(self.add)
        replacement = {"docs/new.md": "Replacement\n"}
        host.PROJECT_BUNDLES[self.project]["files"] = replacement
        with self.assertRaises(ValueError):
            host.change(self.add)
        with self.assertRaises(ValueError):
            host.change(board.cli(["start", str(old["id"]), "0", "--confirm-cloud"]))
        self.assertEqual(inspect(old)["files"], self.files)
        self.assertNotIn("Replacement", inspect(old)["context"])
        new = host.change(board.cli(["add", self.project, "Fresh"]))
        self.assertNotEqual(new["scope"], self.key)
        self.assertEqual(inspect(new)["files"], replacement)
        self.assertEqual(inspect(old)["scope"]["files"], sorted(self.files))
        with self.assertRaises(ValueError):
            git_project.verify(host.DB.parent, new, self.files)
        with self.assertRaises(ValueError):
            host.change(
                {
                    **board.cli(["start", str(new["id"]), "0", "--confirm-cloud"]),
                    "expectedScope": self.key,
                }
            )

    def test_static_findings_and_invalid_edit(self):
        self.files.update(
            {
                "web/ui.json": "NaN\n",
                "web/Cargo.toml": "[bad\n",
                "docs/guide.md": "<<<<<<< incoming\n",
            }
        )
        host.PROJECT_BUNDLES[self.project]["files"] = self.files
        result = self.execute(host.change(self.add))
        self.assertEqual(result["task"]["stage"], "Review")
        self.assertFalse(any(t["pass"] for t in result["review"]["tests"]))
        self.assertFalse(result["review"]["commit"])
        edit = self.execute(
            host.change(self.add),
            [{"path": "web/ui.json", "before": "NaN", "after": "{"}],
        )
        self.assertEqual(edit["task"]["stage"], "Blocked")
        self.assertFalse(edit["task"]["commit"])

    def test_static_profile_byte_limit_includes_paths(self):
        limit = 13_000 - sum(map(len, self.files))
        files = dict.fromkeys(self.files, "")
        files["docs/guide.md"] = "x" * limit
        self.assertTrue(host.valid_edit(self.project, files, self.key))
        files["docs/guide.md"] += "x"
        self.assertFalse(host.valid_edit(self.project, files, self.key))


class RangeTasks(unittest.TestCase):
    def setUp(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(host, "DB", tmp / "db"))
        self.enterContext(
            patch.dict(os.environ, RELAY_BUILD_TOOLS="", RELAY_CODEX_SOCKET="")
        )
        self.files = {
            "src/ui.ts": "// unrelated 桜\n" * 3700
            + "const top = 12;\n// unseen neighbor\nconst bottom = 12;\n// trailing note\n",
            "settings.json": '{"bottom":12}\n',
        }
        self.bundle = {
            "project": "Columns",
            "revision": PIN,
            "profile": "ranges",
            "files": self.files,
            "references": {"lib/hint.ts": "const preferred = 24;\n"},
        }
        self.enterContext(
            patch.object(host, "PROJECT_BUNDLES", {"Columns": self.bundle})
        )
        self.enterContext(patch.object(host, "SOURCE", None))
        host.init()
        self.read = {"action": "read", "path": "src/ui.ts:3703", "end": 3703}
        self.edit = {"path": "src/ui.ts", "line": 3703, "before": "12", "after": "24"}
        self.finish = {"action": "finish", "summary": "Updated the lower bound."}

    def execute(self, steps, repo=False, card=None, repair=False):
        flags = ["--repository"] if repo else []
        card = card or host.change(
            board.cli(["add", "Columns", "Adjust lower bound", *flags])
        )
        tid = card["id"]
        if card.get("paused"):
            start = self.resume_request(card, *flags)
        else:
            start = board.cli(
                ["start", str(tid), str(card["rev"]), "--confirm-cloud", *flags]
            )
            start["edit"] = True
        with patch.object(host.threading, "Thread"):
            host.change({**start, "repair": repair})
        with board.read() as c:
            run = board.last_start(c, tid)
        with patch.object(
            host, "completion", side_effect=map(json.dumps, steps)
        ) as worker:
            host.work(tid, run)
        self.prompts = [call.args[1]["input"] for call in worker.call_args_list]
        for prompt in self.prompts:
            self.assertLessEqual(len(prompt.encode()), 20_000)
            for hidden in ("unrelated 桜", "unseen neighbor", "trailing note"):
                self.assertNotIn(hidden, prompt)
        return inspect(card)

    def test_two_files_only_complete_reads_then_review_and_fork(self):
        second = {"path": "settings.json", "line": 1, "before": "12", "after": "24"}
        v = self.execute(
            [
                {"action": "search", "query": "const bottom"},
                self.read,
                {"action": "read", "path": "settings.json:1"},
                {"action": "patch", "edits": [self.edit, second]},
                self.finish,
            ],
            repo=True,
        )
        self.assertIn("src/ui.ts", self.prompts[0])
        self.assertNotIn("const bottom", self.prompts[0])
        self.assertIn("src/ui.ts:3703", self.prompts[2])
        t = v["task"]
        self.assertEqual(t["stage"], "Review", v["events"][-1])
        self.assertTrue(t["commit"])
        self.assertEqual(
            v["files"]["src/ui.ts"],
            self.files["src/ui.ts"].replace("bottom = 12", "bottom = 24"),
        )
        self.assertEqual(len(v["review"]["patches"]), 2)
        self.assertIn("unseen neighbor", v["review"]["diff"])
        self.assertEqual(
            board.cli_request(["read", str(t["id"]), "settings.json:1"])
            .split(": ", 1)[1]
            .strip(),
            '{"bottom":24}',
        )
        child = host.change(
            {"op": "fork", "id": t["id"], "rev": t["rev"], "text": "Follow up"}
        )
        blocked = self.execute(
            [{"action": "replace", **self.edit, "before": "24", "after": "36"}],
            True,
            child,
        )
        self.assertEqual(blocked["task"]["stage"], "Blocked")

    def resume_request(self, card, *flags):
        return board.cli(
            [
                "resume",
                str(card["id"]),
                str(card["rev"]),
                "--budget",
                "12",
                "--confirm-cloud",
                "--edit",
                *flags,
            ]
        )

    def test_resume_reconfirms_scope_and_cloud_before_reusing_progress(self):
        summary = "Next inspect the lower bound"
        t = self.execute(
            [self.read, {"action": "pause", "summary": summary}], repo=True
        )["task"]
        self.assertTrue(t["paused"])
        request = self.resume_request(t, "--repository")
        with patch.object(host.threading, "Thread") as thread:
            for invalid in [
                {"expectedLive": True},
                {"confirm": False},
                {"edit": False},
                {"expectedScope": "markdown"},
                {"expectedRepository": "0" * 64},
                {"rev": t["rev"] - 1},
            ]:
                with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                    host.change({**request, **invalid})
            thread.assert_not_called()
        v = self.execute(
            [self.read, {"action": "replace", **self.edit}, self.finish],
            repo=True,
            card=t,
        )
        self.assertIn(summary, self.prompts[0])
        self.assertEqual(v["task"]["budget"], 12)
        self.assertFalse(v["task"]["paused"])
        self.assertEqual(v["task"]["stage"], "Review", v["events"][-1])
        self.assertTrue(v["task"]["commit"])

    def test_long_run_keeps_early_short_reads_when_they_fit(self):
        t = self.execute([{"action": "pause", "summary": "Check each setting"}])["task"]
        other = {"action": "read", "path": "settings.json:1"}
        v = self.execute(
            [self.read]
            + [other] * 7
            + [{"action": "replace", **self.edit}, self.finish],
            card=t,
        )
        self.assertEqual(v["task"]["stage"], "Review")
        # The first read is over 12 activity events back but only a few bytes.
        self.assertIn("const bottom = 12;", self.prompts[-2])
        self.assertIn("Resumed", self.prompts[-2])
        self.assertIn("Updated src/ui.ts", self.prompts[-1])

    def test_resuming_does_not_restore_prior_line_grants(self):
        v = self.execute(
            [self.read, {"action": "pause", "summary": "Update the value"}]
        )
        self.assertTrue(v["task"]["paused"])
        result = self.execute(
            [{"action": "replace", **self.edit}, self.finish], card=v["task"]
        )
        self.assertEqual(result["task"]["stage"], "Blocked")
        self.assertFalse(result["task"]["paused"])
        self.assertEqual(result["files"], self.files)
        self.assertFalse(result["task"]["commit"])

    def test_search_or_claimed_lines_never_authorize_a_write(self):
        for first, edit in [
            ({"action": "search", "query": "const bottom"}, self.edit),
            (self.read, {**self.edit, "line": 3701}),
            (self.read, {**self.edit, "before": "12;\n// trailing note"}),
            (self.read, {**self.edit, "line": 0}),
        ]:
            v = self.execute(
                [
                    first,
                    {"action": "replace", "visible": [3701, 3703, 3704], **edit},
                    self.finish,
                ]
            )
            self.assertEqual(v["task"]["stage"], "Blocked")
            self.assertEqual(v["files"], self.files)
            self.assertFalse(v["task"]["commit"])

    def test_mismatch_repair_and_read_expiry_after_a_change(self):
        change = {"action": "replace", **self.edit}
        v = self.execute(
            [self.read, {**change, "before": "incorrect"}, change, self.finish],
            repair=True,
        )
        self.assertEqual(v["task"]["stage"], "Review", v["events"][-1])
        self.assertEqual(sum(e["kind"] == "repair" for e in v["events"]), 1)
        again = {**change, "before": "24", "after": "36"}
        blocked = self.execute([self.read, change, again, self.finish])
        self.assertEqual(blocked["task"]["stage"], "Blocked")
        self.assertFalse(blocked["task"]["commit"])
        updated = self.execute([self.read, change, self.read, again, self.finish])
        self.assertEqual(updated["task"]["stage"], "Review", updated["events"][-1])
        self.assertIn("bottom = 36", updated["files"]["src/ui.ts"])

    def test_failed_json_check_allows_a_fresh_read_before_repair(self):
        read = {"action": "read", "path": "settings.json:1"}
        first = {
            "action": "replace",
            "path": "settings.json",
            "line": 1,
            "before": "12",
            "after": "NaN",
        }
        fixed = {**first, "before": "NaN", "after": "24"}
        v = self.execute(
            [read, first, self.finish, read, fixed, self.finish], repair=True
        )
        self.assertEqual(v["task"]["stage"], "Review", v["events"][-1])
        self.assertEqual(v["task"]["turn"], 6)
        self.assertIn("Read the changed lines", self.prompts[3])
        self.assertIn("Invalid or deeply nested JSON", self.prompts[3])
        self.assertEqual(v["files"]["settings.json"], '{"bottom":24}\n')
        self.assertTrue(v["review"]["passed"])

    def test_read_only_reference_and_second_unseen_file_are_never_writable(self):
        for other in [
            {"path": "lib/hint.ts", "line": 1, "before": "24", "after": "48"},
            {"path": "settings.json", "line": 1, "before": "12", "after": "48"},
        ]:
            v = self.execute(
                [
                    self.read,
                    {"action": "read", "path": "lib/hint.ts"},
                    {"action": "patch", "edits": [self.edit, other]},
                    self.finish,
                ],
                repo=True,
                repair=True,
            )
            self.assertEqual(v["task"]["stage"], "Blocked")
            self.assertEqual(v["files"], self.files)
            self.assertFalse(any(e["kind"] == "repair" for e in v["events"]))

    def test_profile_rotation_and_growth_cannot_silently_widen_access(self):
        size = sum(len(k) + len(v.encode()) for k, v in self.files.items())
        self.files["src/ui.ts"] += "x" * (128 * 1024 - size)
        task = host.change(board.cli(["add", "Columns", "Bound the edit"]))
        rejected = self.execute(
            [self.read, {"action": "replace", **self.edit, "after": "123"}, self.finish]
        )
        self.assertEqual(rejected["task"]["stage"], "Blocked")
        self.assertEqual(rejected["files"], self.files)
        self.bundle["profile"] = "files"
        self.bundle["files"] = {k: "small" for k in self.files}
        with (
            patch.object(host.threading, "Thread") as thread,
            self.assertRaises(ValueError),
        ):
            host.change(board.cli(["start", str(task["id"]), "0", "--confirm-cloud"]))
        thread.assert_not_called()
