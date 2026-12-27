// Apply the saved theme before loading styles, including on slow links.
try {
  if (localStorage.getItem("relay.theme") === "light") {
    document.documentElement.dataset.theme = "light";
  }
} catch {
  // Storage can be disabled. The in-page switch still works.
}
