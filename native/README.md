# Native Peek reader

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

## Build and verify

From the repository root, use Blood 0.0.26 and its matching source tree.
Python is only needed here to create disposable interoperability fixtures.

```sh
BLOOD_SOURCE=/path/to/blood bash native/build.sh build/relay-peek
python3 native/check.py build/relay-peek
```

The build checks the Blood package and runs its projection test. The separate
fixture test checks compatibility with SQLite rollback journals and WAL, legacy
records, invalid inputs and the output field list. It never opens a real board.
