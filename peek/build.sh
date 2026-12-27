#!/usr/bin/env bash
# Build a UI surface with the matching upstream browser ABI, outside the CLI package.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
src=${BLOOD_SOURCE:?Set BLOOD_SOURCE to the Blood source tree}
out=${1:-"$here/../build/peek"}
stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT
mkdir -p "$stage/pkg/preview" "$out"
cp -R "$src/std" "$stage/"
cp -R "$src"/pkg/{verify,abi,color,gpu,motion,ui} "$stage/pkg/"
chmod -R u+w "$stage"
cat > "$stage/workspace.blood" <<'WORKSPACE'
Workspace { members: [
    "std", "pkg/verify", "pkg/abi", "pkg/color", "pkg/gpu", "pkg/motion", "pkg/ui",
    "pkg/ui/tokens", "pkg/ui/authority", "pkg/ui/doc", "pkg/ui/handoff", "pkg/ui/render_plan",
    "pkg/ui/web", "pkg/preview",
] }
WORKSPACE
# The read-only surface accepts a snapshot in the host's UTF-8 edit channel.
# Share the official plane readers and allocator without copying them into Relay.
cp "$here/package.blood" "$stage/pkg/preview/"
cp "$here/view.blood" "$stage/pkg/preview/"
sed 's/    s.surface.edit_with(.*$/    snapshot(mut s.model, data)/' \
    "$src/tools/ui-preview/frame.blood" > "$stage/pkg/preview/frame.blood"
grep -q 'snapshot(mut s.model, data)' "$stage/pkg/preview/frame.blood"
(
    cd "$stage"
    export BLOOD_STD_STORE=0
    blood --db db load .
    blood --db db build preview --release --cdylib --target wasm32-unknown-unknown -o surface.wasm
)
cp -f "$stage/surface.wasm" "$src"/pkg/ui/web/js/{abi,trap,window,render}.js "$out/"
cp "$src/LICENSE" "$out/BLOOD-LICENSE.txt"
cp -f "$here"/{index.html,peek.js,peek.css} "$out/"
