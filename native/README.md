# Native SQLite tools

## Read-only Peek

`relay-peek PATH` opens an existing Relay SQLite database through Blood’s
read-only [bsqlite](https://github.com/anomalyco/blood/tree/v0.0.26/pkg/bsqlite)
API. It takes one snapshot of task IDs and metadata, closes the database and
writes the JSON for `/api/peek` to stdout. Only open tasks appear, pinned first
and then ordered by ID within each group. Each card contains its ID, priority,
title, project and stage. Task titles can contain private details.

The caller supplies the database path locally. Keep it out of browser input.
The reader has no commands for creating a database, running arbitrary SQL or
updating tasks. A rollback journal writer may temporarily block reads. The
reader retries a busy snapshot five times with increasing delays from 40 ms
to 640 ms (1.24 seconds total).

| Exit | Meaning |
| --- | --- |
| 0 | Complete board, possibly empty |
| 1 | Database, schema, record or I/O error |
| 2 | Expected one database path |
| 75 | Database still busy |

Discard stdout on any failure. Preserve the last complete board until a
subsequent request succeeds.

## Worker transactions

The host starts `relay-worker` with the board database path and sends a private
turn on standard input. Blood plans the tool before opening the database.
For read, list, search and recall it checks the task, run and saved Codex
checkpoint again under a write lock. One transaction saves progress, the tool
event, its evidence and any new session checkpoint. Recall reads at most four
short excerpts and respects the activity boundary on pinned forks.

The host grants access only after a confirmed save. A stale reply grants
nothing. Provider calls can run in parallel. The host queues native turns
so concurrent replies do not compete for an exclusive SQLite writer lock.
The worker waits up to two seconds in backoff before giving up on a busy
database. It retries only before issuing writes.
If the process exits without confirming a commit, inspect Activity before
retrying. The host never replays that reply. Edits, checkout reports and
notifications still use the host transaction.

## Build and verify

Run the [root build](../README.md) first. Use Blood 0.0.26 and its matching
source tree. Both tests use disposable databases.

```sh
BLOOD_SOURCE=/path/to/blood bash native/build.sh build/relay-peek build/relay-worker
python3 native/check.py build/relay-peek
python3 -m unittest test_worker_store
```

The build checks the Blood package and runs its projection test. The separate
fixture test checks compatibility with SQLite rollback journals and WAL, legacy
records, invalid inputs and the output field list. It never opens a real board.

Omit the second output path to build just Peek. The host detects tools next to
`host.py` or under `build/` at startup.
Rebuild both with each engine change. A development
checkout without a worker binary uses the original host transaction.
