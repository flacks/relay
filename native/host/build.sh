#!/usr/bin/env bash
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
src=${BLOOD_SOURCE:?Use the matching Blood source tree}
out=${1:?Specify the relay-host output}
stage=$(mktemp -d)
trap 'rm -rf -- "$stage"' EXIT
mkdir -p "$stage/pkg/web"
cp -R "$src/std" "$stage/"
cp -R "$src"/pkg/{verify,http,html,schedule,tls,regex} "$stage/pkg/"
chmod -R u+w "$stage"
mkdir -p "$stage/pkg/bridge"
cp "$here"/../bridge/{package,catalog,main,matrix,rpc,sessions,transport}.blood "$stage/pkg/bridge/"
sed -i '/entry:/d' "$stage/pkg/bridge/package.blood"
cp "$here"/../web/{actions,commands,requests,routes,reply}.blood "$stage/pkg/web/"
cp "$here"/*.blood "$stage/pkg/web/"
echo 'Workspace { members: ["std","pkg/verify","pkg/html","pkg/schedule","pkg/tls","pkg/tls/io","pkg/http","pkg/regex","pkg/bridge","pkg/web"] }' > "$stage/workspace.blood"
(
    cd "$stage"
    export BLOOD_STD_STORE=0
    blood --db db load .
    blood --db db check web
    blood --db db test web
    blood --db db build web.main --release -o relay-host
)
install -Dm755 "$stage/relay-host" "$out"
