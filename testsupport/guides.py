"""Local guide discovery and immutable, operator-selected passages."""

import json
import re
from collections import Counter
from itertools import batched

from testsupport import library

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


def _documents(lib, ranked, ratings, drafting):
    # Keep a line-aligned Unicode word index alongside the unchanged UTF-8.
    # The native parser selects complete ranges on the original document.
    votes = {}
    for r in ratings:
        votes.setdefault(r["skill"], {})[r["passage"]] = {
            "helpful": r["helpful"],
            "missed": r["missed"],
        }
    batch, size = [], 0
    for rank in ranked:
        skill = rank["id"]
        body = lib.docs[skill, "SKILL.md"]
        terms = ""
        if not drafting or rank["required"]:
            terms = "\n".join(" ".join(words(line)) for line in body.split("\n"))
        doc = {
            "rank": rank,
            "body": body,
            "terms": terms,
            "votes": {p: v for p, v in votes.get(skill, {}).items() if p in body},
        }
        # Leave space for the preceding winners and the reviewed rule.
        n = len(json.dumps(doc, ensure_ascii=False).encode())
        if batch and (len(batch) == 12 or size + n > 7_000_000):
            yield batch
            batch, size = [], 0
        size += n
        batch.append(doc)
    if batch:
        yield batch


def _select(
    lib,
    signals,
    query,
    engine,
    *,
    task=None,
    selected=(),
    ratings=(),
    rule=None,
    usage=(),
):
    if not isinstance(query, str) or len(query) > 120 or library.CONTROL.search(query):
        raise ValueError("Search with up to 120 characters.")
    query = query.strip()
    rows = lib.catalog["skills"]
    if query:
        direct = next((r for r in rows if r["id"].casefold() == query.casefold()), None)
        if direct:
            rows, query = [direct], direct["name"]
        signals, usage = [("Search", query)], ()
    clues = [
        {
            "label": k,
            "words": words(v)[:48],
            "supporting": k in ("Checkpoint", "Milestone", "Rule"),
        }
        for k, v in signals
        if v
    ]
    names = {r["id"]: words(r["name"]) for r in rows}
    counts = Counter(w for name in names.values() for w in name)
    used = {r["skill"]: r for r in usage}
    ranked = []
    for batch in batched(rows, 128):
        metadata = [
            {
                "id": r["id"],
                "category": words(r["category"]),
                "meta": {
                    "name": names[r["id"]],
                    "description": words(r["description"]),
                    "distinct": [w for w in names[r["id"]] if counts[w] == 1],
                },
                **used.get(r["id"], {}),
            }
            for r in batch
            if r["id"] not in selected
        ]
        ranked.extend(
            engine("guide-rank", signals=clues, rows=metadata, manual=bool(query))
        )
    ranked.sort(key=lambda r: (-r["tasks"], -r["tier"], -r["hits"], r["id"]))
    winners = []
    for batch in _documents(lib, ranked, ratings, rule is not None):
        page = engine(
            "guide-select",
            bodies=batch,
            rows=winners,
            manual=bool(query),
            rated=bool(ratings),
            rule=rule,
            taskId=task["id"] if task else 0,
            taskRev=task["rev"] if task else 0,
            revision=lib.revision,
        )
        winners = page["rows"]
        if page["done"]:
            break
    return winners


def find(lib, task, paths, milestone, selected, query, engine, ratings=()):
    if lib is None or task["stage"] != "Ready":
        raise ValueError("Choose a Ready task with a skill library.")
    signals = [
        ("Task", task["title"]),
        ("Project", task["project"]),
        ("Checkpoint", task["brief"]),
        ("Milestone", milestone),
        *(("File " + path, path) for path in paths),
    ]
    rows = _select(
        lib, signals, query, engine, task=task, selected=selected, ratings=ratings
    )
    return [
        {
            "revision": lib.revision,
            "path": "SKILL.md",
            **{k: r[k] for k in ("id", "line", "end", "text", "version", "reasons")},
        }
        for r in rows
    ]


def destinations(lib, lesson, query, engine):
    """A library edit can target a guide even if it has no quotable paragraphs."""
    signals = [("Rule", lesson["text"]), ("Project", lesson["project"])]
    for review in lesson["evidence"]:
        signals.extend(
            [("Review", review["title"]), ("Milestone", review["milestone"])]
        )
    hits = _select(
        lib, signals, query, engine, rule=lesson["text"], usage=lesson.get("usage", [])
    )
    rows = [{k: r[k] for k in ("id", "reasons", "included")} for r in hits]
    return {"revision": lib.revision, "rows": rows}
