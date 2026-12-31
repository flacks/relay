#!/usr/bin/env bash
# Produce the standalone application directory. No interpreter or source
# checkout is needed to run the resulting board.
set -euo pipefail
cd "$(dirname "$0")/.."
: "${BLOOD_SOURCE:?Set BLOOD_SOURCE to the matching compiler source tree}"
: "${BLOOD_WASM_LD:?Set BLOOD_WASM_LD to wasm-ld}"
out="$PWD/build"
mkdir -p "$out/web"
blood check
blood test
blood build --release -o relay
install -m755 relay "$out/relay"
for p in http runner personal live; do
    (cd "native/$p"; blood check; blood test; blood build --release -o "$out/relay-$p")
done
# The optional third argument builds the test-only pipe adapter.
bash native/build.sh "$out/relay-peek" "$out/relay-worker" "${RELAY_TEST_WEB:-}" "$out/relay-git" "$out/relay-bridge"
for p in host skills verify land; do
    bash "native/$p/build.sh" "$out/relay-$p"
done
install -m644 web/*.{html,css,js,svg} "$out/web/"
bash peek/build.sh "$out/peek"
ln -sfnT ../peek "$out/web/peek"
