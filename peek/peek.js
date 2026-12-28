import { EV } from "./abi.js";
import { openWindow } from "./window.js";
import { drawQuads2d, labels } from "./render.js";

const $ = (selector) => document.querySelector(selector);
const summary = $("#summary"),
  canvas = $("canvas"),
  filters = $("[role=group]");
const status = $("[role=status]");
const order = ["Review", "Working", "Waiting", "Ready"];
const group = ({ stage }) =>
  stage === "Blocked" || stage === "Paused" ? "Waiting" : stage;
let ui,
  selected = "",
  tasks = [],
  last,
  timer,
  loading = false;

function element(tag, text) {
  const node = document.createElement(tag);
  node.textContent = text;
  return node;
}

// Keep native links and text selection, including when WebAssembly isn't available.
function list() {
  const rows = tasks.filter((t) => !selected || selected === group(t));
  $("#title").textContent = selected || "Open tasks";
  $("#empty").hidden = rows.length > 0;
  $("#empty").textContent = selected
    ? "No tasks in this stage."
    : "All caught up.";
  for (const button of filters.children)
    button.setAttribute(
      "aria-pressed",
      String(button.dataset.stage === selected),
    );
  const focused = document.activeElement?.closest("li a")?.hash;
  $("ul").replaceChildren(
    ...rows.map((t) => {
      const link = element("a", "");
      link.href = "/#task/" + t.id + "/activity";
      link.dataset.stage = t.stage;
      link.append(
        element("span", t.stage),
        element("strong", t.title),
        element("small", (t.priority ? "★ " : "") + t.project + " · #" + t.id),
      );
      const row = element("li", "");
      row.append(link);
      return row;
    }),
  );
  if (focused)
    Array.from(document.links)
      .find((a) => a.hash === focused)
      ?.focus({ preventScroll: true });
}

function paint() {
  if (!ui || !summary.clientWidth) return;
  const w = summary.clientWidth,
    h = summary.clientHeight;
  const ratio = Math.min(3, window.devicePixelRatio || 1);
  const frame = ui.step(performance.now(), EV.resize, 0, w * 16, h * 16);
  canvas.width = Math.round(w * ratio);
  canvas.height = Math.round(h * ratio);
  const ctx = canvas.getContext("2d");
  drawQuads2d(ctx, frame, w, h, ratio);
  labels(ctx, frame.runs, w, h, ratio, "all", false);
  // Mirror Blood's metrics with native controls for keyboard and touch.
  if (frame.runs.length !== order.length * 2) throw Error();
  for (const [i, stage] of order.entries()) {
    if (frame.runs[i * 2].text !== stage) throw Error();
    const button = filters.children[i];
    const value = frame.runs[2 * i + 1].text;
    button.setAttribute("aria-label", stage + " · " + value);
  }
}

function fallback() {
  ui?.close();
  ui = null;
  summary.hidden = true;
  $("#notice").hidden = false;
  selected = "";
  if (last) list();
}

async function chart() {
  try {
    const data = await fetch("surface.wasm");
    if (!data.ok) throw Error();
    ui = await openWindow(await data.arrayBuffer(), 640, 100, true);
    for (const stage of order) {
      const button = element("button", "");
      button.dataset.stage = stage;
      button.setAttribute("aria-pressed", "false");
      button.onclick = () => {
        selected = selected === stage ? "" : stage;
        list();
      };
      filters.append(button);
    }
    new ResizeObserver(() => {
      try {
        paint();
      } catch {
        fallback();
      }
    }).observe(summary);
    sync();
  } catch {
    fallback();
  }
}

function sync() {
  if (!ui || !last) return;
  try {
    const stages = JSON.stringify(tasks.map((t) => t.stage));
    if (!ui.edit(performance.now(), 0n, 0, 0, 0, stages)) throw Error();
    summary.hidden = false;
    paint();
  } catch {
    fallback();
  }
}

async function refresh() {
  clearTimeout(timer);
  if (document.hidden || loading) return;
  loading = true;
  try {
    const response = await fetch("/api/peek", {
      cache: "no-store",
      signal: AbortSignal.timeout(10000),
    });
    if (!response.ok) throw Error();
    const { tasks: rows } = await response.json();
    rows.sort((a, b) => order.indexOf(group(a)) - order.indexOf(group(b)));
    const signature = JSON.stringify(rows);
    if (signature !== last) {
      tasks = rows;
      last = signature;
      sync();
      list();
    }
    status.textContent = "Updated " + new Date().toLocaleTimeString();
    status.className = "";
  } catch {
    status.textContent = last
      ? "Offline · Last known tasks"
      : "Offline · Retrying…";
    status.className = "stale";
  } finally {
    loading = false;
    if (!document.hidden) timer = setTimeout(refresh, 20000);
  }
}
document.addEventListener("visibilitychange", refresh);
chart();
refresh();
