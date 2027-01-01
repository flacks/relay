"""Exercise the installed Blood worker protocol through a disposable HTTP host.

Only the provider is replaced, by a local Unix socket speaking the same
Codex frames as test_codex_rpc. No prior state or provider environment is used.
"""

import http.client
import json
import os
import select
import socket
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parent
MODEL = "gpt-6.3-astra"
LIVE = {"confirm": True, "expectedLive": True}
FINISH = {"action": "finish", "summary": "Checked the clock."}
CATALOG = {
    "data": [
        {
            "model": MODEL,
            "supportedReasoningEfforts": [
                {"reasoningEffort": "medium"},
                {"reasoningEffort": "high"},
            ],
            "serviceTiers": [{"id": "priority"}],
        }
    ]
}


def frame(message):
    return json.dumps(message).encode() + b"\n"


class Codex:
    """A synchronization point at thread-open separates binding from prompting."""

    def __init__(self, path):
        self.socket = socket.socket(socket.AF_UNIX)
        self.socket.bind(str(path))
        self.socket.listen()
        self.socket.settimeout(0.1)
        self.threads = {}
        self.calls = []
        self.steps = []
        self.opening = threading.Event()
        self.release = threading.Event()
        self.release.set()
        self.closed = threading.Event()
        self.failed = None
        self.stopping = threading.Event()
        self.server = threading.Thread(target=self.serve, daemon=True)
        self.server.start()

    def close(self):
        self.stopping.set()
        self.release.set()
        self.server.join(timeout=5)
        self.socket.close()
        if self.failed:
            raise self.failed

    def serve(self):
        try:
            while not self.stopping.is_set():
                try:
                    conn, _ = self.socket.accept()
                except TimeoutError:
                    continue
                with conn, conn.makefile("rb") as stream:
                    conn.settimeout(5)
                    self.exchange(conn, stream)
        except (
            AssertionError,
            OSError,
            ValueError,
            KeyError,
            TypeError,
            IndexError,
        ) as exc:
            self.failed = exc
            self.opening.set()
            self.closed.set()

    def exchange(self, conn, stream):
        target = None
        for line in stream:
            req = json.loads(line)
            method = req["method"]
            p = req.get("params", {})
            self.calls.append((method, p))
            suffix = b""
            if method == "initialize":
                result = {"userAgent": "fixture"}
            elif method == "initialized":
                continue
            elif method == "account/read":
                result = {"account": {"type": "chatgpt"}}
            elif method == "model/list":
                result = CATALOG
            elif method in {"thread/start", "thread/resume", "thread/fork"}:
                parent = None
                if method == "thread/start":
                    target = str(uuid4())
                    self.threads[target] = []
                elif method == "thread/resume":
                    target = p["threadId"]
                else:
                    parent = p["threadId"]
                    target = str(uuid4())
                    turns = self.threads[parent]
                    self.threads[target] = turns[: turns.index(p["lastTurnId"]) + 1]
                result = {
                    "model": MODEL,
                    "modelProvider": "openai",
                    "reasoningEffort": p["config"]["model_reasoning_effort"],
                    "serviceTier": p["serviceTier"],
                    "sandbox": {"type": "readOnly", "networkAccess": False},
                    "approvalPolicy": "never",
                    "thread": {
                        "id": target,
                        "ephemeral": False,
                        "forkedFromId": parent,
                    },
                    "instructionSources": [],
                }
                self.opening.set()
                if not self.release.wait(10):
                    raise TimeoutError("Thread-opening barrier was never released")
            elif method == "thread/turns/list":
                turns = list(reversed(self.threads[p["threadId"]]))
                result = {
                    "data": [
                        {"id": tid, "status": "completed"}
                        for tid in turns[: p["limit"]]
                    ],
                    "nextCursor": None,
                }
            elif method == "turn/start":
                if p["threadId"] != target:
                    raise AssertionError("Prompt sent to the wrong thread")
                turn = str(uuid4())
                self.threads[target].append(turn)
                result = {"turn": {"id": turn}}
                text = json.dumps(self.steps.pop(0) if self.steps else FINISH)
                suffix = frame(
                    {
                        "method": "item/completed",
                        "params": {
                            "threadId": target,
                            "turnId": turn,
                            "item": {"type": "agentMessage", "text": text},
                        },
                    }
                ) + frame(
                    {
                        "method": "turn/completed",
                        "params": {
                            "threadId": target,
                            "turn": {"id": turn, "status": "completed"},
                        },
                    }
                )
            else:
                raise AssertionError(f"Unexpected method {method}")
            conn.sendall(frame({"id": req["id"], "result": result}) + suffix)
        if target:
            self.closed.set()

    def sent(self, method):
        return [params for name, params in self.calls if name == method]


