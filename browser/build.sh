#!/usr/bin/env bash
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
out=${1:?Specify the destination for the browser bridge and Wasm modules}
stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT
mkdir -p "$out"
install -m644 "$here/browser.js" "$out/browser.js"

# Compile each page separately, sharing the event ABI but no page state.
for page in source board library peek; do
    mkdir "$stage/$page"
    cp "$here"/*.blood "$here/$page"/*.blood "$stage/$page/"
    if [[ "$page" == board ]]; then
        # Share the wire task fields and pure projections with Relay and Peek.
        # Keep their standalone tests in the original packages.
        sed 's/^namespace relay$/namespace page/' "$here/../domain.blood" > "$stage/board/domain.blood"
        for file in board detail learning; do
            sed -e '/^test "/,$d' -e 's/^namespace preview$/namespace page/' -e 's/^priv struct /struct /' \
                "$here/../peek/$file.blood" > "$stage/board/peek_$file.blood"
        done
    fi
    (
        cd "$stage/$page"
        blood check
        blood test
        blood build page --release --cdylib --target wasm32-unknown-unknown -o page.wasm
    )
    install -m644 "$stage/$page/page.wasm" "$out/$page.wasm"
done
