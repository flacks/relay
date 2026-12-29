"""Explicit model routing and simulation boundaries."""

import json
import os
import re
import socket
import threading
import time
import urllib.request
from pathlib import Path

import codex_rpc
import git_project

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


def check(project, files, edit):
    if set(files) != set(PROJECTS[project]):
        return False, "File set differs from the registered snapshot."
    if edit and files == PROJECTS[project]:
        return False, "No changes to verify."
    if edit and project == "Sundial":
        s = files["theme.css"]
        if "min-width: 0;" not in s or "480px" in s or "color: #131514;" not in s:
            return False, "Expected a zero minimum width and unchanged clock color."
    for text in files.values():
        if not text.strip() or text.count("{") != text.count("}"):
            return False, "Empty file or unbalanced braces."
    return True, "Registered files present and nonempty. Braces balanced." + (
        " Clock minimum width and original color verified."
        if project == "Sundial" and edit
        else ""
    )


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
    return (
        bool(os.getenv("RELAY_CODEX_SOCKET"))
        if worker == "openai"
        else (
            os.getenv("RELAY_STRATA") == "live"
            if worker == "strata"
            else bool(os.getenv("RELAY_SUBQ_URL"))
        )
    )


def astra():
    path = os.getenv("RELAY_CODEX_SOCKET")
    if not path:
        return [
            {
                "worker": "openai",
                "model": model,
                "label": label,
                "live": False,
                "efforts": list(codex_rpc.EFFORTS),
                "speeds": ["standard", "fast"]
                + (["ultrafast"] if model == "gpt-6.2-astra" else []),
            }
            for model, label in codex_rpc.ASTRA.items()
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
    models = astra() + [
        {
            "worker": w,
            "model": MODELS[w][0],
            "label": label,
            "live": live(w),
            "efforts": [],
            "speeds": ["standard"],
        }
        for w, label in [("strata", "Strata · " + STRATA), ("subq", "SubQ Savant 1.5")]
    ]
    return {"default": DEFAULT, "models": models}


def check_route(worker, data):
    # Old cloud clients only knew simulations. Refuse to send on a stale route.
    expected = data.get("expectedLive", False)
    if expected is not live(worker):
        raise ValueError("Provider changed. Refresh and check the destination.")


def selection(data):
    worker, model = data.get("worker"), data.get("model")
    if not isinstance(worker, str) or model not in MODELS.get(worker, []):
        raise ValueError("Invalid provider model.")
    effort = data.get("effort", "medium" if worker == "openai" else "")
    speed = data.get("speed", "standard")
    choices = (
        astra()
        if worker == "openai"
        else [{"model": model, "efforts": [], "speeds": ["standard"]}]
    )
    if not any(
        m["model"] == model
        and effort in (m["efforts"] or [""])
        and speed in m["speeds"]
        for m in choices
    ):
        raise ValueError("Model or mode unavailable. Refresh and choose another.")
    return {"worker": worker, "model": model, "effort": effort, "speed": speed}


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


def completion(worker, data):
    selected = selection({**data, "worker": worker})
    if not live(worker):
        return json.dumps(
            {
                "action": "finish",
                "summary": "Simulated response. No inference or external traffic.",
            }
        )
    if worker == "openai":
        with codex_rpc.connect(os.environ["RELAY_CODEX_SOCKET"]) as client:
            return client.complete(
                selected["model"], selected["effort"], selected["speed"], data["input"]
            )
    key = (Path(os.environ["CREDENTIALS_DIRECTORY"]) / worker).read_text().strip()
    url = os.environ["RELAY_" + worker.upper() + "_URL"]
    if not key or not url.startswith(("https://", "http://127.0.0.1:")):
        raise ValueError("Provider configuration unavailable.")
    req = urllib.request.Request(
        url,
        json.dumps(data).encode(),
        {"Authorization": "Bearer " + key, "Content-Type": "application/json"},
    )

    class FixedEndpoint(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args):
            return None

    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}), FixedEndpoint()
    )
    with opener.open(req, timeout=150) as r:
        reply = json.loads(r.read(256000))
    return reply["choices"][0]["message"]["content"].strip()


def matrix_preview(project, reason, ticket):
    return {"ID": ticket, "Project": project, "Reason": reason}


def send_matrix(path, alert):
    """A separate, paired sender owns room access and encryption."""
    if (
        set(alert) != {"ID", "Project", "Reason"}
        or not re.fullmatch(r"relay-[1-9][0-9]{0,19}", alert["ID"])
        or alert["Reason"]
        not in ("Review requested", "Testing requested", "Intervention required")
    ):
        return False
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
        deadline = time.monotonic() + 75
        conn.settimeout(75)
        conn.connect(path)
        conn.settimeout(max(0, deadline - time.monotonic()))
        conn.sendall(json.dumps(alert).encode() + b"\n")
        reply = b""
        while len(reply) < 64 and not reply.endswith(b"\n"):
            conn.settimeout(max(0, deadline - time.monotonic()))
            chunk = conn.recv(64 - len(reply))
            if not chunk:
                return False
            reply += chunk
        return bool(re.fullmatch(rb'\{[ \t]*"OK"[ \t]*:[ \t]*true[ \t]*\}\n', reply))


def memory_preview(project, skill, key):
    return {
        "method": "tools/call",
        "params": {
            "name": "store_memory",
            "arguments": {
                "source": "relay",
                "project": project,
                "memory_type": "decision",
                "idempotency_key": key,
                "content": skill,
            },
        },
    }


# Simulated, project-scoped memory-mcp search. No client or credentials.
def memory_search(project, title):
    request = {
        "method": "tools/call",
        "params": {
            "name": "search_memories",
            "arguments": {
                "project": project,
                "query": title,
                "limit": 2,
                "include_historical": False,
            },
        },
    }
    fixtures = {
        "Sundial": ("clock", "Preserve the existing clock label color."),
        "Fieldnotes": ("install", "The installation guide targets offline installs."),
        "Canopy": ("card", "Check the card at a 320px viewport as well as on desktop."),
    }
    if project not in fixtures:
        return request, []
    term, decision = fixtures[project]
    return request, [decision] if term in title.lower() else []
