"""Local guide discovery and immutable, operator-selected passages."""

import hashlib
import json
import re
from collections import Counter
from itertools import batched

import library
import reviews

# With its prompt delimiters each passage uses one 640-byte context slot.
LIMIT = 560
ALIASES = {
    "gtk4": "gtk",
    "porting": "port",
    "flakes": "flake",
    "modules": "module",
    "worktrees": "worktree",
    "tests": "test",
    "services": "service",
    "inputs": "input",
    "packages": "package",
    "packaging": "package",
    "packaged": "package",
    "gestures": "gesture",
    "streams": "stream",
    "reviews": "review",
}


def words(text):
    tokens = re.findall(r"[^\W_]+", text.casefold())
    return list(
        dict.fromkeys(
            ALIASES.get(word, word) for word in tokens if 2 <= len(word) <= 48
        )
    )


def passages(body):
    """Yield contiguous full lines outside YAML, headings and fenced code."""
    lines = body.split("\n")
    start = next(
        (i for i, line in enumerate(lines) if line.lstrip("\ufeff").strip()), len(lines)
    )
    if start == len(lines):
        return
    if lines[start].lstrip("\ufeff").strip() == "---":
        start = next(
            (
                i + 1
                for i, line in enumerate(lines[start + 1 :], start + 1)
                if line.rstrip() == "---"
            ),
            len(lines),
        )
    heading = fence = ""
    first = None
    size = 0
    for i in range(start, len(lines) + 1):
        line = lines[i] if i < len(lines) else ""
        stripped = line.strip()
        if fence:
            if stripped.startswith(fence) and not stripped[len(fence) :].strip(
                fence[0]
            ):
                fence = ""
            continue
        heading_line = re.match(r"^#{1,6}\s+", stripped)
        marker = re.match(r"^(?:\x60{3,}|~{3,})", stripped)
        gap = not stripped or heading_line or marker or stripped.startswith(">")
        n = len(line.encode())
        if first is not None and (gap or size + n > LIMIT):
            yield first + 1, i, "\n".join(lines[first:i]), heading
            first = None
            size = 0
        if heading_line:
            heading = stripped.lstrip("# ").strip()
        if marker:
            fence = marker[0]
        if gap or n > LIMIT:
            continue
        if first is None:
            first = i
        size += n + 1


def excerpt(task, lib, skill, entry):
    line, end, text, _ = entry
    row = {
        "id": skill,
        "revision": lib.revision,
        "path": "SKILL.md",
        "line": line,
        "end": end,
        "text": text,
    }
    payload = json.dumps([task["id"], task["rev"], row], ensure_ascii=False)
    row["version"] = hashlib.sha256(payload.encode()).hexdigest()
    return row


# Ignore common prompt wording and filename suffixes when finding a section.
FILLER = frozenset(
    words(
        "and is not by at in use to with for from the we check after or how new "
        "an file add this that on please main default md src readme rs js ts py"
    )
)


def _best(body, clues, required=frozenset()):
    clues = clues - FILLER

    def order(entry):
        _, _, text, heading = entry
        heading_terms = set(words(heading))
        local = heading_terms.union(words(text))
        terms = clues & heading_terms
        body_hits = clues & local
        lower = heading.casefold()
        signpost = (
            lower
            in {
                "when to use",
                "overview",
                "description",
                "project paths",
                "when to use this skill",
            }
            or lower.endswith(" skill")
            or text.lstrip("-* ").startswith(("[", "`references/", "See `references/"))
            or text.startswith(("Use this skill", "Use when", "Expert guidance"))
            or len(text.strip()) < 25
        )
        return (
            required <= local,
            not signpost,
            len(body_hits),
            len(terms),
            len(text) >= 60,
        )

    best = max(passages(body), key=order, default=None)
    if best and order(best)[0]:
        return best
    return None


