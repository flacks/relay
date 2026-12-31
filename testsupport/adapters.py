"""Explicit model routing and simulation boundaries."""

import json
import os
import subprocess
import threading
import time
from functools import lru_cache
from pathlib import Path

from testsupport import clients, git_project

STRATA = "qwen4-35b-a3b"
MODELS = {
    "strata": [STRATA],
    "openai": ["gpt-6.3-astra", "gpt-6.2-astra"],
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
            [Path(__file__).resolve().parents[1] / "relay", "engine", "providers"],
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
            models = clients.Codex(path, timeout=8).models()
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
        raise clients.Unavailable()
    return clients.Codex(path).saved_turn(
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
        return clients.Codex(os.environ["RELAY_CODEX_SOCKET"]).complete(
            selected["model"],
            selected["effort"],
            selected["speed"],
            data["input"],
            on_open=on_open,
        )
    if route["transport"] == "http":
        return clients.request(worker, data)
    raise ValueError("Provider policy unavailable.")


def send_matrix(path, alert):
    """The separate, paired sender owns room access and encryption."""
    try:
        body = json.dumps(alert, ensure_ascii=False, allow_nan=False)
        return clients.matrix(path, "send", body) is True
    except (ValueError, TypeError):
        return False


def matrix_devices(path, action, body):
    if action not in ("devices", "approve"):
        raise ValueError("Unknown Matrix action.")
    return clients.matrix(path, action, body.decode())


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
