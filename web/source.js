import { mount } from "/peek/browser.js";
mount("/peek/source.wasm").catch(() => {
  document.querySelector("#path").textContent =
    "Snapshot unavailable. Reopen the board to retry.";
});
