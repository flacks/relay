# Peek

Open `/peek/` for a read-only view of unfinished tasks. Each bar shows that
stage’s share of open work. **Waiting** groups paused and blocked tasks. Select a bar twice to filter and reset. Each link opens the task’s Activity tab.

Select **Review** to filter the tasks. Open a task in **Activity**, then switch
to **Changes** to [review and export the edit](../README.md#run-locally).

The page requests `GET /api/peek` when it becomes visible and every 20 seconds
while visible. It needs only the ID, stage, priority flag, title and project of
each open task. Titles are visible on this screen. The last view stays in
memory if a request fails and disappears when the page closes.

## Build

Use Blood 0.0.25, LLVM’s `wasm-ld` and a local checkout of
[Blood at 427981f](https://github.com/anomalyco/blood/tree/427981f4d5a53da52eaa1f70b75170bd23c2de46).
From the Relay repository root, run

```sh
BLOOD_SOURCE=/path/to/blood BLOOD_WASM_LD="$(command -v wasm-ld)" bash peek/build.sh
```

The script builds the UI in a temporary workspace. A local Relay host reads the
result from `build/peek`. Packaging can pass a different destination as the
first argument and install the result under `web/peek`. Keep `BLOOD-LICENSE.txt`
alongside the generated module and the four upstream JavaScript files.

The Blood [ui.web adapter](https://github.com/anomalyco/blood/blob/427981f4d5a53da52eaa1f70b75170bd23c2de46/pkg/ui/web/README.md)
handles surface layout and produces drawing commands and text runs. The
read-only surface uses the host's UTF-8 input channel to receive stage names.
The browser paints with Canvas 2D and mirrors the metrics as native buttons.
Links and selectable titles remain usable if WebAssembly fails. Only Peek’s
document needs `'wasm-unsafe-eval'` in its script policy.

## Test

With Playwright available to Node and Chromium installed, run

```sh
CHROMIUM="$(command -v chromium)" node peek/browser_test.cjs
```

The test intercepts every request and supplies synthetic data. Set `PEEK_SHOTS`
to an existing directory to save phone and desktop screenshots. Pass the path
of a packaged asset directory as the first argument to test those files.
