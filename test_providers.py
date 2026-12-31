"""Model transport tests with scripted app-server messages and disposable state."""

import gzip
import json
import os
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

import adapters
import board_fixture as fixture
import clients
import host
from test_codex_rpc import ACCOUNT, MODEL, PARENT, TURN, wire_client

ALERT = {"ID": "relay-18", "Project": "Relay docs", "Reason": "Review requested"}
DEVICE = {
    "id": "A1",
    "name": "Example",
    "key": "A" * 43,
    "state": "approved",
    "optional": False,
    "ready": True,
}


@contextmanager
def matrix_sender(case, wire=None, reply=None):
    """Expect one request or no connection. Raw replies script framing errors."""
    done = threading.Event()

    def serve():
        while True:
            try:
                conn, _ = listener.accept()
                break
            except TimeoutError:
                if done.is_set():
                    case.assertIsNone(wire, "Matrix sender was never contacted")
                    return
        listener.close()
        with conn, conn.makefile("rb") as stream:
            conn.settimeout(5)
            case.assertIsNotNone(wire, "Invalid request contacted Matrix sender")
            if sys.platform == "linux":
                # The paired sender accepts only the board service's MainPID.
                pid, _, _ = struct.unpack(
                    "3i", conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
                )
                case.assertEqual(pid, os.getpid())
            line = stream.readline(512)
            case.assertTrue(line.endswith(b"\n"))
            # Keep duplicate keys visible even if their values are identical.
            case.assertCountEqual(
                json.loads(line, object_pairs_hook=list), wire.items()
            )
            result = reply() if callable(reply) else reply
            if isinstance(result, bytes):
                conn.sendall(result)
            else:
                conn.sendall(json.dumps(result).encode() + b"\n")
                case.assertEqual(stream.read(1), b"")

    with (
        tempfile.TemporaryDirectory() as tmp,
        socket.socket(socket.AF_UNIX) as listener,
    ):
        path = tmp + "/sender"
        listener.bind(path)
        listener.listen()
        listener.settimeout(0.05)
        with ThreadPoolExecutor(1) as pool:
            server = pool.submit(serve)
            try:
                yield path
            finally:
                done.set()
                server.result()


