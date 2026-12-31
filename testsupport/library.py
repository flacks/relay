"""An immutable catalog of selected Markdown. No Git or live filesystem lookups."""

import json
import re
import socket
from itertools import batched

MAX_BYTES = 16 * 1024 * 1024
MAX_DOC = 256 * 1024
EDIT_LIMIT = MAX_DOC * 2 + 4096
MAX_FILES = 4096
NAME = r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}"
DOCUMENT = re.compile(
    rf"({NAME})/({NAME})/(SKILL\.md|references/(?:{NAME}/)*{NAME}\.md)"
)
CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def description(text):
    """Extract the common plain, folded or quoted SKILL.md description."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return ""
    parts = []
    for line in lines[1:]:
        if line.strip() == "---":
            break
        if line.startswith("description:"):
            parts = [line.removeprefix("description:").strip()]
        elif parts:
            if not line.startswith((" ", "\t")):
                break
            parts.append(line.strip())
    if parts and parts[0] in ("|", ">", "|-", ">-"):
        parts.pop(0)
    value = " ".join(parts).strip()
    if len(value) >= 2 and value[0] in "'\"" and value[0] == value[-1]:
        value = value[1:-1].replace("''", "'") if value[0] == "'" else value[1:-1]
    return value[:512]


def _match(path, body, query, key, terms):
    # Prefer a contiguous match. If necessary, match individual words on
    # the same line, including terms that are already present in the path.
    # A guide-name hit should land on the title instead of the YAML delimiter.
    # A parent skill match alone does not qualify all of its references.
    label = path.split("/", 2)[-1]
    if label == "skill.md":
        label = path
    if query == path or query in label or (key and key in label.replace("_", "-")):
        heading = body.find("\n# ")
        return (
            body.count("\n", 0, heading) + 2
            if heading >= 0 and not body.startswith("# ")
            else 1
        ), 0
    at = body.find(query)
    if at >= 0:
        return body.count("\n", 0, at) + 1, at - body.rfind("\n", 0, at) - 1
    missing = [term for term in terms if term not in path]
    if not missing:
        return None
    if not all(term in body for term in missing):
        return None
    for n, line in enumerate(body.split("\n"), 1):
        if all(term in line for term in missing):
            return n, min(line.index(term) for term in missing)
    return None


class Library:
    def __init__(self, data):
        if not isinstance(data, dict) or set(data) != {"revision", "files"}:
            raise ValueError("Invalid skill snapshot.")
        self.revision = data["revision"]
        files = data["files"]
        if (
            not isinstance(self.revision, str)
            or not re.fullmatch("[0-9a-f]{40}", self.revision)
            or not isinstance(files, list)
            or not 1 <= len(files) <= MAX_FILES
        ):
            raise ValueError("Invalid skill revision or count.")
        self.docs = {}
        groups = {}
        self.index = []
        size = 0
        for item in files:
            if not isinstance(item, dict) or set(item) != {"path", "text"}:
                raise ValueError("Invalid library entry.")
            path, text = item["path"], item["text"]
            match = (
                DOCUMENT.fullmatch(path)
                if isinstance(path, str) and len(path) <= 512
                else None
            )
            if not match or not isinstance(text, str) or CONTROL.search(text):
                raise ValueError("Invalid Markdown entry.")
            category, name, doc = match.groups()
            skill = category + "/" + name
            length = len(text.encode())
            size += length
            if (skill, doc) in self.docs or length > MAX_DOC or size > MAX_BYTES:
                raise ValueError("Duplicate or oversized skill document.")
            self.docs[skill, doc] = text
            self.index.append((skill, doc, path.casefold(), text.casefold()))
            groups.setdefault(skill, []).append(doc)
        skills = []
        for skill, paths in sorted(groups.items()):
            if "SKILL.md" not in paths:
                raise ValueError("Orphaned skill reference.")
            category, name = skill.split("/")
            skills.append(
                {
                    "id": skill,
                    "category": category,
                    "name": name,
                    "description": description(self.docs[skill, "SKILL.md"]),
                    "references": sorted(p for p in paths if p != "SKILL.md"),
                }
            )
        self.catalog = {"revision": self.revision, "skills": skills}

    def _check(self, revision):
        if revision != self.revision:
            raise ValueError("Library changed. Reload the skill list.")

    def read(self, revision, skill, path="SKILL.md"):
        self._check(revision)
        if (
            not isinstance(skill, str)
            or not isinstance(path, str)
            or (skill, path) not in self.docs
        ):
            raise ValueError("Choose a document from this library.")
        return {
            "revision": revision,
            "id": skill,
            "path": path,
            "text": self.docs[skill, path],
        }

    def _candidates(self, query):
        terms = query.split()
        key = "-".join(terms).replace("_", "-")
        for skill, doc, path, body in self.index:
            match = _match(path, body, query, key, terms)
            if not match:
                continue
            n, col = match
            line = self.docs[skill, doc].split("\n", n)[n - 1]
            # Map expanded casefolds (e.g. ß → ss) back to the original line.
            if col and len(line.casefold()) != len(line):
                offset = 0
                for i, char in enumerate(line):
                    offset += len(char.casefold())
                    if offset > col:
                        col = i
                        break
            start = max(0, col - 64)
            snippet = ("…" if start else "") + line[start : start + 220].strip()
            if len(line) > start + 220:
                snippet += "…"
            yield {"id": skill, "path": doc, "line": n, "snippet": snippet}

    def search(self, revision, query, engine):
        self._check(revision)
        if (
            not isinstance(query, str)
            or not query.strip()
            or len(query) > 120
            or CONTROL.search(query)
        ):
            raise ValueError("Search with 1–120 characters.")
        query = query.strip().casefold()
        ranked = []
        total = 0
        for batch in batched(self._candidates(query), 128):
            scores = engine("library", query=query, rows=batch)
            total += len(batch)
            ranked.extend(zip(scores, batch, strict=True))
            ranked.sort(key=lambda pair: (-pair[0], pair[1]["id"], pair[1]["path"]))
            del ranked[40:]
        return {
            "revision": revision,
            "total": total,
            "hits": [row for _, row in ranked],
        }


def load(path):
    with path.open("rb") as f:
        raw = f.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("Skill snapshot too large.")
    return Library(json.loads(raw))


def remote(path):
    """Each request gets a new helper with just the skills checkout mounted."""

    def invoke(action, data):
        msg = json.dumps([action, data], ensure_ascii=False).encode() + b"\n"
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
                conn.settimeout(35)
                conn.connect(path)
                conn.sendall(msg)
                with conn.makefile("rb") as stream:
                    reply = json.loads(stream.readline(MAX_BYTES + 1))
        except (ValueError, OSError) as exc:
            raise ValueError(
                "Skill service unavailable. Reload to check the revision."
            ) from exc
        if "error" in reply:
            raise ValueError(reply["error"])
        return reply

    return invoke
