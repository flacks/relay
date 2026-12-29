"""Exercise the native projection against disposable SQLite databases only."""

import json
import sqlite3
import subprocess
import sys
import tempfile
from contextlib import closing
from pathlib import Path

reader = Path(sys.argv[1]).resolve()
create = "CREATE TABLE tasks(id INTEGER PRIMARY KEY, data TEXT, files TEXT)"
private = "not-in-peek"


def check(path, expected=None, *, status=0):
    result = subprocess.run([reader, path], check=False, capture_output=True, timeout=5)
    assert result.returncode == status, result
    assert not result.stderr, result.stderr
    if status:
        assert not result.stdout
    else:
        assert json.loads(result.stdout) == {"tasks": expected}


def snapshot(root):
    return {file.name: file.read_bytes() for file in root.iterdir()}


with tempfile.TemporaryDirectory() as folder:
    root = Path(folder)
    db = root / "sample board.sqlite3"
    check(db, status=1)
    assert not db.exists()
    db.write_bytes(b"corrupt")
    check(db, status=1)
    assert db.read_bytes() == b"corrupt"
    db.unlink()
    with closing(sqlite3.connect(db, isolation_level=None)) as conn:
        conn.execute("CREATE TABLE tasks(id, data)")
        check(db, status=1)
        conn.execute("DROP TABLE tasks")
        conn.execute(create)
        check(db, [])
        expected = []
        for i, stage in enumerate(["Ready", "Blocked", "Done", "Working", "Review"], 1):
            row = {
                "id": i,
                "priority": i in (2, 5),
                "title": f'Δ check "{i}" 👩‍💻',
                "project": "Example",
                "stage": stage,
            }
            data = dict(row, worker="openai", brief=private)
            # Older tasks have no paused field.
            if i == 2:
                data["paused"] = True
                row["stage"] = "Paused"
            conn.execute(
                "INSERT INTO tasks VALUES(?,?,?)", (i, json.dumps(data), private)
            )
            if stage != "Done":
                expected.append(row)
        expected.sort(key=lambda task: not task["priority"])
        before = snapshot(root)
        check(db, expected)
        assert snapshot(root) == before

        # No output, even a partial list, on a malformed task or locked DB.
        for broken in ["{}", "{", json.dumps(dict(data, id=41)), None]:
            conn.execute("UPDATE tasks SET data=? WHERE id=5", (broken,))
            check(db, status=1)
        conn.execute("UPDATE tasks SET data=? WHERE id=5", (json.dumps(data),))
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("DELETE FROM tasks")
        check(db, status=75)
        conn.rollback()
        check(db, expected)

        assert conn.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)
        conn.execute("UPDATE tasks SET files=?", (private * 100,))
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("DELETE FROM tasks")
        check(db, expected)
        conn.commit()
        check(db, [])
print("Native Peek projection, read-only access, rollback and WAL checks passed.")
