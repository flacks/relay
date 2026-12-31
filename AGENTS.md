This is a Blood package (`package.blood` + `.blood` files).
Run `blood guide` for syntax/laws, `blood guide std` for typed stdlib signatures, and `blood guide list` for all topics.
Run `blood check` and `blood test` after edits (both auto-sync disk).

Run `RELAY_TEST_WEB="$PWD/build/relay-web" bash native/release.sh` with `BLOOD_SOURCE` and `BLOOD_WASM_LD` set to the matching compiler sources and wasm-ld. This checks and tests the Blood packages, builds the CLI with `blood build --release -o relay` and produces the native application and browser modules. Run `python3 -m unittest`. The test-only pipe adapter and reference fixtures are excluded from installed systems.
Test browser changes with `python3 browser_test.py` using Playwright and Chromium.
Use disposable snapshots and mocked providers by default. Keep state, credentials and personal transcripts out of Git.
For Folio and Parcel, generate the Nix tool manifest and set `RELAY_BUILD_TOOLS` as described in README.md. Verify both compiler and runtime isolation before running generated edits.
