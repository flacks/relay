"""Private, optional paraphrase candidates. Only a human can join two reviews."""

import hashlib
import json
import math
import os
import sqlite3
import threading
import urllib.request
from urllib.parse import urlsplit

import learning

MODEL = "nomic-embed-text"
THRESHOLD = 850  # cosine similarity in thousandths, rounded down
WAKE = threading.Event()


def enabled():
    return bool(os.environ.get("RELAY_EMBED_URL"))


def init(c):
    # No backfill. The queue is also the record of which acceptances opted in.
    c.execute("""CREATE TABLE IF NOT EXISTS related_queue(
        task INTEGER PRIMARY KEY REFERENCES review_corrections(task),
        state TEXT NOT NULL DEFAULT 'checking')""")
    c.execute("""CREATE TABLE IF NOT EXISTS related_pairs(
        older INTEGER REFERENCES related_queue(task), newer INTEGER REFERENCES related_queue(task),
        score INTEGER NOT NULL, reason TEXT NOT NULL, PRIMARY KEY(older,newer))""")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def embed(texts):
    url = os.environ["RELAY_EMBED_URL"]
    parts = urlsplit(url)
    if (
        parts.path != "/api/embed"
        or parts.username is not None
        or parts.query
        or parts.fragment
        or not (
            parts.scheme == "https"
            or (parts.scheme == "http" and parts.hostname == "127.0.0.1")
        )
    ):
        raise ValueError("Configure a private Ollama endpoint.")
    data = {
        "model": MODEL,
        "input": ["clustering: " + t for t in texts],
        "truncate": False,
        "keep_alive": "1m",
    }
    req = urllib.request.Request(
        url, json.dumps(data).encode(), {"Content-Type": "application/json"}
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    with opener.open(req, timeout=12) as response:
        body = json.loads(response.read(512 * 1024))
    if body["model"] not in (MODEL, MODEL + ":latest"):
        raise ValueError("Unexpected embedding model.")
    return body["embeddings"]


def scores(texts):
    vectors = embed(texts)
    if not isinstance(vectors, list) or len(vectors) != len(texts):
        raise ValueError("Expected one vector per correction.")
    units = []
    for v in vectors:
        if (
            not isinstance(v, list)
            or not 2 <= len(v) <= 4096
            or len(v) != len(vectors[0])
            or not all(type(x) in (int, float) and math.isfinite(x) for x in v)
        ):
            raise ValueError("Invalid embedding.")
        size = math.hypot(*v)
        if not size or not math.isfinite(size):
            raise ValueError("Invalid embedding.")
        units.append([x / size for x in v])
    return [
        min(1000, math.floor(1000 * math.sumprod(units[0], other)))
        for other in units[1:]
    ]


def eligible(c, project=None):
    # Tasks are immutable after acceptance. Recheck the mutable claims on both
    # phrasings when listing, after inference, and inside the decision transaction.
    reserved = {
        (p, hashlib.sha256(k.encode()).digest())
        for p, k in c.execute(
            "SELECT project,key FROM lesson_keys WHERE ? IS NULL OR project=?",
            (project, project),
        )
    }
    rows = c.execute(
        """SELECT r.task,r.project,r.fingerprint,e.text,json_extract(t.data,'$.title') title
        FROM related_queue q JOIN review_corrections r USING(task)
        JOIN events e ON e.seq=r.guide JOIN tasks t ON t.id=r.task
        WHERE r.rule IS NULL AND r.accepted IS NOT NULL AND (? IS NULL OR r.project=?)
        AND NOT EXISTS(SELECT 1 FROM review_corrections x WHERE x.project=r.project
            AND x.fingerprint=r.fingerprint AND x.task!=r.task)
        ORDER BY r.accepted DESC""",
        (project, project),
    )
    return {
        r["task"]: r for r in rows if (r["project"], r["fingerprint"]) not in reserved
    }


def compare(engine, current, earlier):
    if not earlier:
        return []
    reasons = engine("related", rules=[current["text"]] + [r["text"] for r in earlier])
    choices = [(r, why) for r, why in zip(earlier, reasons, strict=True) if why]
    if not choices:
        return []
    values = scores([current["text"]] + [r["text"] for r, _ in choices])
    return [
        (r["task"], current["task"], score, why)
        for (r, why), score in zip(choices, values, strict=True)
        if score >= THRESHOLD
    ]


def drain(transaction, engine):
    while enabled():
        with transaction() as c:
            row = c.execute("""SELECT q.task,r.project FROM related_queue q
                JOIN review_corrections r USING(task) WHERE q.state='checking'
                ORDER BY r.accepted LIMIT 1""").fetchone()
            if not row:
                return
            tid, project = row
            candidates = eligible(c, project)
        pairs = []
        state = "ready"
        if tid in candidates:
            # Never hold a write lock or retain the vectors during inference.
            ids = list(candidates)
            start = ids.index(tid) + 1
            earlier = [candidates[i] for i in ids[start : start + 16]]
            try:
                pairs = compare(engine, candidates[tid], earlier)
            except Exception:  # noqa: BLE001 - isolate optional model and decoding failures
                # Do not copy remote errors or private input into the board/log.
                state = "unavailable"
        with transaction(True) as c:
            if pairs:
                active = eligible(c, project)
                c.executemany(
                    "INSERT OR IGNORE INTO related_pairs VALUES(?,?,?,?)",
                    [p for p in pairs if p[0] in active and tid in active],
                )
            c.execute("UPDATE related_queue SET state=? WHERE task=?", (state, tid))


def start(transaction, engine):
    if enabled():

        def worker():
            while True:
                WAKE.clear()
                try:
                    drain(transaction, engine)
                except sqlite3.OperationalError:
                    # A busy board may outlast the connection timeout. Keep the
                    # durable queue alive without tying up the approval request.
                    WAKE.wait(5)
                    continue
                WAKE.wait()

        threading.Thread(target=worker, daemon=True).start()


def read(c):
    if not enabled():
        return {"state": "disabled", "pairs": []}
    state = c.execute("""SELECT state FROM related_queue JOIN review_corrections USING(task)
        ORDER BY (state='checking') DESC,accepted DESC LIMIT 1""").fetchone()
    pairs = []
    rows = c.execute(
        "SELECT * FROM related_pairs ORDER BY score DESC,newer DESC,older DESC"
    )
    active = None
    for a, b, score, reason in rows:
        if active is None:
            active = eligible(c)
        if a not in active or b not in active:
            continue
        left, right = (
            {k: active[i][k] for k in ("task", "text", "title")} for i in (a, b)
        )
        pairs.append(
            {
                "project": active[a]["project"],
                "left": left,
                "right": right,
                "score": score,
                "threshold": THRESHOLD,
                "reason": reason,
            }
        )
        if len(pairs) == 10:
            break
    return {"state": state[0] if state else "ready", "pairs": pairs}


def decide(c, engine, data):
    choice = data.get("choice")
    if (
        not enabled()
        or set(data) != {"op", "left", "right", "choice"}
        or choice not in ("left", "right", "separate")
        or any(
            type(data[k]) is not int or not 0 < data[k] < 2**63
            for k in ("left", "right")
        )
    ):
        raise ValueError("Choose a pair and which wording to keep.")
    a, b = data["left"], data["right"]
    active = eligible(c)
    if (
        a not in active
        or b not in active
        or active[a]["project"] != active[b]["project"]
        or not c.execute(
            "SELECT 1 FROM related_pairs WHERE older=? AND newer=?", (a, b)
        ).fetchone()
    ):
        raise ValueError("Corrections changed. Reopen Learning.")
    if choice == "separate":
        c.execute("DELETE FROM related_pairs WHERE older=? AND newer=?", (a, b))
        return {"id": 0}
    selected, other = (
        (active[a], active[b]) if choice == "left" else (active[b], active[a])
    )
    key, alternate = engine("rules", rules=[selected["text"], other["text"]])
    if any(
        hashlib.sha256(k.encode()).digest() != r["fingerprint"]
        for k, r in [(key, selected), (alternate, other)]
    ):
        raise ValueError("Review the original correction again.")
    project = selected["project"]
    rule = learning.suggestion(
        c, selected["task"], project, selected["text"], key, reuse=False
    )
    (lesson,) = c.execute(
        "SELECT lesson FROM lesson_keys WHERE id=?", (rule,)
    ).fetchone()
    # Reserve the alternate against duplicates and later dismissal. Only the
    # chosen wording can become a prompt rule or a library proposal.
    c.execute(
        "INSERT INTO lesson_keys(project,key,lesson,current) VALUES(?,?,?,0)",
        (project, alternate, lesson),
    )
    c.execute("UPDATE review_corrections SET rule=? WHERE task IN (?,?)", (rule, a, b))
    c.execute(
        "DELETE FROM related_pairs WHERE older IN (?,?) OR newer IN (?,?)", (a, b, a, b)
    )
    return {"id": lesson}
