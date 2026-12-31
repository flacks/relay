import { mount } from "./browser.js";

// The ui.web drawing surface is optional. Its projection buffer is
// borrowed until step(), so copy it before the canvas can resize.
async function renderer() {
  const [{ EV }, { openWindow }, { drawQuads2d, labels }, response] =
    await Promise.all([
      import("./abi.js"),
      import("./window.js"),
      import("./render.js"),
      fetch("./surface.wasm", { signal: AbortSignal.timeout(10000) }),
    ]);
  if (!response.ok) throw Error("Surface unavailable");
  const ui = await openWindow(await response.arrayBuffer(), 640, 100, true);
  const summary = document.querySelector("#summary");
  const canvas = summary.querySelector("canvas");
  const buttons = summary.querySelectorAll("button");
  const observer = new ResizeObserver(paint);
  let send;
  function unavailable() {
    observer.disconnect();
    ui.close();
    send({ op: "surface-error" });
  }
  function paint() {
    try {
      const w = summary.clientWidth, h = summary.clientHeight;
      if (!w) return;
      const ratio = Math.min(3, window.devicePixelRatio || 1);
      const frame = ui.step(performance.now(), EV.resize, 0, w * 16, h * 16);
      canvas.width = Math.round(w * ratio);
      canvas.height = Math.round(h * ratio);
      const ctx = canvas.getContext("2d");
      if (!ctx || frame.runs.length !== buttons.length * 2) throw Error();
      drawQuads2d(ctx, frame, w, h, ratio);
      labels(ctx, frame.runs, w, h, ratio, "all", false);
      // Native controls mirror the visible chart labels for touch and keys.
      for (const [i, button] of buttons.entries()) {
        button.dataset.stage = frame.runs[i * 2].text;
        button.setAttribute(
          "aria-label",
          button.dataset.stage + " · " + frame.runs[i * 2 + 1].text,
        );
      }
    } catch {
      unavailable();
    }
  }
  return (action, dispatch) => {
    send = dispatch;
    let projection;
    try {
      if (!ui.edit(performance.now(), 0n, 0, 0, 0, action)) throw Error();
      projection = ui.projection().slice();
    } catch {
      unavailable();
      return;
    }
    dispatch({ op: "projection" }, projection);
    observer.observe(summary);
    paint();
  };
}

const surface = await renderer().catch(() => (_, dispatch) => dispatch({ op: "surface-error" }));
mount("./peek.wasm", { surface, timeout: 10000 }).catch(() => {
  document.querySelector("#unavailable").hidden = false;
  document.querySelector("[role=status]").hidden = true;
});
