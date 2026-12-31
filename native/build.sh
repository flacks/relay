#!/usr/bin/env bash
# Build the reader, worker, web server, Git helper and socket bridge in a disposable workspace.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
src=${BLOOD_SOURCE:?Set BLOOD_SOURCE to the matching Blood source tree}
out=${1:?Provide the desired path to relay-peek}
worker=${2:-}
web=${3:-}
review=${4:-}
bridge=${5:-}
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
if [[ -n "$web" ]]; then
    cp -R "$src"/pkg/{http,html,schedule,tls} "$stage/pkg/"
    mkdir "$stage/pkg/web"
    cp "$here"/web/*.blood "$stage/pkg/web/"
fi
if [[ -n "$worker" || -n "$review" ]]; then
    cp -R "$src/pkg/toml" "$stage/pkg/"
    mkdir "$stage/pkg/review"
    cp "$here"/git/*.blood "$stage/pkg/review/"
fi
if [[ -n "$review" ]]; then
    mkdir "$stage/pkg/review_cli"
    cp "$here"/git/cli/*.blood "$stage/pkg/review_cli/"
fi
if [[ -n "$bridge" ]]; then
    cp -R "$src/pkg/regex" "$stage/pkg/"
    mkdir "$stage/pkg/bridge"
    cp "$here"/bridge/*.blood "$stage/pkg/bridge/"
fi
chmod -R u+w "$stage"
members='"std", "pkg/verify", "pkg/bsqlite", "pkg/peek"'
if [[ -n "$worker" ]]; then members+=', "pkg/relay"'; fi
if [[ -n "$web" ]]; then
    members+=', "pkg/html", "pkg/schedule", "pkg/tls", "pkg/tls/io", "pkg/http", "pkg/web"'
fi
if [[ -n "$worker" || -n "$review" ]]; then members+=', "pkg/toml", "pkg/review"'; fi
if [[ -n "$review" ]]; then members+=', "pkg/review_cli"'; fi
if [[ -n "$bridge" ]]; then members+=', "pkg/regex", "pkg/bridge"'; fi
echo "Workspace { members: [$members] }" > "$stage/workspace.blood"
(
    cd "$stage"
    export BLOOD_STD_STORE=0
    blood --db db load .
    blood --db db check peek
    blood --db db test peek
    blood --db db build peek.main --release -o relay-peek
    if [[ -n "$worker" || -n "$review" ]]; then
        blood --db db check review
        blood --db db test review
    fi
    if [[ -n "$worker" ]]; then
        blood --db db check relay
        blood --db db test relay
        blood --db db build relay.main --release -o relay-worker
    fi
    if [[ -n "$web" ]]; then
        blood --db db check web
        blood --db db test web
        blood --db db build web.main --release -o relay-web
    fi
    if [[ -n "$review" ]]; then
        blood --db db check review_cli
        blood --db db build review_cli.main --release -o relay-git
    fi
    if [[ -n "$bridge" ]]; then
        blood --db db check bridge
        blood --db db test bridge
        blood --db db build bridge.main --release -o relay-bridge
    fi
)
install -Dm755 "$stage/relay-peek" "$out"
if [[ -n "$worker" ]]; then install -Dm755 "$stage/relay-worker" "$worker"; fi
if [[ -n "$web" ]]; then install -Dm755 "$stage/relay-web" "$web"; fi
if [[ -n "$review" ]]; then install -Dm755 "$stage/relay-git" "$review"; fi
if [[ -n "$bridge" ]]; then install -Dm755 "$stage/relay-bridge" "$bridge"; fi