class Matrix(unittest.TestCase):
    def test_matrix_refusal_is_unconfirmed_and_reaps_bridge(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            socket.socket(socket.AF_UNIX) as sender,
            patch.object(
                clients.worker_pipe, "exchange", wraps=clients.worker_pipe.exchange
            ) as exchange,
        ):
            path = tmp + "/sender"
            sender.bind(path)
            self.assertIs(adapters.send_matrix(path, ALERT), False)
            self.assertIsNotNone(exchange.call_args.args[0].returncode)
            exchange.reset_mock()
            with self.assertRaises(ValueError):
                adapters.matrix_devices(path, "devices", b"{}")
            self.assertIsNotNone(exchange.call_args.args[0].returncode)

    def test_matrix_alert_sends_only_one_ticket(self):
        for reason in (
            "Review requested",
            "Testing requested",
            "Intervention required",
        ):
            alert = {**ALERT, "Reason": reason}
            with (
                self.subTest(reason=reason),
                matrix_sender(self, alert, {"OK": True}) as path,
            ):
                self.assertIs(adapters.send_matrix(path, alert), True)

    def test_matrix_alert_rejects_invalid_data_before_connecting(self):
        with matrix_sender(self) as path:
            for alert in [
                {"ID": "relay-1", "Project": "Relay docs"},
                {**ALERT, "ID": "relay-0"},
                {**ALERT, "ID": "relay-01"},
                {**ALERT, "ID": "relay-" + "1" * 21},
                {**ALERT, "Project": ["private"]},
                {**ALERT, "Reason": "private"},
                {**ALERT, "input": "private"},
                {**ALERT, "Project": "x" * 65536},
            ]:
                self.assertIs(adapters.send_matrix(path, alert), False)

    def test_matrix_alert_requires_one_bounded_acknowledgment(self):
        limit = b'{"OK":true'.ljust(62) + b"}\n"
        with matrix_sender(self, ALERT, limit) as path:
            self.assertIs(adapters.send_matrix(path, ALERT), True)
        for raw in [
            b"",
            b'{"OK":false}\n',
            b'{"OK":1}\n',
            b'{"OK":true}',
            b'{"OK":true}\n{}\n',
            b'{"OK":false,"OK":true}\n',
            b'{"OK":true,"secret":"private"}\n',
            b'{"OK":true}\r\n',
            b"{ " + limit[1:],
        ]:
            with self.subTest(raw=raw), matrix_sender(self, ALERT, raw) as path:
                self.assertIs(adapters.send_matrix(path, ALERT), False)

    def test_matrix_devices_rejects_other_operations_before_connecting(self):
        version = b'"' + b"a" * 64 + b'"'
        with matrix_sender(self) as path:
            for action, body in [
                ("send", json.dumps(ALERT).encode()),
                ("devices", b'{"devices":[]}'),
                ("approve", b'{"version":null}'),
                ("approve", b'{"version":"\xff"}'),
                ("approve", b'{"ver\\u0073ion":"bad","version":' + version + b"}"),
            ]:
                with self.assertRaises(ValueError):
                    adapters.matrix_devices(path, action, body)

    def test_matrix_devices_requires_one_bounded_review(self):
        review = {"version": "a" * 64, "devices": [DEVICE]}
        wire = {"Action": "devices"}
        raw = json.dumps({"OK": True, "Review": review}).encode()
        limit = raw.ljust(128 * 1024 - 1) + b"\n"
        with matrix_sender(self, wire, limit) as path:
            self.assertEqual(adapters.matrix_devices(path, "devices", b"{}"), review)
        # The first line ends exactly at the bridge's socket buffer boundary.
        extra = raw.ljust(16383) + b"\n{}\n"
        for reply in [raw, raw + b"\n{}\n", b" " + limit, extra]:
            with (
                matrix_sender(self, wire, reply) as path,
                self.assertRaises(ValueError),
            ):
                adapters.matrix_devices(path, "devices", b"{}")


class Routing(unittest.TestCase):
    def setUp(self):
        self.enterContext(
            patch.dict(
                os.environ,
                RELAY_CODEX_SOCKET="",
                RELAY_STRATA="mock",
                RELAY_SUBQ_URL="",
            )
        )
        self.enterContext(patch.object(adapters, "_CACHE", {}))
        self.connect = self.enterContext(patch.object(clients, "Codex"))
        self.client = self.connect.return_value
        self.http = self.enterContext(patch.object(clients, "request"))

    def test_catalog_and_cached_policy_receive_only_route_metadata(self):
        adapters._policy.cache_clear()
        with patch.object(subprocess, "run", wraps=subprocess.run) as run:
            catalog = adapters.catalog()
            self.assertEqual(catalog["default"], adapters.DEFAULT)
            self.assertEqual(
                [r["model"] for r in catalog["models"]],
                [*adapters.MODELS["openai"], adapters.STRATA, "subq-savant-1.5"],
            )
            self.assertEqual(catalog["models"][:2], adapters.astra())
            self.assertTrue(all(not r["live"] for r in catalog["models"]))
            for prompt in ["private first", "private second"]:
                result = adapters.completion(
                    "openai", {**adapters.DEFAULT, "input": prompt}
                )
                self.assertIn("Simulated", json.loads(result)["summary"])
            calls = [
                c
                for c in run.call_args_list
                if json.loads(c.kwargs["input"])["op"] == "select"
            ]
            self.assertEqual(len(calls), 1)
            self.assertNotIn(b"private", calls[0].kwargs["input"])
            self.assertEqual(calls[0].kwargs["env"], {"LANG": "C.UTF-8"})
        self.connect.assert_not_called()
        self.http.assert_not_called()

    def test_endpoint_changes_require_an_exact_boolean(self):
        for value in (False, True):
            os.environ["RELAY_SUBQ_URL"] = "https://unused.invalid" if value else ""
            adapters.check_route("subq", {"expectedLive": value})
            for wrong in (not value, int(value), None, "true", [], {}):
                with self.assertRaisesRegex(ValueError, "destination"):
                    adapters.check_route("subq", {"expectedLive": wrong})
        with self.assertRaisesRegex(ValueError, "destination"):
            adapters.check_route("subq", {})
        self.http.assert_not_called()

    def test_live_capabilities_cannot_be_supplied_by_the_request(self):
        request = {
            **adapters.DEFAULT,
            "input": "Private",
            "models": adapters.astra(),
            "openai": False,
        }
        offered = dict(
            request["models"][0], live=True, efforts=["ultra"], speeds=["standard"]
        )
        os.environ["RELAY_CODEX_SOCKET"] = "/fixture"
        self.client.models.return_value = [offered]
        with self.assertRaisesRegex(ValueError, "unavailable"):
            adapters.completion("openai", request)
        self.client.complete.assert_not_called()
        self.client.complete.return_value = "OK"
        request["effort"] = "ultra"
        self.assertEqual(adapters.completion("openai", request), "OK")
        self.client.models.assert_called_once()
        self.client.complete.assert_called_once_with(
            request["model"], "ultra", "standard", "Private", on_open=None
        )

        adapters._CACHE.clear()
        self.client.models.side_effect = clients.Unavailable()
        with self.assertRaisesRegex(ValueError, "unavailable"):
            adapters.completion("openai", request)
        self.client.complete.assert_called_once()
        self.http.assert_not_called()


