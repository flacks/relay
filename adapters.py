"""Explicit model routing and simulation boundaries."""

import json
import os
import re
import socket
import subprocess
import threading
import time
from functools import lru_cache
from pathlib import Path

import codex_rpc
import git_project
import provider_http

STRATA = "qwen4-35b-a3b"
MODELS = {
    "strata": [STRATA],
    "openai": list(codex_rpc.ASTRA),
    "subq": ["subq-savant-1.5"],
}
PROJECTS = {
    "Sundial": {
        "theme.css": "/* Clock labels must stay visible in narrow panels. */\n.clock { min-width: 480px; color: #131514; }\n"
    },
    "Fieldnotes": {
        "guide.md": "# Fieldnotes\n\nChanges are reviewed before publishing.\n\n## Install\n\nDownload the archive and run the launcher.\n"
    },
    "Canopy": {
        "layout.css": "/* Mobile layout */\n.card { max-width: 100%; padding: 12px; }\n"
    },
    **git_project.REGISTERED,
}


DEFAULT = {
    "worker": "openai",
    "model": "gpt-6.3-astra",
    "effort": "medium",
    "speed": "standard",
}
LOCAL = {"worker": "strata", "model": STRATA, "effort": "", "speed": "standard"}
_CACHE = {}
_LOCK = threading.Lock()


def live(worker):
    if worker == "strata":
        return os.getenv("RELAY_STRATA") == "live"
    if worker == "openai":
        return bool(os.getenv("RELAY_CODEX_SOCKET"))
    return worker == "subq" and bool(os.getenv("RELAY_SUBQ_URL"))


