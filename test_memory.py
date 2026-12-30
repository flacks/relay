"""Only explicit, project-scoped searches may cross the loopback MCP boundary."""

import hashlib
import json
import os
import subprocess
import threading
import unittest
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import patch

import board_fixture as board
import host
import provider_http
import test_retrieval as fixtures
from test_retrieval import PROJECT, action, view

PHRASE = 'fixed "clock" · Δ'
CHOICE = "Use a deterministic clock."
KEYS = json.dumps({PROJECT: "manual"})


@contextmanager
def local_mcp():
    calls = []

    class Handler(BaseHTTPRequestHandler):
        timeout = 3

        def log_message(self, *args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            calls.append((self.path, self.headers, body))
            method = body["method"]
            self.send_response(202 if method == "notifications/initialized" else 200)
            if method == "initialize":
                self.send_header("Mcp-Session-Id", "fixture")
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(
                    b'{"jsonrpc":"2.0","id":1,"result":{"protocolVersion":"2025-03-26"}}'
                )
            elif method == "tools/call":
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                row = {
                    "project": "manual",
                    "status": "active",
                    "content": CHOICE,
                    "tags": ["private"],
                }
                rows = [
                    {**row, "project": "elsewhere", "content": "other"},
                    {**row, "status": "archived", "content": "old"},
                    row,
                    row,
                    {**row, "content": "🌱" * 200},
                ]
                result = {
                    "content": [
                        {"type": "text", "text": json.dumps(rows, ensure_ascii=False)}
                    ]
                }
                data = host.dump({"jsonrpc": "2.0", "id": 2, "result": result})
                self.wfile.write(f"event: message\ndata: {data}\n\n".encode())
            else:
                self.end_headers()

        def do_DELETE(self):
            calls.append((self.path, self.headers, {"method": "close"}))
            self.send_response(204)
            self.end_headers()

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, args=(0.01,))
        thread.start()
        try:
            with patch.dict(
                os.environ,
                RELAY_MEMORY_URL=f"http://127.0.0.1:{server.server_port}/mcp",
            ):
                yield calls
        finally:
            server.shutdown()
            thread.join()


