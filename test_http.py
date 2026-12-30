"""Exercise provider requests against disposable loopback listeners only."""

import json
import os
import tempfile
import threading
import unittest
from contextlib import contextmanager, suppress
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch

import adapters
import host
import provider_http
import related
import source_ask
from test_ask import REQ, SOURCE

CHAT = "/v1/chat/completions"
PROMPT = 'Private fixture · "quoted" Δ 🪶\nnext line\twith \\literal\\n'
TOKENS = {"strata": "strata-fixture-only", "subq": "subq-fixture-only"}


@contextmanager
def http_server(response, *, status=200, headers=None):
    """Yield a loopback origin and recorded (path, headers, raw body) calls."""
    calls = []
    body = response if isinstance(response, bytes) else host.dump(response).encode()

    class Handler(BaseHTTPRequestHandler):
        timeout = 3

        def log_message(self, *args):
            pass

        def do_POST(self):
            size = int(self.headers.get("Content-Length", 0))
            calls.append((self.path, self.headers, self.rfile.read(size)))
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            for key, value in (headers or {}).items():
                self.send_header(key, value)
            # A bounded client may close after reading only the headers.
            with suppress(BrokenPipeError, ConnectionResetError):
                self.end_headers()
                self.wfile.write(body)

        do_GET = do_POST  # Catch clients that follow a redirect as a GET.

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, args=(0.01,))
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}", calls
        finally:
            server.shutdown()
            thread.join()


def answer(text):
    return {
        "choices": [
            {"message": {"role": "assistant", "content": text}, "finish_reason": "stop"}
        ],
        "usage": {"prompt_tokens": 20},
    }


def worker_request(worker):
    task = {"worker": worker, "model": adapters.MODELS[worker][0], "title": PROMPT}
    return host.engine(op="request", task=task)


class Simulated(unittest.TestCase):
    def test_disabled_routes_never_need_a_credential_or_provider(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            http_server(answer("Unexpected")) as (url, calls),
            patch.dict(
                os.environ,
                CREDENTIALS_DIRECTORY=tmp,
                RELAY_STRATA="mock",
                RELAY_STRATA_URL=url + CHAT,
                RELAY_SUBQ_URL="",
            ),
        ):
            for worker in TOKENS:
                reply = adapters.completion(worker, worker_request(worker))
                self.assertIn("Simulated", json.loads(reply)["summary"])
            self.assertFalse(calls)

    def test_unavailable_client_does_not_simulate_a_live_response(self):
        with (
            patch.object(provider_http, "BINARY", None),
            patch.dict(
                os.environ, RELAY_STRATA="live", RELAY_SUBQ_URL="https://unused.invalid"
            ),
        ):
            for worker in TOKENS:
                with self.assertRaises(ValueError):
                    adapters.completion(worker, worker_request(worker))


