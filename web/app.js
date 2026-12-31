import { mount } from "/peek/browser.js";
mount("/peek/board.wasm", { timeout: 90000 }).catch(() => {
  document.querySelector("#detail").textContent =
    "Board unavailable. Reload to try again.";
});