@lru_cache(maxsize=64)
def _policy(raw):
    # Cache only pure decisions. The live flags and model capabilities form
    # part of the key, never the prompt, endpoint or account details.
    try:
        return subprocess.run(
            [Path(__file__).resolve().with_name("relay"), "engine", "providers"],
            input=raw,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env={"LANG": "C.UTF-8"},
            timeout=8,
            check=True,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        raise ValueError("Provider policy unavailable.") from None


def _route(op, **params):
    flags = {w: live(w) for w in MODELS}
    if flags["openai"] and (
        op == "catalog" or (op == "select" and params["worker"] == "openai")
    ):
        params["models"] = astra()
    raw = json.dumps({"op": op, **flags, **params}, allow_nan=False).encode()
    if len(raw) > 8192:
        raise ValueError("Invalid provider request.")
    reply = json.loads(_policy(raw))
    if reply.get("error"):
        raise ValueError(reply["error"])
    return reply


def astra():
    path = os.getenv("RELAY_CODEX_SOCKET")
    if not path:
        return [
            m
            for m in json.loads(_policy(b'{"op":"catalog"}'))["models"]
            if m["worker"] == "openai"
        ]
    with _LOCK:
        now = time.monotonic()
        if path in _CACHE and now < _CACHE[path][0]:
            return _CACHE[path][1]
        try:
            with codex_rpc.connect(path, timeout=8) as client:
                models = client.models()
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            models = []
        _CACHE[path] = (now + (120 if models else 10), models)
        return models


def catalog():
    return _route("catalog")


def check_route(worker, data):
    _route("check", worker=worker, expectedLive=data.get("expectedLive", False))


def _decision(worker, data):
    # Reject unknown names before opening even the read-only Codex catalog.
    if not isinstance(worker, str) or data.get("model") not in MODELS.get(worker, []):
        raise ValueError("Invalid provider model.")
    modes = {k: data[k] for k in ("effort", "speed") if k in data}
    if not all(isinstance(value, str) for value in modes.values()):
        raise ValueError("Model or mode unavailable. Refresh and choose another.")
    return _route("select", worker=worker, model=data["model"], **modes)


def selection(data):
    return _decision(data.get("worker"), data)["selected"]


def saved_completion(data, head, on_open):
    path = os.getenv("RELAY_CODEX_SOCKET")
    if not path:
        raise codex_rpc.Unavailable()
    with codex_rpc.connect(path) as client:
        return client.saved_turn(
            data["model"],
            data["effort"],
            data["speed"],
            data["input"],
            thread_id=head["thread"],
            last_turn=head["turn"],
            fork=head["mode"] == "fork",
            on_open=on_open,
        )


def completion(worker, data, *, on_open=None):
    route = _decision(worker, data)
    if route["transport"] == "simulate":
        return json.dumps(
            {
                "action": "finish",
                "summary": "Simulated response. No inference or external traffic.",
            }
        )
    if route["transport"] == "codex":
        selected = route["selected"]
        with codex_rpc.connect(os.environ["RELAY_CODEX_SOCKET"]) as client:
            return client.complete(
                selected["model"],
                selected["effort"],
                selected["speed"],
                data["input"],
                on_open=on_open,
            )
    if route["transport"] == "http":
        return provider_http.request(worker, data)
    raise ValueError("Provider policy unavailable.")


def send_matrix(path, alert):
    """A separate, paired sender owns room access and encryption."""
    if (
        set(alert) != {"ID", "Project", "Reason"}
        or not re.fullmatch(r"relay-[1-9][0-9]{0,19}", alert["ID"])
        or alert["Reason"]
        not in ("Review requested", "Testing requested", "Intervention required")
    ):
        return False
    reply = _matrix_exchange(path, alert, 64)
    return bool(re.fullmatch(rb'\{[ \t]*"OK"[ \t]*:[ \t]*true[ \t]*\}\n', reply))


def _matrix_exchange(path, request, limit):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
        deadline = time.monotonic() + 75
        conn.settimeout(75)
        conn.connect(path)
        conn.settimeout(max(0, deadline - time.monotonic()))
        conn.sendall(json.dumps(request).encode() + b"\n")
        reply = bytearray()
        while len(reply) < limit and not reply.endswith(b"\n"):
            conn.settimeout(max(0, deadline - time.monotonic()))
            chunk = conn.recv(limit - len(reply))
            if not chunk:
                break
            reply.extend(chunk)
        if not reply.endswith(b"\n") or reply.count(b"\n") != 1:
            raise ValueError("Incomplete Matrix reply.")
        return bytes(reply)


def _matrix_json(raw):
    def unique(pairs):
        data = dict(pairs)
        if len(data) != len(pairs):
            raise ValueError()
        return data

    return json.loads(raw.decode(), object_pairs_hook=unique)


def matrix_devices(path, action, body):
    # The browser may authorize a version, never supply identities or keys.
    data = _matrix_json(body)
    version = re.compile("[a-f0-9]{64}")
    if action == "devices" and data == {}:
        request = {"Action": "devices"}
    elif (
        action == "approve"
        and isinstance(data, dict)
        and set(data) == {"version"}
        and version.fullmatch(data["version"])
    ):
        request = {"Action": "approve", "Version": data["version"]}
    else:
        raise ValueError()

    result = _matrix_json(_matrix_exchange(path, request, 128 * 1024))
    if set(result) != {"OK", "Review"} or result["OK"] is not True:
        raise ValueError()
    review = result["Review"]
    if (
        set(review) != {"version", "devices"}
        or not version.fullmatch(review["version"])
        or (action == "approve" and review["version"] == data["version"])
        or not isinstance(review["devices"], list)
        or not 1 <= len(review["devices"]) <= 256
    ):
        raise ValueError()
    seen = set()
    for device in review["devices"]:
        if (
            set(device) != {"id", "name", "key", "state", "optional", "ready"}
            or not isinstance(device["id"], str)
            or not 1 <= len(device["id"]) <= 255
            or not device["id"].isprintable()
            or device["id"] in seen
            or not isinstance(device["name"], str)
            or len(device["name"]) > 512
            or not device["name"].isprintable()
            or not re.fullmatch("[A-Za-z0-9+/]{43}", device["key"])
            or device["state"] not in ("approved", "new", "changed", "removed")
            or (action == "approve" and device["state"] != "approved")
            or type(device["optional"]) is not bool
            or type(device["ready"]) is not bool
        ):
            raise ValueError()
        seen.add(device["id"])
    return review


# Simulated, project-scoped memory-mcp search. No client or credentials.
def memory_search(project, title):
    fixtures = {
        "Sundial": ("clock", "Preserve the existing clock label color."),
        "Fieldnotes": ("install", "The installation guide targets offline installs."),
        "Canopy": ("card", "Check the card at a 320px viewport as well as on desktop."),
    }
    if project not in fixtures:
        return []
    term, decision = fixtures[project]
    return [decision] if term in title.lower() else []
