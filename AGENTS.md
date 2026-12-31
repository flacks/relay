This is a Blood package (`package.blood` + `.blood` files).
Run `blood guide` for syntax/laws, `blood guide std` for typed stdlib signatures, and `blood guide list` for all topics.
Run `blood check` and `blood test` after edits (both auto-sync disk).

Rebuild with `blood build --release -o relay` and `BLOOD_SOURCE=/path/to/blood bash native/build.sh build/relay-peek build/relay-worker build/relay-web build/relay-git build/relay-bridge` before running `python3 -m unittest`. Use the matching Blood source tree.
Build the HTTP client and the isolated runner before the Python tests. Use `mkdir -p build`, then run `(cd native/$p && blood check && blood test && blood build --release -o ../../build/relay-$p)` for `p=http` and `p=runner`. Wire fixtures use disposable Unix sockets and loopback servers.
Test browser changes with `python3 browser_test.py` using Playwright and Chromium.
Use disposable snapshots and mocked providers by default. Keep state, credentials and personal transcripts out of Git.
For Folio and Parcel, generate the Nix tool manifest and set `RELAY_BUILD_TOOLS` as described in README.md. Verify both compiler and runtime isolation before running generated edits.