class NativeRuns(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.state = self.root / "state"
        self.state.mkdir(mode=0o700)
        for name in (
            "host",
            "worker",
            "peek",
            "bridge",
            "verify",
            "runner",
            "http",
            "git",
        ):
            tool = f"relay-{name}"
            (self.root / tool).symlink_to(ROOT / "build" / tool)
        for name in ("web", "relay"):
            (self.root / name).symlink_to(ROOT / name)
        sock = self.root / "codex.sock"
        self.codex = Codex(sock)
        self.addCleanup(self.codex.close)
        self.env = {
            "PATH": os.environ["PATH"],
            "LANG": "C.UTF-8",
            "RELAY_DEMO": "1",
            "STATE_DIRECTORY": str(self.state),
            "RELAY_CODEX_SOCKET": str(sock),
        }
        self.process = None
        self.addCleanup(self.stop_host)
        self.start_host()

    def start_host(self):
        self.process = subprocess.Popen(
            [self.root / "relay-host", self.root, "0"],
            cwd=self.root,
            env=self.env,
            stdout=subprocess.PIPE,
            text=True,
            stdin=subprocess.DEVNULL,
        )
        output = self.process.stdout
        self.assertTrue(
            select.select([output], [], [], 10)[0], "Host startup timed out"
        )
        ready = output.readline().strip()
        self.assertRegex(ready, r"^ready [1-9][0-9]*$")
        self.port = int(ready.split()[1])

    def stop_host(self):
        if self.process:
            self.process.terminate()
            self.process.wait(timeout=5)
            self.process.stdout.close()
            self.process = None

    def http(self, path, data=None):
        if self.codex.failed:
            raise self.codex.failed
        client = http.client.HTTPConnection("127.0.0.1", self.port, timeout=8)
        try:
            if data is None:
                client.request("GET", "/api/" + path)
            else:
                client.request(
                    "POST",
                    "/api/" + path,
                    json.dumps(data),
                    headers={
                        "Content-Type": "application/json",
                        "X-Relay": "1",
                        "Origin": f"http://127.0.0.1:{self.port}",
                    },
                )
            with client.getresponse() as response:
                return response.status, response.headers, response.read()
        finally:
            client.close()

    def api(self, path, data=None):
        status, _, raw = self.http(path, data)
        self.assertEqual(status, 200, (path, data, raw[:500]))
        return json.loads(raw)

    def add(self, project="Sundial"):
        return self.api(
            "action", {"op": "add", "project": project, "text": "Check the clock."}
        )

    def act(self, card, op, **data):
        return self.api("action", dict(op=op, id=card["id"], rev=card["rev"], **data))

    def view(self, card):
        return self.api(f"task/{card['id']}")

    def launch(self, card, session="save", op="start", **data):
        return self.act(card, op, **LIVE, session=session, **data)

    def wait(self, card, stage="Review"):
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline:
            view = self.view(card)
            if view["task"]["stage"] != "Working":
                self.assertEqual(view["task"]["stage"], stage, view["events"][-2:])
                return view
            time.sleep(0.03)
        self.fail(f"Task still running after {[name for name, _ in self.codex.calls]}")

    def test_resume_changes_only_offered_modes_on_the_same_thread(self):
        self.codex.steps = [
            {"action": "pause", "summary": "Check the labels."},
            {"action": "pause", "summary": "Confirm the speed."},
        ]
        paused = self.wait(self.launch(self.add()), "Blocked")["task"]
        request = dict(
            op="resume", id=paused["id"], rev=paused["rev"], session="continue", **LIVE
        )
        for extra in (
            {"model": "gpt-6.2-astra"},
            {"worker": "strata"},
            {"effort": "ultra"},
            {"speed": "ultrafast"},
            {"speed": "fast", "edit": True},
        ):
            with self.subTest(extra=extra):
                status, _, _ = self.http("action", request | extra)
                self.assertGreaterEqual(status, 400)
                self.assertLess(status, 500)
        self.assertFalse(self.codex.sent("thread/resume"))
        self.assertEqual(self.view(paused)["task"]["rev"], paused["rev"])
        resumed = self.api("action", dict(request, effort="high", speed="fast"))
        second_pause = self.wait(resumed, "Blocked")
        self.assertEqual(
            second_pause["session"], {"model": MODEL, "mode": "saved", "turns": 2}
        )
        self.assertEqual(second_pause["task"]["effort"], "high")
        self.assertEqual(second_pause["task"]["speed"], "fast")
        first, second = self.codex.sent("turn/start")
        self.assertEqual(first["threadId"], second["threadId"])
        self.assertEqual(second["serviceTierForTurn"], "priority")
        self.assertEqual(second["effort"], "high")
        (resume,) = self.codex.sent("thread/resume")
        self.assertEqual(resume["model"], MODEL)
        self.assertEqual(resume["sandbox"], "read-only")
        # The CLI can change speed independently without resetting effort.
        card = second_pause["task"]
        again = self.api(
            "cli",
            [
                "resume",
                str(card["id"]),
                str(card["rev"]),
                "--session",
                "continue",
                "--confirm-cloud",
                "--speed",
                "standard",
            ],
        )
        self.assertEqual(self.wait(again)["session"]["turns"], 3)
        last = self.codex.sent("turn/start")[-1]
        self.assertEqual(last["threadId"], first["threadId"])
        self.assertEqual(last["effort"], "high")
        self.assertEqual(last["serviceTierForTurn"], "default")

    def test_saved_resume_and_fork_at_the_original_boundary(self):
        self.codex.steps = [{"action": "pause", "summary": "Check the labels."}]
        paused = self.wait(self.launch(self.add()), "Blocked")
        self.assertTrue(paused["task"]["paused"])
        self.assertEqual(paused["session"]["turns"], 1)
        self.stop_host()
        self.start_host()
        done = self.wait(self.launch(paused["task"], "continue", "resume"))
        self.assertEqual(done["session"], {"model": MODEL, "mode": "saved", "turns": 2})
        thread = self.codex.sent("thread/resume")[0]["threadId"]
        cutoff = self.codex.threads[thread][-1]
        child = self.act(done["task"], "fork", text="Branch", inheritSession=True)
        self.assertEqual(self.view(child)["session"]["mode"], "fork")
        self.assertFalse(self.codex.sent("thread/fork"))
        updated = self.act(done["task"], "revise", text="Advance parent")
        self.wait(self.launch(updated, "continue"))
        fork = self.wait(self.launch(child, "continue"))
        self.assertEqual(fork["session"], {"model": MODEL, "mode": "saved", "turns": 3})
        (request,) = self.codex.sent("thread/fork")
        self.assertEqual((request["threadId"], request["lastTurnId"]), (thread, cutoff))
        target = self.codex.sent("turn/start")[-1]["threadId"]
        self.assertNotEqual(target, thread)
        self.assertEqual(self.codex.threads[target][1], cutoff)
        public = json.dumps([fork, done, self.api("board")])
        for tid, turns in self.codex.threads.items():
            for identifier in [tid, *turns]:
                self.assertNotIn(identifier, public)

    def test_stop_withholds_the_prompt_during_thread_open(self):
        self.codex.release.clear()
        live = self.launch(self.add())
        self.assertTrue(self.codex.opening.wait(5))
        stopped = self.act(live, "stop")
        self.codex.release.set()
        self.assertTrue(self.codex.closed.wait(5))
        self.assertTrue(stopped["paused"])
        self.assertFalse(self.codex.sent("turn/start"))
        view = self.view(live)
        self.assertEqual(view["task"], stopped)
        self.assertIsNone(view["session"])

    def test_guide_invalidates_the_opening_before_spending_a_turn(self):
        self.codex.release.clear()
        live = self.launch(self.add())
        self.assertTrue(self.codex.opening.wait(5))
        note = "Check labels in the narrow layout."
        self.act(live, "guide", text=note)
        self.codex.release.set()
        view = self.wait(live)
        self.assertEqual(view["task"]["turn"], 1)
        self.assertEqual(len(self.codex.sent("thread/start")), 2)
        (turn,) = self.codex.sent("turn/start")
        self.assertIn(note, json.dumps(turn["input"]))

    def test_detached_edit_and_confirmed_patch(self):
        self.codex.steps = [
            {"action": "read", "path": "presets.json"},
            {
                "action": "replace",
                "path": "presets.json",
                "before": ": 25,",
                "after": ": 1500,",
            },
            FINISH,
        ]
        initial = self.add("Cadence")
        view = self.wait(self.launch(initial, edit=True))
        report, task = view["review"], view["task"]
        self.assertTrue(report["passed"])
        self.assertEqual([row["pass"] for row in report["before"]], [False, True, True])
        self.assertTrue(all(row["pass"] for row in report["tests"]))
        oid = task["commit"]
        self.assertRegex(oid, "^[0-9a-f]{40}$")
        self.assertEqual(report["commit"], oid)
        path = f"patch/{task['id']}/{oid}"
        self.assertNotEqual(self.http(path)[0], 200)
        done = self.act(task, "accept", oid=oid)
        self.assertEqual(done["stage"], "Done")
        status, headers, raw = self.http(path)
        self.assertEqual(status, 200, raw[:300])
        self.assertEqual(headers.get_filename(), f"relay-{task['id']}-{oid[:9]}.patch")
        self.assertEqual(raw.decode(), report["diff"])
        self.assertIn(b'+  "focus_seconds": 1500,', raw)
        repo = self.state / "cadence"
        git = ["git", "-C", str(repo)]
        env = {
            "PATH": os.environ["PATH"],
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
        }
        self.assertEqual(
            subprocess.check_output(git + ["rev-parse", "main"], env=env)
            .decode()
            .strip(),
            initial["base"],
        )
        self.assertEqual(
            subprocess.check_output(git + ["status", "--porcelain"], env=env), b""
        )
        subprocess.run(git + ["apply", "--check", "-"], input=raw, env=env, check=True)