def _rank(lib, signals, query, engine):
    if not isinstance(query, str) or len(query) > 120 or library.CONTROL.search(query):
        raise ValueError("Search with up to 120 characters.")
    query = query.strip()
    direct = None
    if query:
        direct = next(
            (
                r
                for r in lib.catalog["skills"]
                if r["id"].casefold() == query.casefold()
            ),
            None,
        )
        if direct:
            query = direct["name"]
    if query:
        signals = [("Search", query)]
    clues = [
        {
            "label": k,
            "words": words(v)[:48],
            "supporting": k in ("Checkpoint", "Milestone", "Rule"),
        }
        for k, v in signals
        if v
    ]
    context = {w for s in clues for w in s["words"]}
    if not context:
        return []
    rows = [direct] if direct else lib.catalog["skills"]
    names = {r["id"]: words(r["name"]) for r in rows}
    counts = Counter(word for name in names.values() for word in name)
    ranked = []
    for batch in batched(rows, 128):
        metadata = []
        for row in batch:
            name = names[row["id"]]
            metadata.append(
                {
                    "name": name,
                    "description": words(row["description"]),
                    "distinct": [w for w in name if counts[w] == 1],
                }
            )
        results = engine("guides", signals=clues, rows=metadata, manual=bool(query))
        for row, match in zip(batch, results, strict=True):
            if match["tier"] or query:
                ranked.append((row, match))
    ranked.sort(
        key=lambda pair: (-pair[1]["tier"], -len(pair[1]["hits"]), pair[0]["id"])
    )
    for row, match in ranked:
        skill = row["id"]
        focus = context - set(names[skill]) - set(words(row["category"]))
        # Any query words missing in the metadata must occur together
        # in the suggested paragraph and its heading.
        required = context - set(match["hits"]) if query else set()
        if required:
            match["reasons"] = ["Topic · " + ", ".join(sorted(context)[:4])]
        yield skill, match["reasons"], focus, required


def find(lib, task, paths, milestone, selected, query, engine):
    if lib is None or task["stage"] != "Ready":
        raise ValueError("Choose a Ready task with a skill library.")
    signals = [
        ("Task", task["title"]),
        ("Project", task["project"]),
        ("Checkpoint", task["brief"]),
        ("Milestone", milestone),
    ]
    signals.extend(("File " + path, path) for path in paths)
    out = []
    for skill, reasons, focus, required in _rank(lib, signals, query, engine):
        if skill in selected:
            continue
        entry = _best(lib.docs[skill, "SKILL.md"], focus, required)
        if entry:
            out.append({**excerpt(task, lib, skill, entry), "reasons": reasons})
            if len(out) == (8 if query.strip() else 3):
                break
    return out


def destinations(lib, lesson, query, engine):
    """A library edit can target a guide even if it has no quotable paragraphs."""
    signals = [("Rule", lesson["text"]), ("Project", lesson["project"])]
    for review in lesson["evidence"]:
        signals.extend(
            [("Review", review["title"]), ("Milestone", review["milestone"])]
        )
    rows = []
    for skill, reasons, focus, required in _rank(lib, signals, query, engine):
        body = lib.docs[skill, "SKILL.md"]
        if required and not _best(body, focus, required):
            continue
        proposal = engine(
            "lesson-draft", rule=lesson["text"], body=body, check_only=True
        )
        rows.append({"id": skill, "reasons": reasons, "included": proposal["included"]})
        if len(rows) == (8 if query.strip() else 3):
            break
    return {"revision": lib.revision, "rows": rows}


def attached(c, tid):
    return [
        json.loads(row[0])
        for row in c.execute(
            "SELECT snapshot FROM task_guides WHERE task=? ORDER BY skill", (tid,)
        )
    ]


def change(c, task, lib, data):
    if (
        task["stage"] != "Ready"
        or set(data) != {"op", "id", "rev", "skill", "version", "line"}
        or any(type(data[k]) is not int for k in ("id", "rev", "line"))
        or not isinstance(data["skill"], str)
        or not isinstance(data["version"], str)
    ):
        raise ValueError("Choose a skill excerpt on a Ready task.")
    tid, skill = task["id"], data["skill"]
    current = {r["id"]: r for r in attached(c, tid)}
    if data["op"] == "remove-guide":
        saved = current.get(skill)
        if (
            not saved
            or saved["version"] != data["version"]
            or saved["line"] != data["line"]
        ):
            raise ValueError("Refresh the attached skills.")
        c.execute("DELETE FROM task_guides WHERE task=? AND skill=?", (tid, skill))
        return
    if not lib or skill in current or reviews.slots(c, tid) >= 2:
        raise ValueError("Choose a new skill and keep at most two context items.")
    for item in passages(lib.docs.get((skill, "SKILL.md"), "")):
        if item[0] != data["line"]:
            continue
        saved = excerpt(task, lib, skill, item)
        if saved["version"] == data["version"]:
            c.execute(
                "INSERT INTO task_guides VALUES(?,?,?)",
                (tid, skill, json.dumps(saved, ensure_ascii=False)),
            )
            return
        break
    raise ValueError("Skill or task changed. Preview the passage again.")