class Providers(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(host, "DB", Path(tmp) / "demo.db"))
        self.enterContext(
            patch.dict(
                os.environ,
                RELAY_CODEX_SOCKET="",
                RELAY_STRATA="mock",
                RELAY_SUBQ_URL="",
            )
        )
        host.init()
        self.ready = host.change(
            {"op": "add", "project": "Sundial", "text": "Test mode selection."}
        )

    def test_default_and_cli(self):
        for key, value in adapters.DEFAULT.items():
            self.assertEqual(self.ready[key], value)
        with self.assertRaises(ValueError):
            host.change(fixture.cli(["start", "1", "0"]))
        args = ["assign", "1", "0", "openai", "gpt-6.2-astra", "max", "ultrafast"]
        t = host.change(fixture.cli(args))
        self.assertEqual(t["stage"], "Ready")
        fork = host.change({"op": "fork", "id": 1, "rev": 1, "text": "Keep the mode"})
        for card in (t, fork):
            request = host.engine(op="request", task=card)
            self.assertEqual(
                [request[k] for k in ("model", "effort", "speed")], args[4:]
            )
        with patch.object(host.threading, "Thread") as thread:
            host.change(fixture.cli(["start", "1", "1", "--confirm-cloud"]))
            thread.assert_called_once()

    def test_legacy_and_peek(self):
        record = {k: v for k, v in self.ready.items() if k not in ("effort", "speed")}
        with fixture.write() as c:
            c.execute("UPDATE tasks SET data=? WHERE id=1", (json.dumps(record),))
        self.assertEqual(host.read("/api/board")[0]["effort"], "medium")
        self.assertEqual(
            host.change(fixture.cli(["note", "1", "0", "Private"]))["effort"], "medium"
        )
        row = host.read("/api/peek")["tasks"][0]
        self.assertEqual(set(row), {"id", "title", "project", "priority", "stage"})
        board = host.read("/api/board")
        with patch.object(host, "PEEK_READER", None):
            self.assertEqual(host.read("/api/board"), board)
            self.assertEqual(host.read("/api/peek"), {"tasks": [row]})

    def http(self):
        server = self.enterContext(host.serve(port=0))
        url = f"http://127.0.0.1:{server.server_port}"
        client = urllib.request.build_opener(urllib.request.ProxyHandler({}))

        def request(path, data=None, **headers):
            if data is not None:
                headers = {
                    "Origin": url,
                    "Content-Type": "application/json",
                    "X-Relay": "1",
                    **headers,
                }
            return client.open(
                urllib.request.Request(url + path, data=data, headers=headers),
                timeout=6,
            )

        return request

    def test_board_responds_while_source_question_is_pending(self):
        request = self.http()
        entered, release = threading.Event(), threading.Event()

        def ask(data):
            entered.set()
            if not release.wait(8):
                raise TimeoutError
            return {"answer": data["question"]}

        def question():
            with request("/api/source/ask", b'{"question":"Clock?"}') as response:
                return json.load(response)

        with patch.object(host, "ask_source", ask), ThreadPoolExecutor(1) as pool:
            pending = pool.submit(question)
            try:
                self.assertTrue(entered.wait(5))
                with request("/api/board") as response:
                    self.assertEqual(json.load(response), [self.ready])
                self.assertFalse(pending.done())
            finally:
                release.set()
            self.assertEqual(pending.result(), {"answer": "Clock?"})

    def test_browser_headers_and_origin_checks(self):
        request = self.http()
        with request("/") as response:
            self.assertEqual(response.headers.get_content_type(), "text/html")
            self.assertEqual(response.headers["X-Content-Type-Options"], "nosniff")
            policy = response.headers["Content-Security-Policy"]
            self.assertIn("default-src 'self'", policy)
            self.assertIn("frame-ancestors 'none'", policy)
            self.assertIn("script-src 'self' 'wasm-unsafe-eval'", policy)
            self.assertNotIn("'unsafe-eval'", policy)
        with patch.object(host, "ask_source") as ask:
            for headers, code in [
                ({"Host": "other.invalid"}, 403),
                ({"Origin": "https://other.invalid"}, 403),
                ({"X-Relay": "0"}, 400),
                ({"Content-Type": "text/plain"}, 400),
            ]:
                with self.subTest(headers=headers):
                    with self.assertRaises(urllib.error.HTTPError) as err:
                        request("/api/source/ask", b"{}", **headers)
                    with err.exception as response:
                        self.assertEqual(response.code, code)
                        self.assertEqual(response.headers["Cache-Control"], "no-store")
            ask.assert_not_called()

    def test_wasm_policy_only_on_board_and_peek_documents(self):
        get = self.http()
        peek = host.DB.parent / "peek"
        peek.mkdir()
        (peek / "index.html").write_text("<title>Peek</title>")
        (peek / "window.js").write_text("export {}")
        (peek / "surface.wasm").write_bytes(b"\0asm\1\0\0\0")
        with (
            patch.object(host, "PEEK", peek),
            patch.object(host, "LIBRARY", object()),
            patch.object(host, "SOURCE", {"name": "Relay"}),
        ):
            for path, mime, allow in (
                ("/?task=1", "text/html", True),
                ("/peek/", "text/html", True),
                ("/peek/index.html?open=1", "text/html", True),
                ("/library/?next=/peek/", "text/html", False),
                ("/source.html", "text/html", False),
                ("/app.js", "text/javascript", False),
                ("/peek/window.js", "text/javascript", False),
                ("/peek/surface.wasm", "application/wasm", False),
                ("/api/board", "application/json", False),
            ):
                with self.subTest(path=path), get(path) as response:
                    self.assertEqual(response.headers.get_content_type(), mime)
                    policy = response.headers["Content-Security-Policy"]
                    self.assertEqual("'wasm-unsafe-eval'" in policy, allow)
                    self.assertNotIn("'unsafe-eval'", policy)

    def test_matrix_browser_review_and_approval_wake_pending_alerts_only(self):
        request = self.http()
        review = {"version": "a" * 64, "devices": [{**DEVICE, "state": "new"}]}
        approved = {"version": "b" * 64, "devices": [DEVICE]}
        with fixture.write() as c:
            c.executemany(
                "INSERT INTO previews(task,channel,data) VALUES(1,'Matrix',?)",
                [("{}",), ("{}",)],
            )
            c.execute("INSERT INTO matrix_outbox VALUES(1,3,123),(2,1,NULL)")
        wake = self.enterContext(patch.object(host.ALERTS, "set"))

        def reply():
            self.assertTrue(host.MATRIX_LOCK.locked())
            with fixture.write() as c:
                self.assertEqual(
                    c.execute(
                        "SELECT due FROM matrix_outbox WHERE preview=1"
                    ).fetchone()[0],
                    123,
                )
            wake.assert_not_called()
            return {"OK": True, "Review": result}

        for action, body, wire, result in [
            ("devices", {}, {"Action": "devices"}, review),
            (
                "approve",
                {"version": review["version"]},
                {"Action": "approve", "Version": review["version"]},
                approved,
            ),
        ]:
            with (
                matrix_sender(self, wire, reply) as path,
                patch.dict(os.environ, RELAY_MATRIX_SOCKET=path),
                request("/api/matrix/" + action, json.dumps(body).encode()) as response,
            ):
                self.assertEqual(response.headers["Cache-Control"], "no-store")
                self.assertEqual(json.load(response), result)
        wake.assert_called_once_with()
        with fixture.read() as c:
            self.assertEqual(
                [
                    r[0]
                    for r in c.execute("SELECT due FROM matrix_outbox ORDER BY preview")
                ],
                [0, None],
            )
        for endpoint in ["/api/settings", "/api/task/1"]:
            self.assertNotIn(DEVICE["key"], str(host.read(endpoint)))

    def test_matrix_rejects_stale_or_untrusted_requests(self):
        request = self.http()
        view, approve = "/api/matrix/devices", "/api/matrix/approve"
        version = b'{"version":"' + b"a" * 64 + b'"}'
        wake = self.enterContext(patch.object(host.ALERTS, "set"))
        with (
            matrix_sender(self) as sender,
            patch.dict(os.environ, RELAY_MATRIX_SOCKET=sender),
        ):
            for path, body, headers in [
                (view, None, {}),
                (approve, None, {}),
                (view, b"{}", {"X-Relay": "0"}),
                (approve, version, {"Origin": "null"}),
                (view, b"[]", {}),
                (view, version, {}),
                (approve, b"{}", {}),
                (approve, version.replace(b"a", b"A"), {}),
                (approve, b'{"version":"bad",' + version[1:], {}),
                (approve, b'{"extra":false,' + version[1:], {}),
                (approve, b'{"key":"private",' + version[1:], {}),
                ("/api/cli", b'["matrix","devices"]', {}),
            ]:
                with self.assertRaises(urllib.error.HTTPError) as err:
                    request(path, body, **headers)
                with err.exception as resp:
                    self.assertIn(resp.code, (400, 403, 409))
                    self.assertNotIn(b"private", resp.read())

        def response(devices, digest="b" * 64):
            review = {"version": digest, "devices": devices}
            return json.dumps({"OK": True, "Review": review}).encode() + b"\n"

        wire = {"Action": "approve", "Version": "a" * 64}
        valid = response([DEVICE])
        for raw in [
            b'{"OK":false}\n',
            b'{"OK":true,"Review":{"secret":"private"}}\n',
            b'{"OK":false,' + valid[1:],
            b'{"secret":"private",' + valid[1:],
            valid.replace(b'"version":', b'"version":"private","version":'),
            valid.replace(b'"id":', b'"id":"private","id":'),
            response([DEVICE], "a" * 64),
            response([DEVICE, DEVICE]),
            response([{**DEVICE, "state": "changed"}]),
            response([{**DEVICE, "secret": "private"}]),
            response([{**DEVICE, "key": "private"}]),
            response([{**DEVICE, "ready": 1}]),
        ]:
            with (
                matrix_sender(self, wire, raw) as sender,
                patch.dict(os.environ, RELAY_MATRIX_SOCKET=sender),
                self.assertRaises(urllib.error.HTTPError) as err,
            ):
                request(approve, version)
            with err.exception as resp:
                self.assertEqual(resp.code, 409)
                self.assertNotIn(b"private", resp.read())
        wake.assert_not_called()

    def test_private_projection_reader_does_not_fall_back_on_errors(self):
        get = self.http()
        path = Path("/reader")
        with (
            patch.object(host, "PEEK_READER", path),
            patch.object(host.subprocess, "run") as run,
        ):
            for endpoint, args, payload in [
                ("/api/peek", [], {"tasks": []}),
                ("/api/board", ["board"], []),
            ]:
                run.side_effect = None
                run.return_value.stdout = json.dumps(payload).encode()
                self.assertEqual(host.read(endpoint), payload)
                self.assertEqual(
                    run.call_args.args[0], [path, host.DB.absolute(), *args]
                )
                self.assertEqual(run.call_args.kwargs["env"], {"LANG": "C.UTF-8"})
                for error in [
                    subprocess.CalledProcessError(75, "hidden"),
                    subprocess.TimeoutExpired("hidden", 1),
                    OSError("hidden"),
                ]:
                    run.side_effect = error
                    with self.assertRaises(urllib.error.HTTPError) as failure:
                        get(endpoint, **{"Accept-Encoding": "gzip"})
                    with failure.exception as response:
                        self.assertEqual(response.code, 503)
                        self.assertEqual(response.headers["Cache-Control"], "no-store")
                        self.assertNotIn(b"hidden", response.read())

    def test_static_compression_and_revalidation_exclude_private_data(self):
        get = self.http()
        with get("/app.js", **{"Accept-Encoding": "gzip;q=0"}) as response:
            self.assertNotIn("Content-Encoding", response.headers)
            plain = response.read()
            original = response.headers["ETag"]
        headers = {"Accept-Encoding": "br, gzip", "If-None-Match": original}
        with get("/app.js", **headers) as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(response.headers["Cache-Control"], "private, no-cache")
            self.assertEqual(response.headers["Content-Encoding"], "gzip")
            self.assertEqual(response.headers["Vary"], "Accept-Encoding")
            self.assertEqual(gzip.decompress(response.read()), plain)
            headers["If-None-Match"] = response.headers["ETag"]
        with self.assertRaises(urllib.error.HTTPError) as cached:
            get("/app.js", **headers)
        with cached.exception as response:
            self.assertEqual(response.code, 304)
            self.assertEqual(response.read(), b"")
        for endpoint in ["/api/peek", "/api/board", "/api/task/1"]:
            with get(endpoint, **headers) as response:
                self.assertEqual(response.headers["Cache-Control"], "no-store")
                self.assertNotIn("Content-Encoding", response.headers)
                self.assertNotIn("ETag", response.headers)
                self.assertTrue(json.load(response))

    def test_unsupported_routes(self):
        for invalid in [
            {**adapters.DEFAULT, "speed": "ultrafast"},
            {**adapters.DEFAULT, "effort": "unlisted"},
            {**adapters.LOCAL, "speed": "fast"},
            {"worker": "subq", "model": "old-version"},
        ]:
            with self.assertRaises(ValueError):
                host.change({"op": "assign", "id": 1, "rev": 0, **invalid})
        with patch.dict(os.environ, RELAY_CODEX_SOCKET="/missing/test/socket"):
            models = adapters.catalog()["models"]
            self.assertFalse(any(m["worker"] == "openai" for m in models))
            with self.assertRaises(ValueError):
                host.change(
                    {
                        "op": "start",
                        "id": 1,
                        "rev": 0,
                        "confirm": True,
                        "expectedLive": True,
                    }
                )
        self.assertEqual(host.read("/api/board")[0]["stage"], "Ready")

    def test_stale_tab(self):
        host.change(
            {
                "op": "assign",
                "id": 1,
                "rev": 0,
                "worker": "subq",
                "model": "subq-savant-1.5",
            }
        )
        with (
            patch.dict(os.environ, RELAY_SUBQ_URL="https://example.invalid/"),
            patch.object(host, "completion") as send,
        ):
            for params in [{}, {"expectedLive": False}, {"expectedLive": 1}]:
                with self.assertRaisesRegex(ValueError, "destination"):
                    host.change(
                        {"op": "start", "id": 1, "rev": 1, "confirm": True, **params}
                    )
            send.assert_not_called()


