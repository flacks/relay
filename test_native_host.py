"""Black-box tests for the shipped board. No provider or sender credentials."""

import concurrent.futures
import gzip
import http.client
import json
import os
import select
import shutil
import socket
import sqlite3
import struct
import subprocess
import tempfile
import threading
import time
import unittest
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parent


class NativeHost(unittest.TestCase):
    def test_production_does_not_seed_or_create_fixtures(self):
        self.env.pop("RELAY_DEMO")
        self.start()
        self.assertEqual(self.api("settings")["projects"], [])
        self.assertEqual(self.api("board"), [])
        self.assertEqual(self.api("peek"), {"tasks": []})
        self.api("cli", ["add", "Cadence", "Invisible task"], 409)
        self.api("action", dict(op="add", project="Sundial", text="Invisible task"), 409)
        self.stop()
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM tasks").fetchone(), (0,))
        self.env["RELAY_DEMO"] = "1"
        self.start()
        self.assertEqual({c["project"] for c in self.api("board")},
                         {"Sundial", "Fieldnotes", "Canopy"})

    def test_production_hides_demo_history_without_erasing_or_hiding_real_work(self):
        project = "Sundial Tools"
        projects = self.base / "projects"
        projects.mkdir()
        (projects / "relay-project-real").write_text(json.dumps(dict(
            project=project, revision="a" * 40, profile="files", files={"README.md": "Project\n"},
        )))
        self.env["RELAY_PROJECTS_DIR"] = str(projects)
        self.start()
        example = next(card for card in self.api("board") if card["project"] == "Sundial")
        self.api("cli", ["add", "Cadence", "Saved demo"])
        real = self.api("cli", ["add", project, "Review docs"])
        for card in (example, real):
            self.api("action", dict(op="learn", id=card["id"], rev=card["rev"], text="Check the guide"))
        self.stop()
        with closing(sqlite3.connect(self.db)) as db, db:
            for card in (example, real):
                db.execute("INSERT INTO task_guides VALUES(?, 'sample', ?)", (card["id"], json.dumps(
                    dict(line=1, end=1, text="Guide excerpt"))))
                db.execute("INSERT INTO guide_feedback(task,skill,rating) VALUES(?, 'sample', 'helpful')",
                           (card["id"],))
            # Simulate older work from a machine with both build fixtures enabled.
            for name in ("Folio", "Parcel"):
                key = db.execute("INSERT INTO tasks(files) VALUES('{}')").lastrowid
                db.execute("UPDATE tasks SET data=? WHERE id=?",
                           (json.dumps(dict(example, id=key, project=name)), key))
        self.env["RELAY_DEMO"] = "true"  # Only the exact value 1 enables examples.
        self.env["RELAY_TERMINAL_PROJECT"] = "Sundial"
        self.start()
        settings = self.api("settings")
        self.assertEqual(settings["projects"], [project])
        for rows in (self.api("board"), self.api("peek")["tasks"], settings["skills"],
                     settings["guideFeedback"], self.api("cli", ["feedback"]), self.api("cli", ["skills"])):
            self.assertEqual([row["project"] for row in rows], [project])
        self.assertEqual(self.api("cli", ["skills", "Sundial"]), [])
        self.api("terminal", dict(op="claim", project="Sundial", id=example["id"],
                                  rev=example["rev"], owner="a" * 64), 409)
        self.assertEqual(self.api(f"task/{example['id']}")["task"]["title"], example["title"])
        self.assertIn("theme.css", self.api("cli", ["files", str(example["id"])]))
        self.api("action", dict(op="fork", id=example["id"], rev=example["rev"], text="Hidden copy"), 409)
        self.stop()
        del self.env["RELAY_PROJECTS_DIR"]
        self.start()
        self.assertEqual(self.api("settings")["projects"], [])
        self.assertEqual([card["id"] for card in self.api("board")], [real["id"]])
        self.stop()
        self.env["RELAY_DEMO"] = "1"
        self.start()
        self.assertEqual(len(self.api("board")), 7)
        self.assertEqual(len(self.api("settings")["skills"]), 2)

    def terminal_task(self):
        self.env["RELAY_TERMINAL_PROJECT"] = "Cadence"
        self.start()
        task = self.api(
            "action", {"op": "add", "project": "Cadence", "text": "Test terminal"}
        )
        return {"project": "Cadence", "id": task["id"], "owner": "b" * 64}, task["rev"]

    def test_terminal_project_list_requires_matching_task_for_every_operation(self):
        self.env.update(
            RELAY_TERMINAL_PROJECT="Canopy",
            RELAY_TERMINAL_PROJECTS=json.dumps(["Sundial", "Fieldnotes"]),
        )
        self.start()
        for project in ("Sundial", "Fieldnotes", "Canopy"):
            task = self.api(
                "action", {"op": "add", "project": project, "text": "Check"}
            )
            key = {"project": project, "id": task["id"], "owner": "b" * 64}
            if project == "Canopy":
                self.api("terminal", dict(key, op="status"), 409)
                self.api("terminal", dict(key, op="claim", rev=task["rev"]), 409)
                continue
            other = "Fieldnotes" if project == "Sundial" else "Sundial"
            crossed = dict(key, project=other)
            self.api("terminal", dict(crossed, op="status"), 409)
            self.api("terminal", dict(crossed, op="claim", rev=task["rev"]), 409)
            own = self.api("terminal", dict(key, op="status"))
            claim = self.api("terminal", dict(key, op="claim", rev=own["rev"]))
            note = {"op": "checkpoint", "rev": claim["rev"], "text": "Checked"}
            self.api("terminal", dict(crossed, **note), 409)
            saved = self.api("terminal", dict(key, **note))
            self.assertEqual(
                (saved["project"], saved["progress"]), (project, "Checked")
            )

    def test_terminal_project_list_fails_closed_without_legacy_fallback(self):
        key, rev = self.terminal_task()
        self.stop()
        for raw in (
            "",
            "[]",
            "Cadence",
            '["cadence"]',
            '["Cadence",""]',
            '["Cadence"," "]',
            '["Cadence",null]',
            '["Cadence","Cadence"]',
        ):
            with self.subTest(raw=raw):
                self.env["RELAY_TERMINAL_PROJECTS"] = raw
                self.start()
                try:
                    self.api("terminal", dict(key, op="status"), 409)
                    self.api("terminal", dict(key, op="claim", rev=rev), 409)
                finally:
                    self.stop()

    def test_terminal_locator_only_comes_from_local_launcher(self):
        listener = self.enterContext(socket.socket(socket.AF_UNIX))
        path = str(self.base / "history.sock")
        marker = self.base / "active"
        self.env.update(
            RELAY_TERMINAL_MARKER=str(marker),
            RELAY_PERSONAL_SOCKET=path,
            RELAY_TERMINAL_PROJECTS=json.dumps(["Relay", "Tesseract"]),
        )
        listener.bind(path)
        listener.listen()
        listener.settimeout(5)
        self.start()

        def history():
            with listener.accept()[0] as conn, conn.makefile("rb") as f:
                self.assertEqual(json.loads(f.readline()), {"op": "list"})
                conn.sendall(
                    b'{"threads":[],"shared":"spoof","sharedProject":"spoof"}\n'
                )

        def check(expected, project=""):
            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as p:
                future = p.submit(history)
                data = self.api("codex", {"op": "list"})
                future.result()
            self.assertTrue(data["sharing"])
            self.assertEqual(data["shared"], expected)
            self.assertEqual(data["sharedProject"], project)

        check("")
        token = "a" * 32
        for invalid in (
            "",
            "https://example.org",
            "b" * 33,
            "a" * 31 + "?",
            "A" * 32 + "\nTesseract",
            token + "\n",
            token + "\nTesseract\n",
            token + "\nTesseract\nRelay code",
            token + "\nUnknown",
            token + "\ntesseract",
            token + "\nTesseract ",
        ):
            marker.write_text(invalid)
            check("")
        marker.write_text(token)
        check(token)
        for project in ("Tesseract", "Relay"):
            marker.write_text(f"{token}\n{project}")
            check(token, project)
        marker.rename(self.base / "saved")
        marker.symlink_to(self.base / "saved")
        check("")

    def test_terminal_help_only_delivers_project_and_reason_once(self):
        key, rev = self.terminal_task()
        self.stop()
        key["project"] = "Relay"
        with closing(sqlite3.connect(self.db)) as db:
            db.execute(
                "UPDATE tasks SET data=json_set(data,'$.project',?,'$.scope','session') WHERE id=?",
                (key["project"], key["id"]),
            )
            db.commit()
        path = str(self.base / "matrix.sock")
        self.env.update(RELAY_MATRIX_SOCKET=path, RELAY_TERMINAL_PROJECT=key["project"])
        listener = self.enterContext(socket.socket(socket.AF_UNIX))
        listener.bind(path)
        listener.listen()
        listener.settimeout(6)
        self.start()
        claim = self.api("terminal", dict(key, op="claim", rev=rev))
        req = dict(key, op="help", rev=claim["rev"], text="Private question")
        self.api("terminal", req)
        with listener.accept()[0] as conn, conn.makefile("rb") as f:
            data = json.loads(f.readline())
            conn.sendall(b'{"OK":true}\n')
        self.assertRegex(data.pop("ID"), r"^relay-[0-9]+$")
        self.assertEqual(
            data, {"Project": "Relay", "Reason": "Intervention required"}
        )
        self.api("terminal", req, 409)
        self.assertFalse(select.select([listener], [], [], 0.15)[0])

    def test_terminal_claim_concurrency_recovery_and_human_release(self):
        key, rev = self.terminal_task()
        self.assertEqual(self.api("terminal", dict(key, op="status"))["rev"], rev)
        claims = [dict(key, op="claim", rev=rev, owner=k * 64) for k in "ab"]
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            results = list(
                pool.map(lambda req: self.http("/api/terminal", req)[0], claims)
            )
        self.assertEqual(sorted(results), [200, 409])
        owner = dict(key, owner=claims[results.index(200)]["owner"])
        other = dict(key, owner=claims[results.index(409)]["owner"])
        self.stop()
        self.start()
        task = self.api("terminal", dict(owner, op="status"))
        self.assertTrue(task["mine"] and task["claimed"])
        self.assertEqual(task["stage"], "Working")
        self.assertNotIn(owner["owner"], json.dumps(self.api("board")))
        rival = self.api("terminal", dict(other, op="status"))
        self.assertFalse(rival["mine"])
        self.api("terminal", dict(other, op="release", rev=task["rev"]), 409)
        self.api("action", {"op": "start", "id": key["id"], "rev": task["rev"]}, 409)
        release = self.api(
            "action", {"op": "stop", "id": key["id"], "rev": task["rev"]}
        )
        self.assertEqual(release["stage"], "Ready")
        self.assertFalse(release.get("terminal"))
        task = self.api("terminal", dict(other, op="claim", rev=release["rev"]))
        self.api("terminal", dict(owner, op="help", rev=task["rev"], text="Old"), 409)
        self.assertEqual(
            self.api("terminal", dict(other, op="release", rev=task["rev"]))["stage"],
            "Ready",
        )

    def test_terminal_review_round_trip_and_conflicts(self):
        key, rev = self.terminal_task()
        task = self.api("terminal", dict(key, op="claim", rev=rev))
        note = dict(key, op="checkpoint", rev=task["rev"], text="Read the failing test")
        new = self.api("terminal", note)
        self.api("terminal", note, 409)
        self.assertEqual(new["progress"], note["text"])
        guide = self.api(
            "action",
            {
                "op": "guide",
                "id": key["id"],
                "rev": new["rev"],
                "text": "Test a second input",
            },
        )
        report = dict(key, op="review", rev=new["rev"], text="Two inputs checked")
        self.api("terminal", report, 409)
        current = self.api("terminal", dict(key, op="status"))
        self.assertEqual(current["direction"], "Test a second input")
        report["rev"] = guide["rev"]
        reviewed = self.api("terminal", report)
        self.assertEqual(reviewed["stage"], "Review")
        self.assertFalse(reviewed["claimed"] or reviewed["mine"])
        self.api("terminal", report, 409)
        self.api("terminal", dict(key, op="accept", rev=reviewed["rev"]), 409)
        detail = self.api("task/" + str(key["id"]))
        self.assertIsNone(detail["review"])
        self.assertEqual(detail["task"]["progress"], report["text"])
        self.assertEqual(
            [event["kind"] for event in detail["events"]].count("terminal_checkpoint"),
            1,
        )
        done = self.api(
            "action", {"op": "accept", "id": key["id"], "rev": reviewed["rev"]}
        )
        self.assertEqual(done["stage"], "Done")
        self.assertFalse(done["commit"])

    def test_terminal_request_help_and_limits(self):
        key, rev = self.terminal_task()
        request = dict(key, op="claim", rev=rev)
        self.assertEqual(self.http("/api/terminal?bad", request)[0], 403)
        self.assertEqual(self.http("/api/terminal", request, Origin="null")[0], 403)
        for bad in [
            dict(request, project="Relay"),
            dict(request, owner="X" * 64),
            dict(request, notify=True),
            dict(request, op="start"),
            dict(request, text="extra"),
        ]:
            self.api("terminal", bad, 409)
        claim = self.api("terminal", request)
        help_req = dict(
            key, op="help", rev=claim["rev"], text="Need help with a private test"
        )
        for bad in [" ", "a\0b", "Ω" * 1001]:
            self.api("terminal", dict(help_req, text=bad), 409)
        help_task = self.api("terminal", help_req)
        self.assertEqual(help_task["stage"], "Blocked")
        self.api("terminal", help_req, 409)
        with closing(sqlite3.connect(self.db)) as db:
            rows = db.execute(
                "SELECT data FROM previews WHERE channel='Matrix' AND task=?",
                (key["id"],),
            ).fetchall()
            self.assertEqual(len(rows), 1)
            self.assertEqual(set(json.loads(rows[0][0])), {"ID", "Project", "Reason"})
            self.assertNotIn("private", rows[0][0])
            self.assertEqual(
                db.execute("SELECT count(*) FROM matrix_outbox").fetchone()[0], 0
            )
        ready = self.api(
            "action",
            {
                "op": "revise",
                "id": key["id"],
                "rev": help_task["rev"],
                "text": "Use test mode",
            },
        )
        self.assertFalse(ready.get("terminal") or ready["progress"])
        self.assertEqual(
            self.api("terminal", dict(key, op="status"))["direction"], "Use test mode"
        )
        self.stop()
        del self.env["RELAY_TERMINAL_PROJECT"]
        self.start()
        self.api("terminal", dict(key, op="status"), 409)

    @unittest.skipUnless(
        os.getenv("RELAY_TEST_SOURCE") and os.getenv("RELAY_BUILD_TOOLS"),
        "Needs committed source and build manifest",
    )
    def test_terminal_direction_begins_at_the_pinned_fork(self):
        (self.base / "relay-source").write_bytes(
            gzip.compress(Path(os.environ["RELAY_TEST_SOURCE"]).read_bytes())
        )
        project = "Relay"
        self.env.update(
            CREDENTIALS_DIRECTORY=str(self.base),
            RELAY_TERMINAL_PROJECT=project,
            RELAY_BUILD_TOOLS=os.environ.get("RELAY_BUILD_TOOLS", ""),
        )
        self.start()
        card = self.api(
            "action",
            {
                "op": "add",
                "text": "First question",
                "project": project,
                "sourceRev": self.api("settings")["code"],
                "scope": "markdown",
            },
        )
        key = {"project": project, "owner": "a" * 64, "id": card["id"]}
        claim = self.api("terminal", dict(key, op="claim", rev=card["rev"]))
        guide = self.api(
            "action",
            {
                "op": "guide",
                "text": "Only for the parent",
                "id": card["id"],
                "rev": claim["rev"],
            },
        )
        review = self.api(
            "terminal",
            dict(key, op="review", text="Finished the parent", rev=guide["rev"]),
        )
        child = self.api(
            "action",
            {
                "op": "fork",
                "text": "Different question",
                "id": card["id"],
                "rev": review["rev"],
            },
        )
        key["id"] = child["id"]
        self.assertEqual(self.api("terminal", dict(key, op="status"))["direction"], "")
        claim = self.api("terminal", dict(key, op="claim", rev=child["rev"]))
        self.assertEqual(claim["direction"], "")
        self.api(
            "action",
            {
                "op": "guide",
                "text": "Child only",
                "id": child["id"],
                "rev": claim["rev"],
            },
        )
        self.assertEqual(
            self.api("terminal", dict(key, op="status"))["direction"], "Child only"
        )

    @unittest.skipUnless(os.getenv("RELAY_TEST_SOURCE"), "Needs a source bundle")
    def test_session_card_has_no_managed_worktree(self):
        (self.base / "relay-source").write_bytes(
            gzip.compress(Path(os.environ["RELAY_TEST_SOURCE"]).read_bytes())
        )
        self.env.update(
            CREDENTIALS_DIRECTORY=str(self.base),
            RELAY_TERMINAL_PROJECT="Relay",
            RELAY_SESSIONS_SOCKET=str(self.base / "sessions.sock"),
        )
        self.start()
        settings = self.api("settings")
        self.assertEqual(settings["projects"].count("Relay"), 1)
        self.assertFalse({"Relay code", "Relay docs"}.intersection(settings["projects"]))
        card = self.api("action", dict(op="add", project="Relay", scope="session",
                                      text="Plan a change", sourceRev=settings["source"]))
        self.assertEqual(card["stage"], "Ready")
        self.assertEqual(card["base"], "")
        self.assertEqual(card["scope"], "session")
        self.assertEqual(self.api(f"task/{card['id']}")["context"], "")
        self.assertIn("Plan a change", self.api("handoff?project=Relay")["text"])
        action = dict(id=card["id"], rev=card["rev"])
        self.api("action", dict(action, op="start", expectedScope="session"), 409)
        key = dict(project="Relay", owner="a" * 64, id=card["id"])
        claimed = self.api("terminal", dict(key, op="claim", rev=card["rev"]))
        reviewed = self.api("terminal", dict(key, op="review", rev=claimed["rev"], text="Checked"))
        self.assertEqual(reviewed["stage"], "Review")

    def test_codex_disabled_without_socket(self):
        self.start()
        self.assertFalse(self.api("settings")["codex"])
        self.api("codex", {"op": "list"}, 409)

    def test_personal_options_remember_only_confirmed_project_modes(self):
        self.env["RELAY_TERMINAL_PROJECTS"] = json.dumps(["Relay", "Other"])
        listeners = []
        for name in ("RELAY_PERSONAL_OPTIONS_SOCKET", "RELAY_SESSIONS_SOCKET"):
            sock = self.enterContext(socket.socket(socket.AF_UNIX))
            self.env[name] = str(self.base / name)
            sock.bind(self.env[name])
            sock.listen()
            sock.settimeout(8)
            listeners.append(sock)
        key = "b" * 32
        choice = dict(model="gpt-6.3-astra", effort="ultra", speed="fast")
        catalog = dict(
            models=[dict(model=choice["model"], label="Astra", efforts=["medium", "ultra"],
                         speeds=["standard", "fast"], internal="hidden")],
            weekly=dict(available=True, remaining=73, resetsAt=2_000_000_000),
        )
        calls = []

        def reply():
            for index, result in [
                (0, catalog), (0, catalog), (0, catalog), (1, dict(id=key)),
                (0, catalog), (1, dict(error="busy")), (0, catalog),
                (1, dict(ok=True, project="Relay")), (0, catalog),
            ]:
                with listeners[index].accept()[0] as conn, conn.makefile("rb") as f:
                    calls.append(json.loads(f.readline()))
                    conn.sendall(json.dumps(dict(result, private="hidden")).encode() + b"\n")

        worker = threading.Thread(target=reply, daemon=True)
        worker.start()
        self.start()
        options = dict(op="options")
        info = self.api("sessions", options)
        self.assertEqual(info["weekly"], catalog["weekly"])
        self.assertFalse(info["allowYolo"])
        self.assertEqual(info["defaults"], [])
        self.assertNotIn("hidden", json.dumps(info))
        new = dict(op="new", title="Task", project="Relay", choice=choice)
        self.api("sessions", dict(new, choice=dict(choice, speed="ultrafast")), 409)
        self.assertEqual(self.api("sessions", new), {"id": key})
        pref = [dict(project="Relay", choice=choice)]
        self.assertEqual(self.api("sessions", options)["defaults"], pref)
        next_mode = dict(choice, effort="medium", speed="standard")
        turn = dict(op="send", id=key, rev=1, text="sample", choice=next_mode)
        self.api("sessions", dict(turn, yolo=True), 409)
        self.api("sessions", turn, 409)
        self.assertEqual(self.api("sessions", options)["defaults"], pref)
        self.assertEqual(self.api("sessions", turn), {"ok": True})
        self.assertEqual(self.api("sessions", options)["defaults"],
                         [dict(project="Relay", choice=next_mode)])
        worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertEqual(calls[3], new)
        self.assertEqual(calls[5], dict(turn, yolo=False))
        self.assertEqual(calls[7], calls[5])
        self.assertTrue(all(c == options for i, c in enumerate(calls) if i not in (3, 5, 7)))

    def test_new_task_validates_assignment_before_creation(self):
        self.start()
        request = dict(op="add", text="Check the clock", project="Sundial",
                       worker="openai", model="gpt-6.3-astra", speed="fast", effort="ultra")
        before = self.api("board")
        self.api("action", dict(request, speed="ultrafast"), 409)
        self.assertEqual(before, self.api("board"))
        added = self.api("action", request)
        self.assertEqual(added["stage"], "Ready")
        for k in ("worker", "model", "speed", "effort"):
            self.assertEqual(added[k], request[k])
        other = self.api("cli", ["add", "Canopy", "Layout", "--assign",
                                 "strata", "qwen4-35b-a3b"])
        self.assertEqual(other["worker"], "strata")

    def test_personal_sessions_require_distinct_single_use_confirmations(self):
        source, child, turn, newer = [
            f"01234567-89ab-7000-8000-{n:012d}" for n in range(4)
        ]
        session = {
            "id": source,
            "project": "Test",
            "parent": "",
            "title": "Sample",
            "updated": 1,
        }
        done = {"id": turn, "user": "Ask", "assistant": "Answer", "completed": True}
        page = {"id": source, "turns": [done, dict(done, id=newer, completed=False)]}
        sockets = []
        for key in ("RELAY_PERSONAL_SOCKET", "RELAY_PERSONAL_SEND_SOCKET"):
            s = self.enterContext(socket.socket(socket.AF_UNIX))
            self.env[key] = str(self.base / key)
            s.bind(self.env[key])
            s.listen()
            s.settimeout(5)
            sockets.append(s)
        calls = []

        identity = {"id": child, "parent": source, "cutoff": turn}
        fork_row = dict(session, id=child, parent=source)
        child_page = dict(page, id=child, turns=[done])

        def reply():
            for index, response in [
                (0, {"threads": [dict(session, path="private", canSend=True)]}),
                (0, page),
                (0, page),
                (0, page),
                (0, identity),
                (0, identity),
                (0, {"threads": [fork_row]}),
                (0, child_page),
                (0, dict(child_page, turns=[dict(done, id=newer)])),
                (0, dict(identity, parent=newer)),
                (0, dict(identity, cutoff=newer)),
                (0, identity),
                (0, identity),
                (1, {"id": child, "turn": newer}),
                (0, {"threads": [fork_row]}),
            ]:
                with sockets[index].accept()[0] as conn, conn.makefile("rb") as f:
                    calls.append(json.loads(f.readline()))
                    conn.sendall(
                        json.dumps(dict(response, private="hidden")).encode() + b"\n"
                    )

        worker = threading.Thread(target=reply, daemon=True)
        worker.start()
        self.start()
        self.assertTrue(self.api("settings")["codex"])
        board = self.api("board")
        self.assertFalse(select.select(sockets, [], [], 0)[0])
        self.assertEqual(self.http("/api/codex?x", {"op": "list"})[0], 403)
        self.assertEqual(self.http("/api/codex", {"op": "list"}, Origin="null")[0], 403)
        for bad in [
            {"op": "resume"},
            {"op": "tip", "id": child},
            {"op": "prepare", "id": child, "text": "keep local"},
            {"op": "prepare", "id": source},
            {"op": "list", "cwd": "/"},
            {"op": "turns", "id": "x"},
            b'{"op":"list","op":"list"}',
        ]:
            self.api("codex", bad, 409)
        listing = self.api("codex", {"op": "list"})
        self.assertEqual(
            listing, {"threads": [dict(session, canSend=False)], "more": False}
        )

        def preview():
            data = self.api("codex", {"op": "turns", "id": source})
            token = data.pop("token")
            self.assertEqual(data, dict(page, more=False, canSend=False))
            self.assertRegex(token, r"^[a-f0-9]{64}$")
            return token

        attempt = {
            "op": "send",
            "id": source,
            "text": "Do not deliver",
            "token": preview(),
        }
        self.api("codex", attempt, 409)
        fork = {"op": "fork", "id": source, "turn": turn, "token": preview()}
        self.api("codex", dict(fork, turn=newer), 409)
        self.api("codex", fork, 409)
        fork["token"] = preview()
        result = self.api("codex", fork)
        self.api("codex", fork, 409)
        self.assertEqual(result, {"id": child, "parent": source, "canSend": True})
        marker = self.base / f"codex-first-{child}.json"
        self.assertEqual(json.loads(marker.read_bytes()), identity)
        prepare = {"op": "prepare", "id": child}
        token = self.api("codex", prepare)["token"]
        self.stop()
        self.start()
        msg = {"op": "send", "id": child, "token": token, "text": "One message"}
        self.api("codex", msg, 409)
        self.assertEqual(
            self.api("codex", {"op": "list"})["threads"], [dict(fork_row, canSend=True)]
        )
        request = {"op": "turns", "id": child}
        opened = self.api("codex", request)
        self.assertTrue(opened["canSend"])
        self.api("codex", dict(msg, token=opened["token"]), 409)
        self.assertFalse(self.api("codex", request)["canSend"])
        self.api("codex", prepare, 409)
        self.api("codex", prepare, 409)
        msg["token"] = self.api("codex", prepare)["token"]
        other = self.api("codex", prepare)["token"]
        self.assertNotEqual(msg["token"], other)
        self.api("codex", dict(msg, text=" "), 409)
        self.api("codex", dict(msg, text="x" * 4097), 409)
        self.assertEqual(self.api("codex", msg), {"id": child, "turn": newer})
        self.api("codex", msg, 409)
        self.api("codex", dict(msg, token=other), 409)
        self.api("codex", prepare, 409)
        self.assertFalse(marker.exists())
        self.assertFalse(self.api("codex", {"op": "list"})["threads"][0]["canSend"])
        worker.join(timeout=2)
        self.assertEqual(
            calls,
            [
                {"op": "list"},
                *[{"op": "turns", "id": source}] * 3,
                {"op": "fork", "id": source, "turn": turn},
                {"op": "tip", "id": child},
                {"op": "list"},
                request,
                request,
                *[{"op": "tip", "id": child}] * 4,
                {
                    "op": "send",
                    "id": child,
                    "parent": source,
                    "cutoff": turn,
                    "text": "One message",
                },
                {"op": "list"},
            ],
        )
        self.assertFalse(select.select(sockets, [], [], 0)[0])
        self.assertEqual(self.api("board"), board)

    def test_codex_lost_reply_consumes_once_across_windows_and_restart(self):
        child, source, turn = [f"01234567-89ab-7000-8000-{n:012d}" for n in range(3)]
        pending = {"id": child, "parent": source, "cutoff": turn}
        marker = self.base / f"codex-first-{child}.json"
        marker.write_text(json.dumps(pending))
        history, sender = [
            self.enterContext(socket.socket(socket.AF_UNIX)) for _ in range(2)
        ]
        for key, s in zip(
            ("RELAY_PERSONAL_SOCKET", "RELAY_PERSONAL_SEND_SOCKET"), (history, sender)
        ):
            self.env[key] = str(self.base / key)
            s.bind(self.env[key])
            s.listen()
            s.settimeout(5)
        self.start()

        def serve():
            for _ in range(2):
                with history.accept()[0] as peer, peer.makefile("rb") as reader:
                    self.assertEqual(
                        json.loads(reader.readline()), {"op": "tip", "id": child}
                    )
                    peer.sendall(json.dumps(pending).encode() + b"\n")
            with sender.accept()[0] as peer, peer.makefile("rb") as reader:
                self.assertEqual(
                    json.loads(reader.readline()), dict(pending, op="send", text="One")
                )
                self.assertFalse(marker.exists())
                # Lose the acknowledgement after receiving the request.

        prepare = {"op": "prepare", "id": child}
        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
            serving = pool.submit(serve)
            messages = [
                {
                    "op": "send",
                    "id": child,
                    "text": "One",
                    "token": self.api("codex", prepare)["token"],
                }
                for _ in range(2)
            ]
            results = [pool.submit(self.http, "/api/codex", m) for m in messages]
            self.assertEqual(sorted(f.result()[0] for f in results), [409, 503])
            serving.result()
        self.stop()
        self.start()
        self.api("codex", prepare, 409)
        self.assertFalse(select.select([history, sender], [], [], 0)[0])

    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root = self.base / "app"
        self.root.mkdir()
        binaries = Path(os.getenv("RELAY_NATIVE_DIR", ROOT / "build"))
        for name in (
            "host",
            "peek",
            "worker",
            "bridge",
            "verify",
            "runner",
            "http",
            "git",
            "skills",
        ):
            path = binaries / f"relay-{name}"
            (self.root / path.name).symlink_to(path)
        for name in ("relay", "web"):
            (self.root / name).symlink_to(
                (binaries if os.getenv("RELAY_NATIVE_DIR") else ROOT) / name
            )
        self.db = self.base / "relay.sqlite3"
        self.env = {
            "PATH": os.environ["PATH"],
            "LANG": "C.UTF-8",
            "RELAY_DEMO": "1",
            "STATE_DIRECTORY": str(self.base),
        }
        self.process = None
        self.addCleanup(self.stop)

    def start(self):
        self.process = subprocess.Popen(
            [self.root / "relay-host", self.root, "0"],
            cwd=self.root,
            env=self.env,
            stdin=subprocess.DEVNULL,
            umask=0o022,
            stdout=subprocess.PIPE,
            text=True,
        )
        self.assertTrue(select.select([self.process.stdout], [], [], 15)[0])
        line = self.process.stdout.readline()
        self.assertRegex(line, r"^ready [1-9]\d*\n$")
        self.port = int(line.split()[1])

    def stop(self):
        if self.process:
            self.process.terminate()
            self.process.wait(timeout=5)
            self.process.stdout.close()
            self.process = None

    def http(self, path, data=None, **headers):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            if data is not None:
                headers.setdefault("Origin", f"http://127.0.0.1:{self.port}")
                headers.update({"X-Relay": "1", "Content-Type": "application/json"})
                raw = data if isinstance(data, bytes) else json.dumps(data).encode()
                conn.request("POST", path, raw, headers=headers)
            else:
                conn.request("GET", path, headers=headers)
            with conn.getresponse() as response:
                return response.status, response.headers, response.read()
        finally:
            conn.close()

    def api(self, name, data=None, expected=200):
        status, headers, raw = self.http("/api/" + name, data)
        self.assertEqual(expected, status, (name, raw[:250]))
        self.assertEqual(headers["Cache-Control"], "no-store")
        return json.loads(raw)

    def test_relative_state_with_unavailable_optional_library(self):
        self.env.update(STATE_DIRECTORY=".relative-state", RELAY_LIBRARY="missing")
        self.start()
        self.assertIsNone(self.api("settings")["library"])
        card = self.api(
            "action", {"op": "add", "project": "Cadence", "text": "Check the timer"}
        )
        self.assertEqual(len(card["base"]), 40)
        self.assertTrue((self.root / ".relative-state/relay.sqlite3").is_file())

    def test_stalled_editor_cannot_block_the_board(self):
        server = self.enterContext(socket.socket(socket.AF_UNIX))
        path = str(self.root / "stalled.sock")
        server.bind(path)
        server.listen(1)
        self.env["RELAY_LIBRARY_SOCKET"] = path
        self.start()
        self.assertEqual(self.api("settings")["library"], {"count": "…"})
        self.assertTrue(select.select([server], [], [], 0)[0])
        self.assertIsInstance(self.api("board"), list)

    def test_private_http_and_asset_cache(self):
        self.start()
        for path in ("/", "/style.css", "/app.js"):
            status, headers, raw = self.http(path, **{"Accept-Encoding": "gzip"})
            self.assertEqual(status, 200)
            if headers.get("Content-Encoding") == "gzip":
                raw = gzip.decompress(raw)
            self.assertTrue(raw)
            self.assertEqual(
                self.http(
                    path,
                    **{"Accept-Encoding": "gzip", "If-None-Match": headers["ETag"]},
                )[0],
                304,
            )
        self.assertEqual(self.db.stat().st_mode & 0o077, 0)
        self.assertEqual(self.http("/source.html")[0], 409)
        self.assertEqual(self.http("/library/")[0], 409)
        self.assertEqual(self.http("/api/board", Host="other.invalid")[0], 403)
        self.assertEqual(
            self.http("/api/action", {}, Origin="https://other.invalid")[0], 403
        )
        self.assertEqual(
            self.http("/api/board", **{"Accept-Encoding": "gzip"})[1].get(
                "Content-Encoding"
            ),
            None,
        )
        self.assertEqual(self.api("settings")["providers"], self.api("providers"))
        self.assertEqual(len(self.api("board")), 3)
        self.assertEqual(len(self.api("peek")["tasks"]), 3)

    def test_checkout_requests_require_an_exact_path_and_browser_origin(self):
        self.start()
        commit = "a" * 40
        for name, args, fields in (
            ("integration", ["1", commit], {"id": 1, "commit": commit}),
            ("refresh", ["Sample", commit], {"project": "Sample", "source": commit}),
            ("rebase", ["1", "0", commit], {"id": 1, "rev": 0, "target": commit}),
        ):
            with self.subTest(name=name):
                self.check_preview_headers(
                    "/api/" + name,
                    {"op": "preview", **fields},
                    ["preview-" + name, *args],
                )

    def check_preview_headers(self, url, preview, cli):
        self.assertEqual(self.http(url + "?other", preview)[0], 403)
        self.assertEqual(self.http(url, preview, Origin="null")[0], 403)
        self.assertEqual(self.http("/api/cli?", cli)[0], 403)
        origin = f"http://127.0.0.1:{self.port}"
        for headers, expected in (
            ({"X-Relay": "1", "Content-Type": "application/json"}, 403),
            ({"Origin": origin, "Content-Type": "application/json"}, 400),
            ({"X-Relay": "1", "Origin": origin, "Content-Type": "text/plain"}, 400),
        ):
            conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
            with closing(conn):
                conn.request("POST", url, json.dumps(preview), headers)
                with conn.getresponse() as response:
                    self.assertEqual(response.status, expected)
                    self.assertEqual(response.headers["Cache-Control"], "no-store")

    def test_writer_queue_terminal_and_restart(self):
        self.start()
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            cards = list(
                pool.map(
                    lambda i: self.api(
                        "action",
                        {"op": "add", "project": "Sundial", "text": f"check {i}"},
                    ),
                    range(12),
                )
            )
        ids = {card["id"] for card in cards}
        self.assertEqual(len(ids), 12)
        task = cards[0]
        request = {"op": "priority", "id": task["id"], "rev": task["rev"]}
        self.assertTrue(self.api("action", request)["priority"])
        self.api("action", request, 409)
        self.assertIn("theme.css", self.api("cli", ["files", str(task["id"])]))
        self.assertIn(".clock", self.api("cli", ["read", str(task["id"]), "theme.css"]))
        self.assertEqual(
            self.api("cli", ["feedback"]), self.api("settings")["guideFeedback"]
        )
        before = self.api("board")
        self.stop()
        self.start()
        self.assertEqual(self.api("board"), before)

    def test_lost_launch_can_settle_with_original_executable(self):
        self.start()
        task = self.api("board")[0]
        path = self.root / "relay-worker"
        binary = path.resolve()
        path.unlink()
        # Lose a response *after* committing, then simulate removal of
        # the worker during a rebuild. Recovery may never start inference.
        path.write_text(
            f"""#!/bin/sh
if [ "$2" = launch ]; then
  {binary} "$@" >/dev/null || exit 1
  {shutil.which("unlink")} "$0"
  echo '{{"runId":-1}}'
  exit
fi
exec {binary} "$@"
"""
        )
        path.chmod(0o700)
        result = self.api(
            "action",
            {
                "op": "start",
                "id": task["id"],
                "rev": task["rev"],
                "expectedLive": False,
                "confirm": True,
            },
        )
        self.assertTrue(result["paused"])
        path.symlink_to(binary)
        self.assertEqual(self.api(f"task/{task['id']}")["task"], result)

    def test_import_never_seeds_or_recovers(self):
        message = {
            "type": "response_item",
            "payload": {
                "type": "message",
                "role": "user",
                "content": [{"type": "input_text", "text": "Check the clock."}],
            },
        }
        raw = (json.dumps(message) + "\n").encode()
        result = subprocess.run(
            [
                self.root / "relay-host",
                self.root,
                "import",
                "Sundial",
                "Clock transcript",
            ],
            check=False,
            input=raw,
            env=self.env,
            capture_output=True,
            timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, b"Ready task #1\n")
        self.start()
        self.assertEqual(len(self.api("board")), 1)
        self.assertIn("Check the clock.", json.dumps(self.api("task/1")))

    @unittest.skipUnless(
        os.getenv("RELAY_TEST_SOURCE"), "Set RELAY_TEST_SOURCE to a reviewed export"
    )
    def test_pinned_source_task(self):
        path = self.base / "relay-source"
        path.write_bytes(
            gzip.compress(Path(os.environ["RELAY_TEST_SOURCE"]).read_bytes())
        )
        self.env["CREDENTIALS_DIRECTORY"] = str(self.base)
        self.env["RELAY_TERMINAL_PROJECT"] = "Relay"
        self.start()
        source = self.api("source")
        self.assertEqual(source["revision"], self.api("settings")["source"])
        question = {
            "question": "How is the task history saved?",
            "revision": source["revision"],
        }
        answer = self.api("source/ask", question)
        self.assertTrue(answer["simulated"])
        self.assertTrue(answer["sources"])
        data = {
            "op": "from-source",
            "query": question,
            "refs": [1],
            "text": "Check history",
            "key": "00000000-1111-2222-3333-444444444444",
        }
        task = self.api("action", data)
        self.assertEqual(task["stage"], "Ready")
        self.assertEqual(task["worker"], "strata")
        claim = dict(project="Relay", owner="a" * 64, id=task["id"], rev=task["rev"])
        self.api("terminal", dict(claim, op="claim"), 409)
        self.assertEqual(self.api("action", data)["id"], task["id"])
        self.api("action", {**data, "refs": [1, 1]}, 409)
        self.api("source/ask", {**question, "revision": "stale"}, 409)

    def test_matrix_peer_and_retry_keep_one_receipt(self):
        self.start()
        self.stop()
        message = {
            "ID": "relay-7",
            "Project": "Relay docs",
            "Reason": "Review requested",
        }
        with closing(sqlite3.connect(self.db)) as db:
            db.execute(
                "INSERT INTO previews VALUES(7,1,'Matrix',?)", (json.dumps(message),)
            )
            db.execute("INSERT INTO matrix_outbox(preview) VALUES(7)")
            db.commit()
        path = str(self.base / "matrix.sock")
        self.env["RELAY_MATRIX_SOCKET"] = path
        listener = self.enterContext(socket.socket(socket.AF_UNIX))
        listener.bind(path)
        listener.listen(5)
        listener.settimeout(10)
        calls = []
        done = threading.Event()
        device = {
            "id": "one",
            "name": "Test",
            "key": "A" * 43,
            "state": "approved",
            "optional": False,
            "ready": True,
        }

        def reply():
            for i in range(4):
                with listener.accept()[0] as conn, conn.makefile("rb") as stream:
                    pid = struct.unpack(
                        "3i", conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
                    )[0]
                    calls.append((pid, json.loads(stream.readline())))
                    if i:
                        body = {"OK": True}
                        if i < 3:
                            body["Review"] = {
                                "version": str(i) * 64,
                                "devices": [device],
                            }
                        conn.sendall(json.dumps(body).encode() + b"\n")
                if not i:
                    done.set()

        sender = threading.Thread(target=reply, daemon=True)
        sender.start()
        self.start()
        self.assertTrue(done.wait(5))
        # The sender has dropped the first response. Wait for the host to
        # persist its retry and release the Matrix request lock.
        with closing(sqlite3.connect(self.db)) as db:
            for _ in range(200):
                if db.execute(
                    "SELECT attempts FROM matrix_outbox WHERE preview=7"
                ).fetchone() == (1,):
                    break
                time.sleep(0.02)
            else:
                self.fail("Missing retry")
        # The outbox can briefly reacquire its lock to inspect the next row.
        # Retry only that pre-dispatch busy response, never an approval.
        for _ in range(100):
            status, headers, raw = self.http("/api/matrix/devices", {})
            if status != 409:
                break
            self.assertEqual(
                json.loads(raw),
                {"error": "Matrix sender busy or unavailable. Try again shortly."},
            )
            time.sleep(0.02)
        self.assertEqual(status, 200)
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertEqual(json.loads(raw)["version"], "1" * 64)
        self.api("matrix/approve", b'{"version":"bad","version":"bad"}', 409)
        self.assertEqual(
            self.api("matrix/approve", {"version": "1" * 64})["version"], "2" * 64
        )
        sender.join(5)
        self.assertFalse(sender.is_alive())
        self.assertEqual([pid for pid, _ in calls], [self.process.pid] * 4)
        self.assertEqual(
            [row for _, row in calls],
            [
                message,
                {"Action": "devices"},
                {"Action": "approve", "Version": "1" * 64},
                message,
            ],
        )
        with closing(sqlite3.connect(self.db)) as db:
            for _ in range(100):
                row = db.execute(
                    "SELECT due FROM matrix_outbox WHERE preview=7"
                ).fetchone()
                if row == (None,):
                    break
                time.sleep(0.02)
            self.assertEqual(row, (None,))
