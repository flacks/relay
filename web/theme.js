// Restore the color preference before CSS loads, including on slow links.
try {
  const saved = localStorage.getItem("relay.theme");
  if (saved) document.documentElement.dataset.theme = saved;
} catch {
  // The switch also works in documents without persistent storage.
}
