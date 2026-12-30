"""Complete a detached Git check against a disposable board and a fake Codex."""

import json
import os
import sqlite3
import subprocess
import tempfile
import unittest
from contextlib import closing, nullcontext
from pathlib import Path
from unittest.mock import Mock, patch
from uuid import uuid4

import adapters
import board_fixture as board
import codex_rpc
import git_project
import host
import worker_pipe
from test_retrieval import action, view

PROJECT = "Sample"
LESSON = "Check the JSON after updating the delay."


def edit(before, after):
    return {
        "action": "replace",
        "path": "config.json",
        "before": before,
        "after": after,
    }


def finish(lesson=LESSON):
    return {"action": "finish", "summary": "Changed the delay.", "lesson": lesson}


class Completion(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(host, "DB", root / "board.db"))
        self.enterContext(patch.object(adapters, "_CACHE", {}))
        self.enterContext(
            patch.dict(
                os.environ,
                RELAY_CODEX_SOCKET="",
                RELAY_MATRIX_SOCKET=str(root / "offline"),
                RELAY_SUBQ_URL="",
                RELAY_STRATA="mock",
                RELAY_EMBED_URL="",
            )
        )
        self.client = Mock()
        self.client.models.return_value = [dict(m, live=True) for m in adapters.astra()]
        self.enterContext(
            patch.object(codex_rpc, "connect", return_value=nullcontext(self.client))
        )
        os.environ["RELAY_CODEX_SOCKET"] = str(root / "codex.sock")
        bundle = {
            "project": PROJECT,
            "profile": "files",
            "revision": "a" * 40,
            "files": {"config.json": '{"delay":1}\n'},
        }
        self.enterContext(patch.object(host, "PROJECT_BUNDLES", {PROJECT: bundle}))
        host.init()
        self.card = host.change(host.cli(["add", PROJECT, "Adjust the delay"]))
        self.tid = self.card["id"]
        self.repo = git_project.task_repository(root, self.card)
        self.run_id = self.launch(self.card)
        self.ref = git_project.review_ref(self.tid, self.run_id)

    def launch(self, card, op="start"):
        with patch.object(host.threading, "Thread"):
            action(
                card,
                op,
                confirm=True,
                edit=True,
                repair=True,
                expectedLive=True,
                expectedScope=self.card["scope"],
                session="save" if op == "start" else "continue",
            )
        with host.transaction() as db:
            return host.last_start(db, self.tid)

    def drive(self, *steps, expected_turn=None):
        thread = str(uuid4())
        replies = [(json.dumps(step), thread, str(uuid4())) for step in steps]
        self.client.saved_turn.side_effect = replies
        host.work(self.tid, self.run_id)
        detail = view(self.card)
        calls = self.client.saved_turn.call_args_list
        self.assertEqual(len(calls), len(steps))
        for call, previous in zip(calls[1:], replies[:-1], strict=True):
            self.assertEqual(
                (call.kwargs["thread_id"], call.kwargs["last_turn"]), previous[1:]
            )
        with host.transaction() as db:
            head = db.execute(
                "SELECT thread, turn, turns FROM codex_sessions WHERE task=?",
                (self.tid,),
            ).fetchone()
        self.assertEqual(
            tuple(head), (thread, expected_turn or replies[-1][2], len(steps))
        )
        return detail

    def refs(self):
        return git_project.git(
            self.repo, "for-each-ref", "--format=%(refname) %(objectname)", "refs/relay"
        ).splitlines()

    def assert_effects(self, detail, reason, *, receipt=False, lesson=False):
        with host.transaction() as db:
            rows = list(db.execute("SELECT run,result FROM git_reviews"))
            self.assertEqual(
                [(r[0], json.loads(r[1])) for r in rows],
                [(self.run_id, detail["review"])] if receipt else [],
            )
            self.assertEqual(
                [r[0] for r in db.execute("SELECT text FROM lessons")],
                [LESSON] if lesson else [],
            )
            sources = db.execute(
                "SELECT run,checks,passed,accepted FROM lesson_sources"
            )
            self.assertEqual(
                [tuple(r) for r in sources],
                [(self.run_id, 1, 1, None)] if lesson else [],
            )
            self.assertFalse(db.execute("SELECT 1 FROM matrix_runs").fetchone())
        suggestions = [e["text"] for e in detail["events"] if e["kind"] == "suggestion"]
        self.assertEqual(suggestions, [LESSON] if lesson else [])
        (preview,) = detail["previews"]
        self.assertEqual(preview["channel"], "Matrix")
        self.assertEqual(preview["delivery"], "queued")
        data = json.loads(preview["data"])
        self.assertEqual(set(data), {"ID", "Project", "Reason"})
        self.assertEqual((data["Project"], data["Reason"]), (PROJECT, reason))

    def test_interruption_retries_busy_admission_without_holding_the_queue(self):
        action = host.worker_action
        attempts = []

        def busy(command, request):
            self.assertFalse(host.WORKER_LOCK.locked())
            attempts.append(command)
            if len(attempts) <= 4:
                raise subprocess.CalledProcessError(75, command)
            return action(command, request)

        with patch.object(host, "worker_action", side_effect=busy):
            host.interrupt_run("failed", self.tid, run=self.run_id, error="OSError")
        self.assertEqual(attempts, ["interrupt"] * 5)
        self.assert_effects(view(self.card), "Intervention required")

    def test_git_readers_release_sqlite_before_contacting_git(self):
        def check(*args):
            with closing(sqlite3.connect(host.DB, timeout=0)) as db:
                db.execute("BEGIN EXCLUSIVE")

        with (
            patch.object(git_project, "history", side_effect=check) as history,
            patch.object(git_project, "approved_patch", side_effect=check) as download,
        ):
            host.read(f"/api/commits/{self.tid}")
            host.download(self.tid, "a" * 40)
        history.assert_called_once()
        download.assert_called_once()

    def test_lost_interruption_reply_wakes_sender_without_requeuing(self):
        invoke = host.invoke

        def drop_first(command, data, **kwargs):
            result = invoke(command, data, **kwargs)
            if command[-1] == "interrupt" and result["notify"]:
                raise OSError("lost reply after commit")
            return result

        with (
            patch.object(host, "invoke", side_effect=drop_first),
            patch.object(host.ALERTS, "set") as wake,
        ):
            task = host.interrupt_run("pause", self.tid, run=self.run_id)
        self.assertTrue(task["paused"])
        wake.assert_called_once_with()
        self.assert_effects(view(self.card), "Intervention required")

    def test_history_and_checkpoint_roll_back_if_evidence_cannot_commit(self):
        with board.write() as db:
            db.execute("""CREATE TRIGGER reject_evidence BEFORE INSERT ON events
                WHEN NEW.kind='evidence' BEGIN SELECT RAISE(ABORT,'test'); END""")
        self.client.saved_turn.return_value = (
            '{"action":"history"}',
            str(uuid4()),
            str(uuid4()),
        )
        host.work(self.tid, self.run_id)
        detail = view(self.card)
        self.assertEqual(detail["task"]["stage"], "Blocked")
        with host.transaction() as db:
            self.assertIsNone(host.session_head(db, self.tid))
        self.assertFalse(
            {"history", "evidence"} & {e["kind"] for e in detail["events"]}
        )
        self.assert_effects(detail, "Intervention required")

    def test_guide_during_history_discards_observation_and_unconfirmed_turn(self):
        def steer(_task):
            action(
                view(self.card)["task"], "guide", text="Stop after checking the config."
            )
            return "superseded result"

        thread = str(uuid4())
        accepted = str(uuid4())
        self.client.saved_turn.side_effect = [
            ('{"action":"history"}', thread, str(uuid4())),
            ('{"action":"pause","summary":"Awaiting direction."}', thread, accepted),
        ]
        with patch.object(host, "commit_summary", side_effect=steer) as history:
            host.work(self.tid, self.run_id)
        history.assert_called_once()
        detail = view(self.card)
        self.assertTrue(detail["task"]["paused"])
        self.assertNotIn("superseded result", json.dumps(detail))
        self.assertIn("Direction changed", json.dumps(detail["events"]))
        self.assertNotIn("history", [e["kind"] for e in detail["events"]])
        with host.transaction() as db:
            head = host.session_head(db, self.tid)
            self.assertEqual((head["turns"], head["turn"]), (1, accepted))
        self.assert_effects(detail, "Intervention required")

    def test_stop_and_resume_during_checks_leave_replacement_untouched(self):
        verify = git_project.verify

        def restart(*args, **kwargs):
            result = verify(*args, **kwargs)
            paused = action(view(self.card)["task"], "stop")
            self.launch(paused, "resume")
            return result

        with patch.object(git_project, "verify", side_effect=restart):
            detail = self.drive(edit("1", "2"), finish())
        self.assertEqual(detail["task"]["stage"], "Working")
        self.assertEqual(detail["session"]["mode"], "fork")
        self.assertFalse(detail["previews"])
        self.assertFalse(self.refs())
        with host.transaction() as db:
            self.assertGreater(host.last_start(db, self.tid), self.run_id)
            self.assertEqual(
                db.execute("SELECT task FROM matrix_runs").fetchone()[0], self.tid
            )
            for table in ("git_reviews", "lessons"):
                self.assertFalse(db.execute(f"SELECT 1 FROM {table}").fetchone())

    def test_git_preparation_keeps_stop_available_until_final_write(self):
        exchange = worker_pipe.exchange
        phases = []

        def intercept(proc, payload, timeout=None):
            if "repo" in payload and "result" in payload:
                phases.append(("prepare", timeout, host.WORKER_LOCK.locked()))
                response = exchange(proc, payload, timeout)
                if not host.WORKER_LOCK.locked():
                    action(view(self.card)["task"], "stop")
                return response
            if payload == {"state": "ready"}:
                phases.append(("publish", timeout, host.WORKER_LOCK.locked()))
            return exchange(proc, payload, timeout)

        with patch.object(worker_pipe, "exchange", side_effect=intercept):
            detail = self.drive(edit("1", "2"), finish())
        self.assertEqual(phases, [("prepare", 30, False), ("publish", None, True)])
        self.assertTrue(detail["task"]["paused"])
        self.assertFalse(self.refs())
        self.assertFalse(detail["review"])

    def test_guide_during_checks_blocks_the_old_edit(self):
        verify = git_project.verify

        def steer(*args, **kwargs):
            result = verify(*args, **kwargs)
            action(view(self.card)["task"], "guide", text="Use seconds instead.")
            return result

        with patch.object(git_project, "verify", side_effect=steer):
            detail = self.drive(edit("1", "2"), finish())
        self.assertEqual(detail["task"]["stage"], "Blocked")
        self.assertIn("Direction changed", detail["events"][-1]["text"])
        self.assertFalse(self.refs())
        self.assert_effects(detail, "Intervention required")

    def repair(self, replacement):
        detail = self.drive(
            edit("1", "bad"),
            finish("Discard this suggestion."),
            edit("bad", replacement),
            finish(),
        )
        kinds = [e["kind"] for e in detail["events"]]
        self.assertEqual(kinds.count("repair"), 1)
        self.assertEqual(kinds.count("testing"), 2)
        return detail

    def test_repair_publishes_only_the_passing_attempt(self):
        detail = self.repair("2")
        self.assertEqual(detail["task"]["stage"], "Review")
        self.assertTrue(detail["review"]["passed"])
        self.assertEqual(
            self.refs(),
            [f"{self.ref} {detail['task']['commit']}"],
        )
        self.assert_effects(detail, "Testing requested", receipt=True, lesson=True)

    def test_failed_repair_retains_one_report_without_a_suggestion(self):
        detail = self.repair("still_bad")
        self.assertEqual(detail["task"]["stage"], "Blocked")
        self.assertFalse(detail["review"]["passed"])
        self.assertFalse(self.refs())
        self.assert_effects(detail, "Intervention required", receipt=True)

    def assert_publish_failed(self, expected_turn=None):
        detail = self.drive(edit("1", "2"), finish(), expected_turn=expected_turn)
        self.assertEqual(detail["task"]["stage"], "Blocked")
        self.assertFalse(detail["task"].get("commit"))
        self.assertIsNone(detail["review"])
        self.assertFalse(
            {"checks", "suggestion"} & {e["kind"] for e in detail["events"]}
        )
        self.assert_effects(detail, "Intervention required")

    def assert_stale_snapshot(self, sql, value, *, expected_turn=None):
        verify = git_project.verify

        def replace(*args, **kwargs):
            result = verify(*args, **kwargs)
            # Change one verified input without bumping the task revision.
            with board.write() as db:
                db.execute(sql, (value, self.tid))
            return result

        with patch.object(git_project, "verify", side_effect=replace):
            self.assert_publish_failed(expected_turn)
        self.assertFalse(self.refs())

    def test_file_change_without_new_revision_rejects_verified_tree(self):
        updated = {"config.json": '{"delay":3}\n'}
        self.assert_stale_snapshot(
            "UPDATE tasks SET files=? WHERE id=?", json.dumps(updated)
        )
        self.assertEqual(view(self.card)["files"], updated)

    def test_new_codex_turn_without_new_revision_rejects_verified_tree(self):
        turn = str(uuid4())
        self.assert_stale_snapshot(
            "UPDATE codex_sessions SET turn=? WHERE task=?", turn, expected_turn=turn
        )

    def test_late_sql_failure_rolls_back_receipt_lesson_alert_and_pin(self):
        with board.write() as db:
            db.execute("""CREATE TRIGGER reject_evidence BEFORE INSERT ON lesson_sources
                BEGIN SELECT RAISE(ABORT,'fixture'); END""")
        self.assert_publish_failed()
        self.assertFalse(self.refs())

    def test_ref_conflict_preserves_old_pin_and_rolls_back_review(self):
        git_project.git(self.repo, "update-ref", self.ref, self.card["base"])
        self.assert_publish_failed()
        self.assertEqual(self.refs(), [f"{self.ref} {self.card['base']}"])
