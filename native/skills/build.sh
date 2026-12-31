#!/usr/bin/env bash
# Reuse the CLI's exact ranking and guide extraction code and the bounded
# Unix-socket transport. No extra code enters the public CLI package.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
out=${1:-"$here/../../build/relay-skills"}
stage=$(mktemp -d)
trap 'rm -rf -- "$stage"' EXIT
for src in "$here"/../../*.blood; do
    case "$src" in */main.blood|*/package.blood) continue ;; esac
    cp "$src" "$stage/"
done
sed '1s/^namespace bridge$/namespace relay/' "$here/../bridge/transport.blood" >"$stage/transport.blood"
cp "$here"/*.blood "$stage/"
(
    cd "$stage"
    blood check
    blood test
    blood build --release -o relay-skills
)
install -Dm755 "$stage/relay-skills" "$out"
