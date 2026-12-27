"""Bounded, single-turn Codex app-server transport on a private Unix socket."""

import json
import socket
import time
from contextlib import contextmanager

TIERS = {"standard": "default", "fast": "priority", "ultrafast": "ultrafast"}
EFFORTS = ("low", "medium", "high", "xhigh", "max", "ultra")
ASTRA = {"gpt-6.3-astra": "GPT-6.3 Astra", "gpt-6.2-astra": "GPT-6.2 Astra"}


class Unavailable(ValueError):
    def __init__(self):
        super().__init__(
            "Codex did not confirm this model and mode. Check the login and refresh."
        )


class Client:
    def __init__(self, conn, stream, timeout):
        self.conn, self.stream = conn, stream
        self.deadline = time.monotonic() + timeout
        self.counter = 0

    def messages(self):
        while True:
            left = self.deadline - time.monotonic()
            if left <= 0:
                raise TimeoutError()
            self.conn.settimeout(left)
            line = self.stream.readline(4 * 1024 * 1024)
            if not line.endswith(b"\n"):
                raise Unavailable()
            msg = json.loads(line)
            # No server-initiated approvals, tool calls or fallback models.
            if ("method" in msg and "id" in msg) or msg.get("method") in (
                "model/rerouted",
                "error",
            ):
                raise Unavailable()
            yield msg

    def rpc(self, method, params=None, notify=False):
        request = {"method": method}
        if params is not None:
            request["params"] = params
        if not notify:
            self.counter += 1
            request["id"] = self.counter
        self.conn.sendall(json.dumps(request).encode() + b"\n")
        if not notify:
            for msg in self.messages():
                if "id" in msg:
                    if msg["id"] != self.counter or "result" not in msg:
                        raise Unavailable()
                    return msg["result"]

    def models(self):
        if not self.rpc("account/read", {"refreshToken": False}).get("account"):
            raise Unavailable()
        rows = {}
        params = {"limit": 100}
        for _ in range(5):
            page = self.rpc("model/list", params)
            for m in page["data"]:
                model = m["model"]
                if model not in ASTRA or m.get("hidden"):
                    continue
                efforts = {r["reasoningEffort"] for r in m["supportedReasoningEfforts"]}
                tiers = {r["id"] for r in m.get("serviceTiers", [])}
                rows[model] = {
                    "worker": "openai",
                    "model": model,
                    "label": ASTRA[model],
                    "live": True,
                    "efforts": [e for e in EFFORTS if e in efforts],
                    "speeds": [
                        s
                        for s, tier in TIERS.items()
                        if s == "standard" or tier in tiers
                    ],
                }
            if not page.get("nextCursor") or len(rows) == len(ASTRA):
                break
            params["cursor"] = page["nextCursor"]
        return [rows[m] for m in ASTRA if m in rows and rows[m]["efforts"]]

    def complete(self, model, effort, speed, prompt):
        if not any(
            m["model"] == model and effort in m["efforts"] and speed in m["speeds"]
            for m in self.models()
        ):
            raise Unavailable()
        tier = TIERS[speed]
        thread = self.rpc(
            "thread/start",
            {
                "model": model,
                "modelProvider": "openai",
                "ephemeral": True,
                "isolatedDynamicTools": True,
                "dynamicTools": [],
                "environments": [],
                "allowProviderModelFallback": False,
                "baseInstructions": "Answer only the supplied input.",
                "developerInstructions": "No tools or external actions. Return only the requested data.",
                "sandbox": "read-only",
                "approvalPolicy": "never",
                "serviceTier": tier,
                "config": {"model_reasoning_effort": effort},
            },
        )
        if not (
            thread["model"] == model
            and thread["modelProvider"] == "openai"
            and thread["reasoningEffort"] == effort
            and thread["serviceTier"] == tier
            and thread["isolatedDynamicTools"] is True
            and thread["thread"]["ephemeral"] is True
            and thread["sandbox"]["type"] == "readOnly"
            and thread["approvalPolicy"] == "never"
        ):
            raise Unavailable()
        thread_id = thread["thread"]["id"]
        turn = self.rpc(
            "turn/start",
            {
                "threadId": thread_id,
                "input": [{"type": "text", "text": prompt, "text_elements": []}],
                "effort": effort,
                "serviceTierForTurn": tier,
            },
        )["turn"]["id"]
        answer = ""
        for msg in self.messages():
            data = msg.get("params", {})
            if data.get("threadId") != thread_id:
                continue
            if msg.get("method") == "item/completed" and data.get("turnId") == turn:
                item = data["item"]
                if item["type"] == "agentMessage" and item.get("phase") in (
                    None,
                    "final_answer",
                    "finalAnswer",
                ):
                    answer = item["text"].strip()
            if msg.get("method") == "turn/completed" and data["turn"]["id"] == turn:
                if (
                    data["turn"]["status"] != "completed"
                    or not 0 < len(answer.encode()) <= 64000
                ):
                    raise Unavailable()
                return answer


@contextmanager
def connect(path, timeout=180):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
        conn.settimeout(timeout)
        conn.connect(path)
        with conn.makefile("rb") as stream:
            client = Client(conn, stream, timeout)
            client.rpc(
                "initialize",
                {
                    "clientInfo": {"name": "relay", "version": "0.1.0"},
                    "capabilities": {"experimentalApi": True},
                },
            )
            client.rpc("initialized", notify=True)
            yield client
