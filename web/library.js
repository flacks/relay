import { mount } from "/peek/browser.js";
mount("/peek/library.wasm").catch(() => {
  document.querySelector("#status").textContent = "Library unavailable. Reload to retry.";
});