class ProjectMemory(unittest.TestCase):
    new = fixtures.Retrieval.new

    def setUp(self):
        fixtures.Retrieval.setUp(self)
        self.enterContext(
            patch.dict(os.environ, RELAY_MEMORY_PROJECTS=KEYS, RELAY_MEMORY_URL="")
        )
        self.addCleanup(host.completion.assert_not_called)
        self.addCleanup(host.memory_search.assert_not_called)

    def find(self, t):
        return host.find_memories(t["id"], t["rev"], PHRASE)

    def test_search_is_read_only_and_worker_uses_only_explicit_snapshot(self):
        t = self.new("Private task title")
        before = view(t)
        with local_mcp() as calls:
            self.assertEqual(host.read("/api/settings")["memoryProjects"], [PROJECT])
            self.assertEqual(view(t), before)
            self.assertFalse(calls)
            one, two = host.cli_request(
                ["memories", str(t["id"]), str(t["rev"]), PHRASE]
            )
            self.assertEqual(one["text"], CHOICE)
            self.assertEqual(two["text"], "🌱" * 104 + "…")
            self.assertEqual(set(one), {"text", "version"})
            for hit in (one, two):
                binding = host.dump([t["id"], t["rev"], "manual", hit["text"]])
                self.assertEqual(
                    hit["version"], hashlib.sha256(binding.encode()).hexdigest()
                )
            self.assertEqual(view(t), before)
            attached = host.cli_request(
                ["include-memory", str(t["id"]), str(t["rev"]), one["version"], PHRASE]
            )
            self.assertEqual(len(calls), 8)
            for group in [calls[:4], calls[4:]]:
                self.assertEqual(
                    [row["method"] for _, _, row in group],
                    ["initialize", "notifications/initialized", "tools/call", "close"],
                )
                for i, (path, headers, _) in enumerate(group):
                    self.assertEqual(path, "/mcp")
                    self.assertNotIn("Authorization", headers)
                    if i:
                        self.assertEqual(headers["Mcp-Session-Id"], "fixture")
                        self.assertEqual(headers["MCP-Protocol-Version"], "2025-03-26")
                self.assertEqual(
                    group[2][2]["params"],
                    {
                        "name": "search_memories",
                        "arguments": {
                            "project": "manual",
                            "query": PHRASE,
                            "limit": 3,
                            "status": "active",
                            "include_historical": False,
                        },
                    },
                )
        # No provider configured during preview, start, turn or fork.
        saved = view(t)
        self.assertEqual(saved["projectMemory"], one)
        self.assertIn(CHOICE, saved["context"])
        for key in ("task", "events", "previews"):
            self.assertNotIn(CHOICE, host.dump(saved[key]))
        self.assertNotIn(PHRASE, host.dump(saved))
        self.assertNotIn("🌱", host.dump(saved))
        args = ["start", str(t["id"]), str(attached["rev"]), "--confirm-cloud"]
        with self.assertRaisesRegex(ValueError, "with-memory"):
            host.cli_request(args)
        with patch.object(host.threading, "Thread"):
            host.cli_request([*args, "--with-memory"])
        with host.transaction() as c:
            run = host.last_start(c, t["id"])
        with patch.object(
            host,
            "completion",
            return_value=host.dump({"action": "finish", "summary": "Reviewed."}),
        ) as model:
            host.work(t["id"], run)
        prompt = model.call_args.args[1]["input"]
        self.assertEqual(prompt.count(CHOICE), 1)
        self.assertNotIn("🌱", prompt)
        done = action(view(t)["task"], "accept")
        child = action(done, "fork", text="Another review")
        self.assertNotIn(CHOICE, host.dump(view(child)))
        with self.assertRaises(ValueError):
            action(done, "remove-memory", version=one["version"])

    def test_only_ready_registered_mapped_tasks_can_search(self):
        card = self.new()
        with patch.object(provider_http, "request") as client:
            with self.assertRaises(ValueError):
                self.find(card)
            with patch.dict(os.environ, RELAY_MEMORY_URL="unused"):
                for key in ["", "  ", "*", [], None]:
                    with (
                        patch.dict(
                            os.environ, RELAY_MEMORY_PROJECTS=json.dumps({PROJECT: key})
                        ),
                        self.assertRaises(ValueError),
                    ):
                        self.find(card)
                for t in [
                    self.new(project="Other"),
                    self.new(project="Sundial"),
                    dict(card, rev=True),
                    dict(card, rev=999),
                ]:
                    with self.assertRaises(ValueError):
                        self.find(t)
                for q in ["", "  ", "🌱" * 41, [], None]:
                    with self.assertRaises(ValueError):
                        host.find_memories(card["id"], card["rev"], q)
                with self.assertRaises(ValueError):
                    action(
                        card, "include-memory", version="v", query=PHRASE, text=CHOICE
                    )
                client.assert_not_called()

    def test_private_lookup_cannot_be_supplied_by_the_browser(self):
        t = self.new("Private title")
        request = {
            "op": "find-memories",
            "id": t["id"],
            "rev": t["rev"],
            "query": f"　{PHRASE}  ",
            "projects": {PROJECT: "manual", "Other": "elsewhere"},
        }
        worker = [host.require_worker(), host.DB, "memory"]
        self.assertEqual(
            host.invoke(worker, request),
            {"lookup": {"project": "manual", "query": PHRASE}},
        )
        self.assertEqual(host.invoke(worker, dict(request, matches=[])), {"hits": []})
        with (
            patch.dict(os.environ, RELAY_MEMORY_URL="unused"),
            patch.object(provider_http, "request", return_value=[CHOICE]) as client,
        ):
            (hit,) = self.find(t)
            client.reset_mock()
            for extra in ({"matches": [CHOICE]}, {"projects": request["projects"]}):
                with self.assertRaises(ValueError):
                    action(
                        t,
                        "include-memory",
                        query=PHRASE,
                        version=hit["version"],
                        **extra,
                    )
            client.assert_not_called()
        self.assertIsNone(view(t).get("projectMemory"))

    def test_revalidate_selection_and_allow_offline_removal(self):
        card = self.new()
        other = self.new()
        with (
            patch.dict(os.environ, RELAY_MEMORY_URL="unused"),
            patch.object(provider_http, "request", return_value=[CHOICE]) as search,
        ):
            (one,) = self.find(card)

            def include(t):
                return action(t, "include-memory", version=one["version"], query=PHRASE)

            with self.assertRaises(ValueError):
                include(other)
            search.return_value = ["Changed"]
            with self.assertRaisesRegex(ValueError, "changed"):
                include(card)
            search.return_value = [CHOICE]
            picked = include(card)
            with self.assertRaises(ValueError):
                self.find(picked)
            with host.transaction() as c:
                self.assertEqual(
                    c.execute(
                        "SELECT count(*) FROM task_memories WHERE task=?", (card["id"],)
                    ).fetchone()[0],
                    1,
                )
        with self.assertRaises(ValueError):
            action(picked, "remove-memory", version="old")
        host.cli_request(
            ["remove-memory", str(picked["id"]), str(picked["rev"]), one["version"]]
        )
        self.assertNotIn(CHOICE, host.dump(view(card)))

    def test_racing_revision_during_lookup_cannot_attach(self):
        t = self.new()
        with (
            patch.dict(os.environ, RELAY_MEMORY_URL="unused"),
            patch.object(provider_http, "request", return_value=[CHOICE]) as search,
        ):
            (one,) = self.find(t)

            def race(*args):
                action(t, "priority")
                return [CHOICE]

            search.side_effect = race
            with self.assertRaisesRegex(ValueError, "Task changed"):
                action(t, "include-memory", query=PHRASE, version=one["version"])
        self.assertNotIn(CHOICE, host.dump(view(t)))

    def test_search_rechecks_slots_even_if_the_revision_did_not_change(self):
        t = self.new()

        def fill_slots(*args):
            with board.write() as c:
                c.executemany(
                    "INSERT INTO task_guides(task,skill,snapshot) VALUES(?,?,'{}')",
                    [(t["id"], "first"), (t["id"], "second")],
                )
            return [CHOICE]

        with (
            patch.dict(os.environ, RELAY_MEMORY_URL="unused"),
            patch.object(provider_http, "request", side_effect=fill_slots) as search,
        ):
            with self.assertRaisesRegex(ValueError, "context slot"):
                self.find(t)
            with self.assertRaisesRegex(ValueError, "context slot"):
                self.find(t)
            search.assert_called_once()

    def test_failed_memory_event_rolls_back_snapshot_and_task(self):
        t = self.new()
        before = view(t)
        with board.write() as c:
            c.execute("""CREATE TRIGGER reject_memory BEFORE INSERT ON events
                WHEN NEW.kind='reference'
                BEGIN SELECT raise(ABORT,'test'); END""")
        with (
            patch.dict(os.environ, RELAY_MEMORY_URL="unused"),
            patch.object(provider_http, "request", return_value=[CHOICE]),
        ):
            (hit,) = self.find(t)
            with self.assertRaises(subprocess.CalledProcessError):
                action(t, "include-memory", query=PHRASE, version=hit["version"])
        self.assertEqual(view(t), before)
