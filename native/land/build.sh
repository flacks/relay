#!/usr/bin/env bash
# Compile the same path allowlist used by the isolated verifier.
set -euo pipefail
out=$1
[[ $out = /* ]] || out="$PWD/$out"
here=$(cd "$(dirname "$0")" && pwd)
stage=$(mktemp -d)
trap 'rm -r -- "$stage"' EXIT
cp "$here"/*.blood "$stage/"
sed '1s/^namespace verify$/namespace land/' "$here/../verify/manifest.blood" > "$stage/manifest.blood"
(
    cd "$stage"
    blood check
    blood test
    blood build --release -o relay-land
)
install -Dm755 "$stage/relay-land" "$out"
