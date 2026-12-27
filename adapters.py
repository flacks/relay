"""I/O boundaries for the private lab. Only the local Strata route has a live transport."""

import json
import os
import urllib.request
from pathlib import Path

import git_project

STRATA = "qwen4-35b-a3b"
MODELS = {
    "strata": [STRATA],
    "openai": ["gpt-6.3-astra"],
    "subq": ["subq-savant-1.5", "subq-savant-1.4"],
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
    git_project.PROJECT: {git_project.FILE: git_project.INITIAL},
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


def completion(worker, data):
    if worker not in MODELS or data["model"] not in MODELS[worker]:
        raise ValueError("Unknown provider")
    if worker != "strata" or os.environ.get("RELAY_STRATA") != "live":
        answer = json.dumps(
            {
                "action": "finish",
                "summary": "Simulated response. No inference or external traffic.",
            }
        )
        if worker == "openai":
            reply = {"output": [{"content": [{"type": "output_text", "text": answer}]}]}
        else:
            reply = {"choices": [{"message": {"content": answer}}]}
    else:
        key = (Path(os.environ["CREDENTIALS_DIRECTORY"]) / "strata").read_text().strip()
        req = urllib.request.Request(
            "https://strata.tailnet.4ray.co/v1/chat/completions",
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
    if worker == "openai":
        return "".join(
            p["text"]
            for i in reply["output"]
            for p in i.get("content", [])
            if p["type"] == "output_text"
        )
    text = reply["choices"][0]["message"]["content"].strip()
    return text


def matrix_preview(project, reason, ticket):
    return {"ID": ticket, "Project": project, "Reason": reason}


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
