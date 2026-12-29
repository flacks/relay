#!/usr/bin/env bash
# Build separate reader and worker entry points in a disposable workspace.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
src=${BLOOD_SOURCE:?Set BLOOD_SOURCE to the matching Blood source tree}
out=${1:?Provide the desired path to relay-peek}
worker=${2:-}
stage=$(mktemp -d)
trap 'rm -rf -- "$stage"' EXIT
mkdir -p "$stage/pkg/peek"
cp -R "$src/std" "$stage/"
cp -R "$src"/pkg/{verify,bsqlite} "$stage/pkg/"
cp "$here"/*.blood "$stage/pkg/peek/"
# Reuse the exact task engine with a private entry point. The ordinary
# CLI, Peek reader and isolated project builds gain no write capabilities.
if [[ -n "$worker" ]]; then
    mkdir "$stage/pkg/relay"
    for source in "$here"/../*.blood; do
        case "$source" in */package.blood|*/main.blood) continue ;; esac
        cp "$source" "$stage/pkg/relay/"
    done
    cp "$here"/worker/*.blood "$stage/pkg/relay/"
fi
chmod -R u+w "$stage"
members='"std", "pkg/verify", "pkg/bsqlite", "pkg/peek"'
if [[ -n "$worker" ]]; then members+=', "pkg/relay"'; fi
echo "Workspace { members: [$members] }" > "$stage/workspace.blood"
(
    cd "$stage"
    export BLOOD_STD_STORE=0
    blood --db db load .
    blood --db db check peek
    blood --db db test peek
    blood --db db build peek.main --release -o relay-peek
    if [[ -n "$worker" ]]; then
        blood --db db check relay
        blood --db db test relay
        blood --db db build relay.main --release -o relay-worker
    fi
)
install -Dm755 "$stage/relay-peek" "$out"
if [[ -n "$worker" ]]; then install -Dm755 "$stage/relay-worker" "$worker"; fi
