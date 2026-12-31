#!/usr/bin/env bash
# Compile independently from the board and the sandbox runner.
set -euo pipefail
out=${1:?Provide an output path for relay-verify}
[[ $out = /* ]] || out="$PWD/$out"
mkdir -p -- "$(dirname "$out")"
cd "$(dirname "$0")"
blood check
blood test
blood build --release -o "$out"