@unittest.skipUnless(provider_http.BINARY, "Build the native HTTP client first")
class Providers(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for name, token in TOKENS.items():
            (self.root / name).write_text(token + "\n")
        self.enterContext(
            patch.dict(
                os.environ,
                CREDENTIALS_DIRECTORY=str(self.root),
                RELAY_STRATA="live",
                RELAY_STRATA_URL="",
                RELAY_SUBQ_URL="",
                RELAY_CODEX_SOCKET="",
                RELAY_EMBED_URL="",
                NO_PROXY="127.0.0.1",
                no_proxy="127.0.0.1",
            )
        )

    def chat_payload(self, call, worker):
        path, headers, raw = call
        self.assertEqual(path, CHAT)
        self.assertEqual(headers.get_content_type(), "application/json")
        self.assertEqual(headers.get_all("Authorization"), ["Bearer " + TOKENS[worker]])
        for token in TOKENS.values():
            self.assertNotIn(token.encode(), raw)
        return json.loads(raw)

    def test_worker_round_trip_and_per_provider_credentials(self):
        with http_server(answer(" \n" + PROMPT + " \n")) as (url, calls):
            os.environ["RELAY_STRATA_URL"] = os.environ["RELAY_SUBQ_URL"] = url + CHAT
            for worker in TOKENS:
                request = worker_request(worker)
                self.assertIn(PROMPT, request["messages"][0]["content"])
                self.assertEqual(adapters.completion(worker, request), PROMPT)
                self.assertEqual(self.chat_payload(calls[-1], worker), request)
            self.assertEqual(len(calls), 2)

    def test_source_question_preserves_roles_and_model(self):
        with http_server(answer("[1] It returns 400.")) as (url, calls):
            os.environ["RELAY_SUBQ_URL"] = url + CHAT
            query = dict(
                REQ, worker="subq", model=adapters.MODELS["subq"][0], expectedLive=True
            )
            result = source_ask.investigate(
                SOURCE, query, host.engine, adapters.completion
            )
        self.assertEqual(result["points"], [{"text": "It returns 400.", "refs": [1]}])
        (call,) = calls
        data = self.chat_payload(call, "subq")
        self.assertEqual(data["model"], query["model"])
        self.assertEqual(data["max_tokens"], 1400)
        self.assertIs(data["stream"], False)
        system, user = data["messages"]
        self.assertEqual(system, {"role": "system", "content": source_ask.INSTRUCTIONS})
        self.assertEqual(user["role"], "user")
        self.assertIn(REQ["question"], user["content"])
        self.assertNotIn("NEVER SEND", user["content"])

    def test_wrong_model_and_streaming_are_rejected_before_dispatch(self):
        with http_server(answer("Unexpected")) as (url, calls):
            os.environ["RELAY_STRATA_URL"] = url + CHAT
            for data in [
                worker_request("subq"),
                dict(worker_request("strata"), stream=True),
            ]:
                with self.assertRaises(ValueError):
                    provider_http.request("strata", data)
            self.assertFalse(calls)

    def test_chat_errors_are_private_and_do_not_fall_back(self):
        request = worker_request("subq")
        private = "private server detail"
        with http_server(answer("Fallback")) as (other, unexpected):
            os.environ["RELAY_STRATA_URL"] = other + CHAT
            for status, response in (
                (401, answer(private)),
                (503, {"error": private}),
                (200, b'{"choices":'),
                (200, b"\xff"),
                (200, {"choices": []}),
                (200, {"choices": [{"message": {}}]}),
                (200, answer(None)),
                (200, answer([private])),
            ):
                with (
                    self.subTest(status=status, response=response),
                    http_server(response, status=status) as (url, calls),
                ):
                    os.environ["RELAY_SUBQ_URL"] = url + CHAT
                    with self.assertRaises(ValueError) as err:
                        adapters.completion("subq", request)
                    for marker in (*TOKENS.values(), "Private fixture", private):
                        self.assertNotIn(marker, str(err.exception))
                    self.assertEqual(len(calls), 1)
            self.assertFalse(unexpected)

    def test_chat_response_byte_limit_counts_trailing_bytes(self):
        request = worker_request("strata")
        limit = host.dump(answer("Δ")).encode().ljust(256000)
        with http_server(limit) as (url, _):
            os.environ["RELAY_STRATA_URL"] = url + CHAT
            self.assertEqual(adapters.completion("strata", request), "Δ")
        with http_server(limit + b"\n") as (url, _):
            os.environ["RELAY_STRATA_URL"] = url + CHAT
            with self.assertRaises(ValueError):
                adapters.completion("strata", request)

    def test_no_redirects_or_environment_proxies(self):
        with http_server(answer("Unexpected")) as (sink, leaked):
            for name in ("HTTP_PROXY", "ALL_PROXY", "http_proxy", "all_proxy"):
                os.environ[name] = sink
            os.environ["NO_PROXY"] = os.environ["no_proxy"] = ""
            for status in (302, 307):
                with http_server(
                    {}, status=status, headers={"Location": sink + CHAT}
                ) as (url, calls):
                    os.environ["RELAY_STRATA_URL"] = url + CHAT
                    os.environ["RELAY_EMBED_URL"] = url + "/api/embed"
                    with self.assertRaises(ValueError):
                        adapters.completion("strata", worker_request("strata"))
                    with self.assertRaises(ValueError):
                        related.scores([PROMPT])
                    self.assertEqual([c[0] for c in calls], [CHAT, "/api/embed"])
            self.assertFalse(leaked)

    def test_missing_or_invalid_credential_never_sends(self):
        request = worker_request("subq")
        path = self.root / "subq"
        path.unlink()
        with http_server(answer("Unexpected")) as (url, calls):
            os.environ["RELAY_SUBQ_URL"] = url + CHAT
            for key in (None, "", "private-key\nextra"):
                if key is not None:
                    path.write_text(key)
                with self.assertRaises(ValueError) as err:
                    adapters.completion("subq", request)
                self.assertNotIn("private-key", str(err.exception))
            self.assertFalse(calls)

    def test_embedding_scores_with_float_vectors_and_ollama_metadata(self):
        reply = {
            "model": "nomic-embed-text",
            "embeddings": [[0.5, 0.0], [0.25, 0.25]],
            "total_duration": 5,
        }
        with http_server(reply) as (url, calls):
            os.environ["RELAY_EMBED_URL"] = url + "/api/embed"
            self.assertEqual(related.scores([PROMPT, "More"]), [707])
            self.assertEqual(len(calls), 1)

    def test_embedding_rejects_wrong_model_malformed_vectors_and_excess_bytes(self):
        valid = {"model": "nomic-embed-text", "embeddings": [[0, 1], [0, 1]]}
        for response in (
            {**valid, "model": "unexpected"},
            {"model": valid["model"]},
            {**valid, "embeddings": [[1, False], [1, 2]]},
            host.dump(valid).encode().ljust(512 * 1024 + 1),
        ):
            with http_server(response) as (url, calls):
                os.environ["RELAY_EMBED_URL"] = url + "/api/embed"
                with self.assertRaises(ValueError):
                    related.scores([PROMPT, "More"])
                (call,) = calls
                self.assertNotIn("Authorization", call[1])