@unittest.skipUnless(clients.BRIDGE, "Build the native Codex client first")
class Protocol(unittest.TestCase):
    def client(self, mode="priority", *, target=PARENT):
        self.sent = []
        calls = [
            ("account/read", ACCOUNT),
            (
                "model/list",
                {
                    "data": [
                        {
                            "model": MODEL,
                            "supportedReasoningEfforts": [{"reasoningEffort": "ultra"}],
                            "serviceTiers": [{"id": "priority"}],
                        }
                    ]
                },
            ),
            (
                "thread/start",
                {
                    "thread": {"id": target, "ephemeral": True},
                    "model": MODEL,
                    "modelProvider": "openai",
                    "approvalPolicy": "never",
                    "sandbox": {"type": "readOnly"},
                    "isolatedDynamicTools": True,
                    "reasoningEffort": "ultra",
                    "serviceTier": mode,
                },
            ),
            ("turn/start", {"turn": {"id": TURN}}),
        ]
        messages = [
            {
                "method": "item/completed",
                "params": {
                    "threadId": PARENT,
                    "turnId": TURN,
                    "item": {
                        "type": "agentMessage",
                        "phase": "commentary",
                        "text": "Progress",
                    },
                },
            },
            {
                "method": "item/completed",
                "params": {
                    "threadId": PARENT,
                    "turnId": TURN,
                    "item": {
                        "type": "agentMessage",
                        "phase": "final_answer",
                        "text": "Final",
                    },
                },
            },
            {
                "method": "turn/completed",
                "params": {
                    "threadId": PARENT,
                    "turn": {"id": TURN, "status": "completed"},
                },
            },
        ]
        return wire_client(self, self.sent, calls, messages)

    def test_transport(self):
        with self.client() as client:
            text = client.complete(MODEL, "ultra", "fast", "test input")
        self.assertEqual(text, "Final")
        calls = [request["params"] for request in self.sent]
        self.assertTrue(calls[2]["ephemeral"])
        self.assertFalse(calls[2]["allowProviderModelFallback"])
        self.assertEqual(calls[3]["serviceTierForTurn"], "priority")
        self.assertEqual(calls[3]["effort"], "ultra")
        self.assertEqual(calls[3]["input"][0]["text"], "test input")

    def test_large_escaped_prompt_survives_the_second_frame(self):
        prompt = '🪶\t\n"\\' * 131072
        self.assertEqual(len(prompt.encode()), 1048576)
        with self.client() as client:
            self.assertEqual(client.complete(MODEL, "ultra", "fast", prompt), "Final")
        self.assertEqual(self.sent[-1]["params"]["input"][0]["text"], prompt)
        with self.client() as client, self.assertRaises(clients.Unavailable):
            client.complete(MODEL, "ultra", "fast", prompt + "x")
        self.assertEqual(self.sent[-1]["method"], "thread/start")

    def test_long_temporary_thread_identity_withholds_prompt(self):
        with (
            self.client(target="x" * 254) as client,
            self.assertRaises(clients.Unavailable),
        ):
            client.complete(MODEL, "ultra", "fast", "private")
        self.assertEqual(self.sent[-1]["method"], "thread/start")

    def test_expired_open_check_does_not_begin_a_turn(self):
        with self.client() as client, patch.object(clients, "time") as clock:
            clock.monotonic.return_value = 10

            def delay(target):
                self.assertEqual(target, PARENT)
                clock.monotonic.return_value += client.timeout

            with self.assertRaises(clients.Unavailable):
                client.complete(MODEL, "ultra", "fast", "private", on_open=delay)
        self.assertEqual(self.sent[-1]["method"], "thread/start")

    def test_unconfirmed_mode_withholds_prompt(self):
        for mode, speed in [("default", "fast"), ("priority", "ultrafast")]:
            with self.client(mode) as client, self.assertRaises(clients.Unavailable):
                client.complete(MODEL, "ultra", speed, "private content")
            self.assertNotIn("private content", str(self.sent))
