#!/usr/bin/env bash
# Build the read-only projection in a disposable Blood workspace.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
src=${BLOOD_SOURCE:?Set BLOOD_SOURCE to the matching Blood source tree}
out=${1:?Provide the desired path to relay-peek}
stage=$(mktemp -d)
trap 'rm -rf -- "$stage"' EXIT
mkdir -p "$stage/pkg/peek"
cp -R "$src/std" "$stage/"
cp -R "$src"/pkg/{verify,bsqlite} "$stage/pkg/"
cp "$here"/*.blood "$stage/pkg/peek/"
chmod -R u+w "$stage"
cat > "$stage/workspace.blood" <<'WORKSPACE'
Workspace { members: ["std", "pkg/verify", "pkg/bsqlite", "pkg/peek"] }
WORKSPACE
(
    cd "$stage"
    export BLOOD_STD_STORE=0
    blood --db db load .
    blood --db db check peek
    blood --db db test peek
    blood --db db build peek.main --release -o relay-peek
)
install -Dm755 "$stage/relay-peek" "$out"
