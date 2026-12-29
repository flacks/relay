import { EV } from "./abi.js";
import { openWindow } from "./window.js";
import { drawQuads2d, labels } from "./render.js";

const $ = (selector) => document.querySelector(selector);
const summary = $("#summary"),
  canvas = $("canvas"),
  filters = $("[role=group]");
const status = $("[role=status]");
const project = $("#project"),
  reset = $("#reset");
const decoder = new TextDecoder("utf-8", { fatal: true });
let ui,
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
function list(rows, stage = "") {
  $("#title").textContent = (stage || "Open tasks") + " · " + rows.length;
  $("#empty").hidden = rows.length > 0;
  $("#empty").textContent = stage
    ? "No tasks in this stage."
    : "All caught up.";
  const focused = document.activeElement?.closest("li a")?.hash;
  const links = document.createDocumentFragment();
  for (const t of rows) {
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
    links.append(row);
  }
  $("ul").replaceChildren(links);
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
  if (frame.runs.length !== filters.children.length * 2) throw Error();
  for (const [i, button] of Array.from(filters.children).entries()) {
    button.dataset.stage = frame.runs[i * 2].text;
    button.setAttribute(
      "aria-label",
      button.dataset.stage + " · " + frame.runs[i * 2 + 1].text,
    );
  }
}

function fallback() {
  ui?.close();
  ui = null;
  summary.hidden = $("#toolbar").hidden = true;
  $("#notice").hidden = false;
  if (last) list(tasks);
}

function update(action) {
  if (!ui || !last) return;
  try {
    if (!ui.edit(performance.now(), 0n, 0, 0, 0, JSON.stringify(action)))
      throw Error();
    // Copy before step(), which may invalidate the WASM view.
    const view = JSON.parse(decoder.decode(ui.projection()));
    summary.hidden = $("#toolbar").hidden = false;
    paint();
    for (const button of filters.children)
      button.setAttribute(
        "aria-pressed",
        String(button.dataset.stage === view.stage),
      );
    if (action.op !== "stage") {
      project.replaceChildren(new Option("All projects · " + tasks.length, ""));
      for (const { name, count } of view.projects)
        project.add(new Option(name + " · " + count, name));
    }
    project.value = view.project;
    reset.disabled = !view.stage && !view.project;
    list(
      view.rows.map((i) => tasks[i]),
      view.stage,
    );
  } catch {
    fallback();
  }
}

function sync() {
  if (!ui) return list(tasks);
  update({
    op: "snapshot",
    tasks: tasks.map(({ stage, project, priority }) => ({
      stage,
      project,
      priority,
    })),
  });
}

project.onchange = () => update({ op: "project", value: project.value });
reset.onclick = () => {
  update({ op: "reset" });
  project.focus();
};

async function chart() {
  try {
    const data = await fetch("surface.wasm");
    if (!data.ok) throw Error();
    ui = await openWindow(await data.arrayBuffer(), 640, 100, true);
    for (let i = 0; i < 4; i++) {
      const button = element("button", "");
      button.onclick = () =>
        update({ op: "stage", value: button.dataset.stage });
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
    const signature = JSON.stringify(rows);
    // A polling update must not replace text while someone is copying it.
    if (signature !== last && last && window.getSelection()?.toString()) return;
    if (signature !== last) {
      tasks = rows;
      last = signature;
      sync();
    }
    status.textContent =
      "Updated " +
      new Date().toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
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
