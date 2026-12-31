"""Loopback checks with disposable callbacks and no project or provider access."""

import http.client
import json
import socket
import subprocess
import unittest
from unittest.mock import Mock, patch

from testsupport import host, library, web_server


class BoardServer(unittest.TestCase):
    def setUp(self):
        self.callback = Mock(return_value=web_server.Reply(200, b"{}"))
        self.binary = host.native("relay-web")
        self.assertIsNotNone(self.binary)
        self.server = self.enterContext(web_server.serve(self.binary, 0, self.callback))
        self.port = self.server.server_port

    def post(self, path, data, *origins):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=4)
        try:
            conn.putrequest("POST", path)
            conn.putheader("Content-Type", "application/json; charset=UTF-8")
            conn.putheader("X-Relay", "1")
            for origin in origins:
                conn.putheader("Origin", origin)
            conn.putheader("Content-Length", str(len(data)))
            conn.endheaders(data)
            res = conn.getresponse()
            return res.status, res.read()
        finally:
            conn.close()

    def get(self, path, **headers):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=4)
        try:
            conn.request("GET", path, headers=headers)
            with conn.getresponse() as res:
                return res.status, res.headers, res.read()
        finally:
            conn.close()

    def test_matrix_requires_one_origin_and_an_exact_route(self):
        origin = f"http://127.0.0.1:{self.port}"
        for path in host.MATRIX_ROUTES:
            for origins in ((), (origin, origin), (origin, "null")):
                self.assertEqual(self.post(path, b"{}", *origins)[0], 403)
            self.assertEqual(self.post(path + "?a", b"{}", origin)[0], 403)
            self.callback.assert_not_called()
            raw = b'{ "key": 3, "key": 4 }'
            self.assertEqual(self.post(path, raw, origin)[0], 200)
            self.callback.assert_called_once()
            self.assertEqual(self.callback.call_args.kwargs["body"], raw.decode())
            self.callback.reset_mock()

    def test_fragmented_edit_and_binary_response(self):
        raw = json.dumps({"text": "日本語\n" * 10000}, ensure_ascii=False).encode()
        data = raw.ljust(library.EDIT_LIMIT)
        for path in ("/api/action", "/api/library/read", "/api/unknown"):
            self.assertEqual(self.post(path, raw)[0], 400)
        self.callback.assert_not_called()
        binary = bytes(range(256)) * 4097
        self.callback.return_value = web_server.Reply(200, binary, "application/wasm")
        for path in host.EDIT_ROUTES:
            self.assertEqual(self.post(path, data), (200, binary))
            self.callback.assert_called_once()
            info = self.callback.call_args.kwargs
            self.assertEqual((info["op"], info["path"]), ("library-request", path))
            self.assertEqual(info["body"], data.decode())
            self.assertFalse(info["gzip"])
            self.callback.reset_mock()

    def test_searches_match_across_cli_and_browser(self):
        query = '日本語 🌙\n"quoted" \\ private'
        for op, fields, args in (
            ("guides", {"rev": 0}, ["0"]),
            ("memories", {"rev": 35}, ["35"]),
            ("reviews", {}, []),
        ):
            with self.subTest(op=op):
                body = json.dumps({"id": 9, **fields, "query": query}).encode()
                cli = json.dumps([op, "9", *args, query], ensure_ascii=False).encode()
                self.assertEqual(self.post("/api/" + op, body)[0], 200)
                self.assertEqual(self.post("/api/cli", cli)[0], 200)
                browser, terminal = self.callback.call_args_list
                self.assertEqual(browser, terminal)
                frame = terminal.kwargs
                self.assertEqual(frame["op"], op)
                self.assertEqual(frame["task_id"], 9)
                self.assertEqual(frame["body"], query)
                self.assertEqual(frame["rev"], fields.get("rev", 0))
                self.callback.reset_mock()

    def test_bad_searches_never_reach_the_host(self):
        for path, data in (
            ("guides", b'{"id":9,"rev":true,"query":"q"}'),
            ("memories", b'{"id":9,"rev":0,"query":"q","project":"elsewhere"}'),
            ("reviews", b'{"id":9,"query":"q","query":"other"}'),
            ("history", b'{"id":9,"phrase":null}'),
        ):
            self.assertEqual(self.post("/api/" + path, data)[0], 409)
        self.callback.assert_not_called()

    def test_native_routes_pass_checked_arguments(self):
        for path, expected in (
            ("/api/board", {"op": "read", "path": "/api/board"}),
            ("/api/task/99?before=31", {"op": "task", "task_id": 99, "before": 31}),
            ("/api/commits/2", {"op": "commits", "task_id": 2}),
            ("/api/handoff/1", {"op": "handoff", "task_id": 1}),
            ("/api/handoff?project=A%2BB", {"op": "project", "project": "A+B"}),
            (
                "/api/milestone/5?project=%CE%94+%26+API",
                {"op": "milestone", "task_id": 5, "project": "Δ & API"},
            ),
        ):
            with self.subTest(path=path):
                status, headers, _ = self.get(path, **{"Accept-Encoding": "gzip"})
                self.assertEqual(status, 200)
                self.assertEqual(headers["Cache-Control"], "no-store")
                self.callback.assert_called_once()
                info = self.callback.call_args.kwargs
                self.assertEqual({k: info[k] for k in expected}, expected)
                self.assertFalse(info["gzip"])
                self.callback.reset_mock()

    def test_unknown_routes_do_not_invoke_host(self):
        for path in (
            "/api/task/1/2",
            "/api/task/2?before=not-a-cursor",
            "/api/commits/-1",
            "/api/handoff?project=A&project=B",
            "/api/patch/1/" + "A" * 40,
            "/library.html",
            "/peek/unknown.js",
        ):
            with self.subTest(path=path):
                status, headers, body = self.get(path)
                self.assertEqual(status, 404 if path.startswith("/peek/") else 409)
                self.assertEqual(headers["Cache-Control"], "no-store")
                self.assertNotIn(
                    "'wasm-unsafe-eval'", headers["Content-Security-Policy"]
                )
                self.assertIsInstance(json.loads(body), dict)
        self.callback.assert_not_called()

    def test_host_keeps_asset_gates_and_patch_approval(self):
        self.callback.side_effect = host.serve_request
        with (
            patch.object(host, "SOURCE", None),
            patch.object(host, "LIBRARY", None),
            patch.object(host, "LIBRARY_EDITOR", None),
        ):
            for path in ("/library/", "/library.js", "/source.css", "/source.html"):
                self.assertEqual(self.get(path)[0], 409)
        oid = "abc123def0" * 4
        with patch.object(host, "download", return_value="patch") as approved:
            status, headers, body = self.get(f"/api/patch/18/{oid}")
            self.assertEqual((status, body), (200, b"patch"))
            approved.assert_called_once_with(18, oid)
            self.assertEqual(headers.get_filename(), "relay-18-abc123def.patch")
            self.assertEqual(headers["Cache-Control"], "no-store")

    def test_callback_exception_is_redacted_and_never_retried(self):
        self.callback.side_effect = RuntimeError("private detail")
        status, body = self.post("/api/action", b"{}")
        self.assertEqual(status, 500)
        self.assertNotIn(b"private", body)
        self.callback.assert_called_once()

    def test_document_policies_on_load_and_revalidation(self):
        default = (
            "default-src 'self'; object-src 'none'; "
            "base-uri 'none'; frame-ancestors 'none'"
        )
        wasm = default + "; script-src 'self' 'wasm-unsafe-eval'"
        board = wasm + "; frame-src http://127.0.0.1:8493"
        tag = '"board"'
        for path, status, etag, expected in (
            ("/", 200, tag, board),
            ("/?task=1", 200, tag, board),
            ("/peek/?project=demo", 200, tag, wasm),
            ("/source.html", 200, tag, wasm),
            ("/library/", 200, tag, wasm),
            ("/?project=demo", 200, "", default),
            ("/peek/", 404, tag, default),
            ("/", 500, tag, default),
        ):
            with self.subTest(path=path, status=status, etag=etag):
                self.callback.return_value = web_server.Reply(
                    status, b"<html></html>", "text/html", etag=etag
                )
                actual, headers, _ = self.get(path)
                self.assertEqual(actual, status)
                self.assertEqual(headers["Content-Security-Policy"], expected)
                actual, headers, _ = self.get(path, **{"If-None-Match": tag})
                code = 304 if status == 200 and etag else status
                self.assertEqual(actual, code)
                self.assertEqual(headers["Content-Security-Policy"], expected)

    def test_child_exits_when_callback_pipe_closes(self):
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            fd = listener.fileno()
            with subprocess.Popen(
                [self.binary, str(fd), str(listener.getsockname()[1])],
                pass_fds=(fd,),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                env={"LANG": "C.UTF-8"},
            ) as child:
                try:
                    output, _ = child.communicate(timeout=4)
                    self.assertEqual(output, b"ready\n")
                    self.assertEqual(child.returncode, 0)
                finally:
                    if child.poll() is None:
                        child.kill()

    def test_child_exit_stops_supervisor(self):
        self.server.children[0].terminate()
        self.assertTrue(self.server.stopped.wait(4))
        with self.assertRaises(RuntimeError):
            self.server.wait()
