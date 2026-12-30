"use strict";
const $ = (s) => document.querySelector(s);
const esc = (v) =>
  String(v ?? "").replace(
    /[&<>"']/g,
    (ch) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        ch
      ],
  );
const code = (v) => esc(v).replace(/`([^`\n]+)`/g, "<code>$1</code>");
const paths = {
  jump: "M12 4v13m-5-5 5 5 5-5M6 21h12",
  "Relay code": "M8 7 3 12l5 5m8-10 5 5-5 5M14 3l-4 18",
  "Relay docs": "M5 3h14v18H5zM9 8h6m-6 4h6m-6 4h3",
  download: "M12 3v12m-5-5 5 5 5-5M4 16v5h16v-5",
  Relay: "M8 6l-6 6 6 6m8-12 6 6-6 6M14 4l-4 16",
  Parcel: "M3 7l9-5 9 5v10l-9 5-9-5V7Zm0 0 9 5 9-5m-9 5v10M7.5 4.5l9 5",
  folder: "M3 5h7l2 3h9v11H3z",
  Folio: "M5 3h11v14H5zM9 20h10V7M8 7h5m-5 4h5",
  Cadence:
    "M12 6v6l4 2M9 2h6M12 2v2M19 5l2 2M21 13a9 9 0 1 1-18 0 9 9 0 0 1 18 0Z",
  commit: "M2 12h6m8 0h6M16 12a4 4 0 1 1-8 0 4 4 0 1 1 8 0Z",
  file: "M14 2H5v20h14V7l-5-5v5h5M9 12h6m-6 4h6",
  error: "M12 7v6m0 4h.01M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0Z",
  moon: "M21 14a9.5 9.5 0 0 1-11-11A9.5 9.5 0 1 0 21 14Z",
  board: "M3 4h18v16H3zM10 4v16M10 11h11",
  star: "m12 2 3 6.6 7 .8-5 5 1.3 7-6.3-3.5-6.3 3.5 1.3-7-5-5 7-.8z",
  library: "M4 4v16M9 4v16M14 5l5 15",
  learn: "M12 3v18M12 6Q7 3 2 5v14q5-2 10 1 5-3 10-1V5Q17 3 12 6Z",
  check: "m5 12 5 5L20 7",
  done: "M22 12a10 10 0 1 1-10-10 10 10 0 0 1 10 10Zm-14 0 3 3 5-6",
  search: "M17 10a7 7 0 1 1-7-7 7 7 0 0 1 7 7Zm-2 5 6 6",
  fork: "M6 3v12m0 0a3 3 0 1 0 0 6 3 3 0 1 0 0-6Zm0 0q12 0 12-6m0 0a3 3 0 1 0 0-6 3 3 0 1 0 0 6Z",
  menu: "M3 6h18M3 12h18M3 18h18",
  back: "M20 12H4m7-7-7 7 7 7",
  send: "M12 19V5m-6 6 6-6 6 6",
  Sundial:
    "M17 12a5 5 0 1 1-5-5 5 5 0 0 1 5 5ZM12 2v2m0 16v2M2 12h2m16 0h2M5 5l1 1m12 12 1 1m0-14-1 1M6 18l-1 1",
  Fieldnotes: "M5 3h14v18H5zM9 3v18m3-13h4m-4 4h3",
  Canopy: "M12 2 3 18h18L12 2Zm0 9v11",
  bolt: "M14 2 4 14h7l-1 8 10-13h-7z",
  plus: "M12 5v14M5 12h14",
  close: "M6 6l12 12M6 18 18 6",
};
const ico = (n) =>
  `<svg aria-hidden="true" viewBox="0 0 24 24"><path d="${paths[n] || paths.board}"/></svg>`;
const btn = (action, label, cls = "", id = "") =>
  `<button class="${cls}" data-do="${action}" data-id="${id}">${label}</button>`;
const project = (p) =>
  `<span class="project ${esc(p)}">${ico(p)}</span>${esc(p)}`;
const ref = (t) =>
  `${esc(t.project.slice(0, 3).toUpperCase())}-${String(t.id).padStart(2, "0")}`;
const age = (e) =>
  new Date(e.at * 1000).toLocaleTimeString([], {
    hour: "2-digit",
    minute: "2-digit",
  });
const stages = ["Review", "Working", "Paused", "Blocked", "Ready", "Done"];
const displayStage = (t) =>
  t.stage === "Blocked" && t.paused ? "Paused" : t.stage;
const callCount = (t) => `Call ${Number(t.turn)} / ${Number(t.budget || 6)}`;
let tasks = [],
  cfg = {},
  item = null,
  mode = "Board",
  filter = "",
  tab = "Activity",
  seq = 0,
  toastTimer;
const drafts = new Map(),
  sending = new Set();
const current = () => item?.task;
const say = (text) => {
  clearTimeout(toastTimer);
  $("#toast").hidden = false;
  $("#toast").textContent = text;
  toastTimer = setTimeout(() => ($("#toast").hidden = true), 4200);
};
async function api(path, data) {
  const res = await fetch(
    "/api/" + path,
    data
      ? {
          method: "POST",
          headers: { "Content-Type": "application/json", "X-Relay": "1" },
          body: JSON.stringify(data),
        }
      : {},
  );
  const out = await res.json();
  if (!res.ok) throw Error(out.error || "Request refused");
  return out;
}
// Use the existing Peek module without delaying first paint. The board can
// also run from a source checkout without a compiled surface.
let surface,
  started = false,
  lastSnapshot,
  lastView;
const queue = $("#queue"),
  search = $("#search"),
  stagePicker = $("#stage");
async function loadBoard() {
  started = true;
  try {
    const [{ openWindow }, data] = await Promise.all([
      import("/peek/window.js"),
      fetch("/peek/surface.wasm"),
    ]);
    if (!data.ok) return;
    surface = await openWindow(await data.arrayBuffer(), 1, 1, true);
  } catch {
    return;
  }
  // Reuse the loaded task when the module arrives. Leave active
  // selections and open dialogs alone, just as on a live update.
  const view = boardView();
  nav(view);
  if (mode !== "Learning") list(view);
  if (
    current() &&
    !loading &&
    mayRefresh() &&
    ["Activity", "Changes"].includes(tab)
  )
    detail({ live: true });
}

function browserBoard(input) {
  const counts = new Map(input.projects.map((p) => [p, 0]));
  const rows = new Map(stages.map((s) => [s, []]));
  let done = 0;
  input.tasks.forEach((task, i) => {
    const { project, match } = task,
      completed = task.stage === "Done";
    if (completed) done++;
    counts.set(project, (counts.get(project) || 0) + Number(!completed));
    if (
      match &&
      completed === input.completed &&
      (!input.project || input.project === project)
    )
      rows.get(displayStage(task))?.push(i);
  });
  const groups = stages
    .filter((s) => (s === "Done") === input.completed)
    .map((stage) => ({
      stage,
      count: rows.get(stage).length,
      rows: !input.stage || stage === input.stage ? rows.get(stage) : [],
    }));
  return {
    open: input.tasks.length - done,
    done,
    projects: Array.from(counts, ([name, count]) => ({ name, count })),
    groups,
  };
}

function boardView() {
  const query = search.value.toLowerCase();
  const input = {
    op: "board",
    completed: mode === "Completed",
    project: filter,
    stage: mode === "Board" ? stagePicker.value : "",
    projects: cfg.projects || [],
    // Never send the search, titles, task IDs or worker names to the surface.
    tasks: tasks.map((t) => ({
      project: t.project,
      stage: t.stage,
      paused: !!t.paused,
      match:
        !query ||
        [t.title, t.project, ref(t), t.worker]
          .join(" ")
          .toLowerCase()
          .includes(query),
    })),
  };
  if (!started && cfg.peek) loadBoard();
  return boardProjection(input);
}

// Each operation is stateless. Copy the borrowed bytes before another
// edit, and cache only the board snapshot, never an activity or report.
function projectSurface(input, valid) {
  if (!surface) return null;
  try {
    const snapshot = JSON.stringify(input);
    if (snapshot === lastSnapshot) return lastView;
    if (!surface.edit(performance.now(), 0n, 0, 0, 0, snapshot)) return null;
    const view = JSON.parse(
      new TextDecoder("utf-8", { fatal: true }).decode(surface.projection()),
    );
    if (!valid(view)) return null;
    if (input.op === "board") {
      lastSnapshot = snapshot;
      lastView = view;
    }
    return view;
  } catch {
    if (!surface.dead) surface.close();
    surface = lastSnapshot = lastView = null;
    return null;
  }
}

function boardProjection(input) {
  const view = projectSurface(
    input,
    (v) =>
      v.open + v.done === tasks.length &&
      Array.isArray(v.projects) &&
      Array.isArray(v.groups) &&
      v.groups.every((g) => Number.isInteger(g.count) && Array.isArray(g.rows)),
  );
  queue.dataset.engine = view ? "blood" : "browser";
  return view || browserBoard(input);
}

// Leave focus, open pickers and scroll position alone on unchanged polls.
const rendered = new WeakMap();
function replaceContent(node, markup) {
  if (rendered.get(node) === markup) return;
  rendered.set(node, markup);
  node.innerHTML = markup;
}

function resetFilters() {
  search.value = "";
  stagePicker.value = "";
}

let lessons;
function nav(view) {
  // Don't reproject the skill catalog on every board poll.
  lessons = mode === "Learning" ? learningView() : null;
  const pending =
    lessons?.pending ??
    cfg.skills.filter((s) => s.state === "Suggested").length +
      (cfg.related?.pairs?.length || 0);
  const choices = [
    ["Board", "board", view.open],
    ["Learning", "learn", pending],
    ["Completed", "done", view.done],
  ];
  replaceContent(
    $("#nav"),
    choices
      .map(([name, i, n]) =>
        btn(
          "view",
          ico(i) + name + `<b>${n}</b>`,
          name === mode && !filter ? "selected" : "",
          name,
        ),
      )
      .join("") +
      (cfg.library
        ? '<a class="source-link" href="/library/">' +
          ico("library") +
          "Skill library <b>" +
          esc(cfg.library.count) +
          "</b></a>"
        : "") +
      (cfg.source
        ? '<a class="source-link" href="/source.html" target="_blank" rel="noopener" title="Relay source · read only · opens in a new tab">' +
          ico("fork") +
          "Source map <b>↗</b></a>"
        : "") +
      (cfg.peek === true
        ? '<a class="source-link" href="/peek/">' + ico("board") + "Peek</a>"
        : "") +
      "<h3>Projects</h3>" +
      view.projects
        .map(({ name, count }) =>
          btn(
            "project",
            project(name) + `<b>${count}</b>`,
            name === filter ? "selected" : "",
            esc(name),
          ),
        )
        .join(""),
  );
  stagePicker.hidden = mode !== "Board";
  $("header h1").textContent = filter || mode;
  $("#filter").hidden = mode === "Learning";
  $("#add").hidden = mode === "Learning" || filter === "Relay";
}
const ratingLabel = (rating) =>
  rating === "helpful" ? "Helpful" : "Not useful";

function browserLearning({ skills, pairs, editable }) {
  const counts = new Array(skills.length).fill(0);
  let pending = pairs;
  for (const s of skills) {
    if (s.state === "Enabled") counts[s.group]++;
    if (s.state === "Suggested") pending++;
  }
  return {
    pending,
    compare: !!pairs,
    hint: !pairs && !!pending && !skills.some((s) => s.recurring),
    rows: skills.map((s) => ({
      active: counts[s.group],
      badge: !s.recurring ? "" : s.corrected ? "correction" : "review",
      library:
        !editable || !s.accepted
          ? ""
          : s.corrected || (s.recurring && s.state === "Suggested")
            ? "proposal"
            : "draft",
    })),
  };
}

function learningView() {
  const groups = new Map();
  const pairs = cfg.related?.pairs?.length || 0;
  const skills = cfg.skills.map((s) => {
    if (!groups.has(s.project)) groups.set(s.project, groups.size);
    return {
      group: groups.get(s.project),
      state: s.state,
      accepted: s.accepted >= 1,
      recurring: !!s.recurring,
      corrected: !!s.corrections,
    };
  });
  const input = {
    op: "learning",
    pairs,
    editable: !!cfg.library?.editable,
    skills,
  };
  const view = projectSurface(
    input,
    (v) =>
      v &&
      Object.keys(v).length === 4 &&
      v.compare === !!pairs &&
      Number.isInteger(v.pending) &&
      v.pending >= pairs &&
      v.pending <= pairs + skills.length &&
      typeof v.hint === "boolean" &&
      Array.isArray(v.rows) &&
      v.rows.length === skills.length &&
      v.rows.every(
        (r, i) =>
          r &&
          Object.keys(r).length === 3 &&
          Number.isInteger(r.active) &&
          r.active >= 0 &&
          r.active <= skills.length &&
          ["", "correction", "review"].includes(r.badge) &&
          ["", "proposal", "draft"].includes(r.library) &&
          (!r.library || (input.editable && skills[i].accepted)),
      ),
  );
  return {
    ...(view || browserLearning(input)),
    engine: view ? "blood" : "browser",
  };
}

const ruleHints = {
  "": "",
  empty: "Enter a rule.",
  long: "Shorten to 1,200 bytes to save.",
  limit: "Shorten and save before enabling.",
  save: "Save edit first.",
  full: "Disable a skill in this project first.",
};
function ruleControls(bytes, limit, active, enabled, changed) {
  const input = { op: "rule", bytes, limit, active, enabled, changed };
  const view = projectSurface(
    input,
    (v) =>
      v &&
      Object.keys(v).length === 3 &&
      typeof v.hint === "string" &&
      Object.hasOwn(ruleHints, v.hint) &&
      typeof v.save === "boolean" &&
      typeof v.enable === "boolean" &&
      (!v.save || (changed && bytes > 0 && bytes <= 1200)) &&
      (!v.enable ||
        (!changed &&
          !enabled &&
          !v.hint &&
          bytes > 0 &&
          bytes <= limit &&
          active < 3)),
  );
  $("#detail").dataset.engine = view ? lessons.engine : "browser";
  if (view) return view;
  let hint = "";
  if (!bytes) hint = "empty";
  else if (bytes > 1200) hint = "long";
  else if (bytes > limit) hint = "limit";
  else if (changed) hint = "save";
  else if (!enabled && active >= 3) hint = "full";
  return {
    hint,
    save: changed && !!bytes && bytes <= 1200,
    enable: !enabled && !hint,
  };
}

function relatedRows() {
  const { pairs = [], state } = cfg.related || {};
  const note =
    state === "checking"
      ? "Local Ollama is checking for related corrections. Reopen Learning for results."
      : state === "unavailable"
        ? "Local comparison unavailable. Exact matches still work."
        : "";
  if (!pairs.length && !note) return "";
  return `<div class="group"><h3>Related corrections <b>${pairs.length}</b></h3>
    ${note ? `<p class="skill-hint">${note}</p>` : ""}
    ${pairs
      .map((p, i) =>
        btn(
          "compare",
          `<span class="meta">${project(p.project)}<b>#${Number(p.left.task)} · #${Number(p.right.task)}</b></span>
      <strong>${esc(p.left.text)}</strong><span class="worker">Compare wording →</span>`,
          item?.pair === p ? "row selected" : "row",
          i,
        ),
      )
      .join("")}</div>`;
}

function compareCorrections(p) {
  const decimal = (n) => (n / 1000).toFixed(3);
  const option = (side) => {
    const row = p[side];
    return `<div class="review-card">
      <a href="#task/${Number(row.task)}/activity" class="open-source" target="_blank" rel="noopener">#${Number(row.task)} · ${esc(row.title)} ↗</a>
      <label class="check"><input type="radio" name="wording" value="${side}">
      <span class="review-quote">${esc(row.text)}</span></label></div>`;
  };
  $("#detail").innerHTML =
    `<div class="bar">${back()}<div class="meta">${ico("learn")} Learning</div></div>
    <article class="learning" id="comparison">
    <h2>Compare corrections</h2><p class="meta">${project(p.project)} · 2 accepted tasks</p>
    <p id="wording-hint">If both corrections mean the same thing, choose the wording to keep.</p>
    <div role="radiogroup" aria-labelledby="wording-hint">${option("left")}${option("right")}</div>
    <div class="buttons">${btn("separate", "Keep separate")}<button class="primary" data-do="suggest" disabled>Suggest rule</button></div>
    <p>You can review the suggested rule before enabling it or updating a skill.</p>
    <h3>Why Relay paired these</h3><p>${esc(p.reason)}</p>
    <small>Local Ollama · Cosine similarity ${decimal(p.score)} · Minimum ${decimal(p.threshold)}</small></article>`;
  $("#comparison").onchange = () => {
    $('#comparison [data-do="suggest"]').disabled = false;
  };
}

async function decidePair(action) {
  const panel = $("#comparison"),
    p = item?.pair;
  const choice =
    action === "separate"
      ? "separate"
      : panel?.querySelector(":checked")?.value;
  if (!choice || !p) return;
  const controls = panel.querySelectorAll("input:enabled,button:enabled");
  for (const control of controls) control.disabled = true;
  try {
    const result = await api("action", {
      op: "related",
      left: p.left.task,
      right: p.right.task,
      choice,
    });
    if (!panel.isConnected) return;
    await refresh(result.id);
    say(
      result.id
        ? "Rule suggested in Learning."
        : "Kept these corrections separate.",
    );
  } catch (e) {
    if (panel.isConnected) await refresh(0);
    throw e;
  } finally {
    for (const control of controls) control.disabled = false;
  }
}

function feedbackHistory() {
  const rows = cfg.guideFeedback;
  if (!rows?.length) return "";
  return `<details id="guide-feedback" class="guide"${$("#guide-feedback")?.open ? " open" : ""}>
    <summary><strong>Skill feedback</strong><small>Recent ratings · ${rows.length}</small></summary>
    ${rows
      .map(
        (
          r,
        ) => `<a class="feedback-item" href="#task/${Number(r.task)}/context" target="_blank" rel="noopener">
      <span><strong>${ratingLabel(r.rating)}</strong> · ${r.accepted ? "Accepted" : "Pending review"}</span>
      <small>${esc(r.id)} · ${guideLines(r)}</small>
      <span>${esc(r.project)} · #${esc(r.task)} ${esc(r.title)} ↗</span>
    </a>`,
      )
      .join("")}
  </details>`;
}
function recurrence(s, badge) {
  if (!badge) return "";
  const label =
    badge === "correction"
      ? `Repeated correction · ${esc(s.corrections)} tasks`
      : `Recurring · ${esc(s.accepted)} accepted reviews`;
  return `<span class="worker recurring">${ico("learn")} ${label}</span>`;
}
function list(view = boardView()) {
  if (mode === "Learning") {
    $("#list").dataset.engine = lessons.engine;
    const hint = lessons.hint
      ? '<p class="skill-hint">No repeats yet. Rules from two accepted reviews appear first.</p>'
      : "";
    const related = relatedRows();
    replaceContent(
      $("#list"),
      related +
        feedbackHistory() +
        (related && cfg.skills.length
          ? '<div class="group"><h3>Project skills</h3></div>'
          : "") +
        hint +
        cfg.skills
          .map((s, i) =>
            btn(
              "skillview",
              `<span class="meta">${project(s.project)} <b>${esc(s.state)}</b></span><strong>${code(s.text)}</strong>${recurrence(s, lessons.rows[i].badge)}`,
              "row " + (item?.skill === s.id ? "selected" : ""),
              esc(s.id),
            ),
          )
          .join("") ||
        '<p class="empty">Suggestions appear here after a verified run.</p>',
    );
    return;
  }
  delete $("#list").dataset.engine;
  if (!stagePicker.hidden) {
    const chosen = stagePicker.value;
    const count = view.groups.reduce((n, g) => n + g.count, 0);
    replaceContent(
      stagePicker,
      `<option value="">All open · ${count}</option>` +
        view.groups
          .map(
            ({ stage, count }) =>
              `<option value="${stage}">${stage} · ${count}</option>`,
          )
          .join(""),
    );
    stagePicker.value = chosen;
    stagePicker.classList.toggle("active", !!chosen);
  }
  const groups =
    view.groups
      .map(({ stage, rows }) => {
        if (!rows.length) return "";
        return (
          `<div class="group"><h3><i class="${stage}"></i>${stage} <b>${rows.length}</b></h3>` +
          rows
            .map((i) => {
              const t = tasks[i];
              return btn(
                "open",
                `<span class="meta">${project(t.project)}<small>${ref(t)}</small></span><strong>${esc(t.title)}</strong><span class="worker">${t.priority ? ico("star") : ""}${ico("bolt")}${esc(Providers.name(t))}${t.parent ? " · Fork of #" + t.parent : ""}${stage === "Working" || stage === "Paused" ? `<span class="calls">${t.pendingScope ? "Scope review" : callCount(t)}</span>` : ""}</span>`,
                "row " + (t.id === current()?.id ? "selected" : ""),
                t.id,
              );
            })
            .join("") +
          "</div>"
        );
      })
      .join("") ||
    (search.value || stagePicker.value
      ? '<div class="empty">No matching tasks<button id="clear-filters" data-do="clear-filters">Clear filters</button></div>'
      : `<p class="empty">No ${mode === "Completed" ? "completed" : "open"} tasks</p>`);
  const plan = projectPlan(filter);
  replaceContent($("#list"), (plan ? planButton(plan) : "") + groups);
}
function showTheme() {
  const light = document.documentElement.dataset.theme === "light";
  $("#theme").innerHTML =
    ico(light ? "moon" : "Sundial") + (light ? "Dark mode" : "Light mode");
}
showTheme();
const back = () => btn("back", ico("back") + "Back", "mobile");
function skillEvidence(s) {
  if (!s.recurring) {
    const source = esc(s.evidence?.[0]?.task ?? s.task);
    return `<div class="review-tools">${btn("source", "Open source task #" + source, "", source)}${s.accepted ? "<small>1 accepted review</small>" : ""}</div>`;
  }
  const latest =
    s.accepted > s.evidence.length
      ? ` · ${s.corrections ? "showing" : "latest"} ${s.evidence.length}`
      : "";
  return (
    `<h3>Recurring · ${esc(s.accepted)} accepted reviews${latest}</h3>` +
    s.evidence
      .map((e) => {
        const meta = [
          e.paraphrase
            ? "Confirmed paraphrase"
            : e.correction
              ? "Your correction"
              : "Worker suggestion",
          e.revision && sourceLabel(e.revision),
          e.checks > 0 && `${esc(e.passed)}/${esc(e.checks)} checks passed`,
          esc(e.milestone),
        ]
          .filter(Boolean)
          .join(" · ");
        return `<div class="review-card">
        <div class="review-quote">${esc(e.rule)}</div>
        <div class="review-tools"><a class="open-source" href="#task/${Number(e.task)}/activity" target="_blank" rel="noopener">#${esc(e.task)} · ${esc(e.title)} ↗</a>
        ${meta ? `<small>${meta}</small>` : ""}</div></div>`;
      })
      .join("")
  );
}

function bindLessonGuides(s, picker) {
  const input = picker.querySelector("input");
  const status = picker.querySelector('[role="status"]');
  const results = $("#lesson-results");
  let request = 0;
  async function search() {
    const tick = ++request;
    const query = input.value.trim();
    results.replaceChildren();
    status.textContent = "Matching skills locally…";
    try {
      const { revision, rows } = await api("lesson-guides", {
        lesson: s.id,
        rev: s.rev,
        accepted: s.accepted,
        query,
      });
      if (tick !== request || !picker.isConnected) return;
      status.textContent = rows.length
        ? query
          ? "Matching skills"
          : "Suggested for this rule"
        : query
          ? "No matching skills."
          : "No suggestions. Try a skill name or topic.";
      results.innerHTML = rows
        .map(({ id, reasons, included }) => {
          const path = [s.id, s.rev, s.accepted, revision, id].join("/");
          const action = included
            ? "<small>Already included</small>"
            : `<a class="open-source" href="/library/#lesson/${esc(path)}" target="_blank" rel="noopener" title="Open a draft in a new tab">Draft edit</a>`;
          return `<div class="review-tools"><div><strong>${esc(id)}</strong><small>${esc(reasons.join(" · "))}</small></div>${action}</div>`;
        })
        .join("");
    } catch (e) {
      if (tick === request) status.textContent = e.message;
    }
  }
  picker.ontoggle = () => {
    if (picker.open && picker.isConnected) search();
  };
  picker.querySelector("form").onsubmit = (e) => {
    e.preventDefault();
    search();
  };
  input.oninput = () => {
    if (!input.value) search();
  };
}

function learning() {
  $("#detail").dataset.engine = lessons.engine;
  if (item?.pair) return compareCorrections(item.pair);
  const index = cfg.skills.findIndex((s) => s.id === item?.skill);
  const s = cfg.skills[index];
  const enabled = s?.state === "Enabled";
  const { active, library } = lessons.rows[index] || {};
  // Opening the selected row again on mobile should keep the search and draft.
  const proposal = library === "proposal";
  const key =
    s &&
    [s.id, s.rev, s.accepted, active, library, cfg.library?.revision].join("/");
  if (s && $("#rule")?.dataset.key === key) return;
  const title = s?.corrections
    ? "Repeated correction"
    : s
      ? "Project skill"
      : "Learn from verified work";
  $("#detail").innerHTML =
    `<div class="bar">${back()}<div class="meta">${ico("learn")} Learning</div></div><article class="learning"><h2>${title}</h2>` +
    (s
      ? `<p class="meta">${project(s.project)} · ${esc(s.state)} · rev ${esc(s.rev)} · ${active}/3 active</p>
 <p>${s.corrections ? `You requested this change on ${esc(s.corrections)} tasks you accepted. ` : ""}Future workers on this project receive enabled rules. Evidence stays here.${enabled ? " Saving an edit returns the rule to review." : ""}</p>
 <label>Rule<textarea id="rule" rows="4" aria-describedby="rule-size rule-hint"></textarea></label>
 <div class="review-tools"><small id="rule-size"></small><strong id="rule-hint" role="status"></strong></div>
 <div class="buttons">${s.state === "Suggested" ? btn("dismiss", "Dismiss") : ""}${btn("save", "Save edit")}${enabled ? btn("disable", "Disable") : btn("enable", "Enable skill", "primary")}</div>
 ${
   library
     ? `<details id="lesson-guides" class="guide">
 <summary><strong>Update library</strong></summary>
 ${
   proposal
     ? `<div class="review-quote">- ${esc(s.text.trim().replace(/\r?\n/g, " "))}</div>
 <small>Review the diff before adding this lesson to a skill shared across projects.</small>`
     : "<small>Draft this rule in an existing skill. You can edit it and review the diff before committing locally.</small>"
 }
 <form><input type="search" aria-label="Find a skill or topic" placeholder="Skill or topic" maxlength="120" autocomplete="off"><button>Find skill</button></form>
 <div role="status"></div><div id="lesson-results"></div>
 </details>`
     : ""
 }
 ${skillEvidence(s)}
 ${enabled ? `<h3>Shared memory</h3><p>Preview only. Nothing is written to shared memory.</p>${btn("memory", "Preview memory-mcp")}<pre id="memory"></pre>` : ""}`
      : "<p>After a review, propose a rule from the task. Enabled rules are included in future work for the same project.</p>") +
    "</article>";
  if (!s) return;
  const input = $("#rule");
  input.dataset.key = key;
  const picker = $("#lesson-guides");
  if (picker) {
    bindLessonGuides(s, picker);
    if (proposal) picker.open = true;
  }
  input.defaultValue = s.text.replace(/\r\n?/g, "\n");
  function validate() {
    const changed = input.value !== input.defaultValue;
    if (picker) picker.hidden = changed;
    const bytes = new TextEncoder().encode(input.value.trim()).length;
    const limit = s.limit ?? 1200;
    $("#rule-size").textContent = `${bytes}/${limit} bytes`;
    const controls = ruleControls(bytes, limit, active, enabled, changed);
    $("#rule-hint").textContent = ruleHints[controls.hint];
    $('[data-do="save"]').disabled = !controls.save;
    for (const action of ["dismiss", "disable", "memory", "enable"]) {
      const control = $(`[data-do="${action}"]`);
      if (control)
        control.disabled = action === "enable" ? !controls.enable : changed;
    }
    if (changed && enabled) $("#memory").textContent = "";
  }
  input.oninput = validate;
  validate();
}
function investigation(t) {
  const info = item.investigation;
  if (!info) return "";
  const files = Object.keys(item.files).sort();
  const focus = info.focus;
  const reference = (r) => {
    const i = files.indexOf(r.name);
    return focus?.path === r.path &&
      focus.line >= r.first &&
      focus.line <= r.last
      ? String(i) + "-" + (focus.line - r.first + 1)
      : String(i);
  };
  const title = info.question.replace(/\s+/g, " ") === t.title;
  return `<section class="investigation">
    <div class="source-head"><strong>${title ? "Cited code" : "Source question"}</strong>
    <code title="${esc(info.revision)}">${shortID(info.revision)}</code></div>
    ${title ? "" : `<p>${esc(info.question)}</p>`}
    ${focus ? `<small>Selected line · ${esc(focus.path)}:${focus.line}</small>` : ""}
    <div class="sources">${info.ranges.map((r) => btn("file", ico("file") + `<span>${esc(r.path)}:${r.first}${r.first === r.last ? "" : "–" + r.last}</span>`, "citation", reference(r))).join("")}</div>
    <small>Read only · ${info.revision === cfg.source ? "Saved with this task" : "Earlier snapshot · saved lines preserved"}</small>
  </section>`;
}
// Activity uses positions in one chronological snapshot. Pair only adjacent
// tool/evidence rows. Global event IDs can have gaps on a busy board.
const tools = new Set(["read", "edit", "recall", "search", "list", "history"]);
function browserActivity({ kinds, stage, pending, more, suggested }) {
  const last = kinds.lastIndexOf("started");
  let report = kinds.lastIndexOf("report");
  let checks = kinds.findLastIndex((k) => k === "checks" || k === "findings");
  let suggestion = kinds.lastIndexOf("suggestion");
  if (!["Review", "Done"].includes(stage) || report <= last || checks <= last)
    report = checks = -1;
  if (report < 0 || suggestion <= last || !suggested.includes(suggestion))
    suggestion = -1;
  const skip = new Set([
    report,
    checks,
    suggestion,
    pending ? kinds.lastIndexOf("scope-request") : -1,
  ]);
  const feed = [];
  for (let row = 0; row < kinds.length; row++) {
    if (skip.has(row)) continue;
    const paired = tools.has(kinds[row]) && kinds[row + 1] === "evidence";
    feed.push({ row, output: paired ? row + 1 : -1 });
    if (paired) row++;
  }
  return {
    report,
    checks,
    suggestion,
    feed: feed.reverse(),
    searchable: more || kinds.length > 12,
    testing: kinds.at(-1) === "testing",
  };
}

function activityView(t) {
  const rows = item.events;
  const suggested = new Map();
  for (const [index, event] of rows.entries()) {
    if (event.kind !== "suggestion") continue;
    const skill = cfg.skills.find(
      (s) =>
        s.project === t.project &&
        s.state === "Suggested" &&
        (s.id === event.skill || s.text === event.text),
    );
    if (skill) suggested.set(index, skill);
  }
  const input = {
    op: "activity",
    stage: t.stage,
    pending: !!t.pendingScope,
    more: !!item.more,
    kinds: rows.map((e) => e.kind),
    suggested: [...suggested.keys()],
  };
  const view = projectSurface(input, (v) => Array.isArray(v.feed));
  if (!view) $("#detail").dataset.engine = "browser";
  const data = view || browserActivity(input);
  return { ...data, skill: suggested.get(data.suggestion) };
}

function activity(t, timeline) {
  const rows = item.events;
  const report = rows[timeline.report],
    checks = rows[timeline.checks],
    suggestion = rows[timeline.suggestion],
    review = timeline.skill;

  const labels = {
    started: "Worker started",
    read: "Read",
    search: "Searched code",
    list: "Listed files",
    history: "Git history",
    edit: "Edited",
    checks: item.investigation ? "Read-only review" : "Checks passed",
    findings: "Read-only findings",
    testing: "Git worktree",
    repair: "Repair attempt",
    blocked: "Needs you",
    paused: "Worker paused",
    "scope-request": "Requested edit access",
    "scope-approved": "Edit scope expanded",
    "scope-denied": "Edit scope unchanged",
    stop: "Worker stopped",
    suggestion: "Skill suggested",
    created: "Task created",
    report: "Worker report",
    guide: "Direction",
    recall: "Searched history",
    reference: "Prior review",
    memory: "Memory",
    checkpoint: "Checkpoint",
    fork: "Forked task",
  };
  let top = "";
  if (report && checks) {
    top = `<div class="outcome">
   <div class="line"><h3>${ico("bolt")} Worker report</h3><time>${age(report)}</time></div>
   <div class="prose">${code(report.text)}</div>
   ${item.review ? resultCard(item.review) : `<div class="checked">${ico("done")}<div><strong>${item.investigation ? "Review complete" : "Checks passed"}</strong><div>${esc(checks.text)}</div></div></div>`}
   ${item.guides?.some((g) => canRate(t, g)) ? btn("tab", "Rate skill excerpts", "rate-skills", "Context") : ""}
   ${review ? `<div class="proposed">${ico("learn")}<div><strong>${review.recurring ? "Recurring suggestion" : "Suggested skill"}</strong><div>${code(suggestion.text)}</div></div>${btn("learning", "Review →", "", esc(review.id))}</div>` : ""}</div>`;
  }
  if (!report && item.review && t.stage !== "Ready")
    top = resultCard(item.review);
  if (t.paused && t.progress) top = savedProgress(t) + top;
  if (t.pendingScope) {
    top = scopeReview(t) + top;
  }
  const feed = timeline.feed.map(({ row, output }) => {
    const e = rows[row];
    const label = esc(labels[e.kind] || e.kind);
    const evidence =
      output >= 0 ? rows[output] : e.kind === "evidence" ? e : null;
    if (evidence) {
      const title =
        output >= 0
          ? `<strong>${label}</strong> <code>${esc(e.text)}</code>`
          : "<strong>Tool output</strong>";
      return `<section data-event="${e.seq}" class="event"><details data-seq="${evidence.seq}"><summary><time>${age(e)}</time>${title}</summary><pre>${esc(evidence.text)}</pre></details></section>`;
    }
    const body =
      e.kind === "started"
        ? `<small>${esc(e.text)}</small>`
        : e.kind === "created"
          ? ""
          : `<div class="prose">${code(e.text)}</div>`;
    return `<section data-event="${e.seq}" class="event ${esc(e.kind)}"><div class="line"><strong>${label}</strong><time>${age(e)}</time></div>${body}</section>`;
  });
  const find = timeline.searchable
    ? btn("find", ico("search") + "Search history", "find")
    : "";
  return (
    top +
    investigation(t) +
    '<div class="history"><h3>Timeline</h3>' +
    find +
    '</div><div class="timeline">' +
    feed.join("") +
    "</div>" +
    (item.more ? btn("older", "Load earlier events", "older") : "")
  );
}
function searchHistory(t) {
  $("#fields").innerHTML =
    '<h2>Search task history</h2><label>Words or phrase<input required minlength="2" maxlength="100" name="phrase" autocomplete="off"></label><div id="hits" aria-live="polite"></div>';
  $("#submit").disabled = false;
  $("#submit").textContent = "Search";
  submit = async ({ phrase }) => {
    const box = $("#hits");
    const hits = await api("history", { id: t.id, phrase });
    if (!box.isConnected || !$("#dialog").open) return;
    box.innerHTML =
      hits
        .map((hit) => {
          const words = Array.from(hit.text);
          const begin = hit.idx - 1,
            end = begin + Array.from(phrase.trim()).length;
          const slice = (i, j) => esc(words.slice(i, j).join(""));
          return `<details><summary>#${hit.seq} · ${esc(hit.kind)} · ${age(hit)}<div>${slice(Math.max(0, begin - 48), begin)}<mark>${slice(begin, end)}</mark>${slice(end, end + 48)}</div></summary><pre>${esc(hit.text)}</pre></details>`;
        })
        .join("") || "<p>No matches in this task.</p>";
    return "keep";
  };
  $("#dialog").showModal();
  $("#fields input").focus();
}
const shortID = (oid) => esc(oid.slice(0, 9));
function resultCard(r) {
  const { fixed } = reviewView(r);
  const note = r.commit
    ? `Commit ${shortID(r.commit)}${fixed ? " · " + fixed + " fixed" : ""}`
    : r.passed
      ? "Read-only check"
      : "No commit created";
  return `<div class="checked result ${r.passed ? "" : "failure"}">${ico(r.passed ? "done" : "error")}<div><strong>${esc(r.summary)}</strong>${note}</div>${btn("tab", "View changes →", "", "Changes")}</div>`;
}
function gitDiff({ path: filename, diff }, index) {
  const lines = diff.split("\n").slice(4);
  if (lines.at(-1) === "") lines.pop();
  let minus = 0,
    plus = 0;
  const body = lines
    .map((line) => {
      if (line.startsWith("@@"))
        return `<span class="hunk">${esc(line)}</span>`;
      const cls = line[0] === "+" ? "ins" : line[0] === "-" ? "del" : "";
      if (cls === "ins") plus++;
      if (cls === "del") minus++;
      return `<span class="${cls}">${esc(line)}</span>`;
    })
    .join("");
  const counts = `<span class="added">+${plus}</span><span class="removed">−${minus}</span>`;
  const name = ico("file") + esc(filename);
  return {
    jump: btn(
      "jump",
      `<span>${ico("jump")}${esc(filename)}</span>${counts}`,
      "",
      "patch-" + index,
    ),
    patch: `<section id="patch-${index}" aria-label="${esc(filename)}" tabindex="-1" class="patch"><div class="path">${btn("file", name, "path-link", Object.keys(item.files).sort().indexOf(filename))}${counts}</div><pre>${body}</pre></section>`,
  };
}

// A case is a recorded pair of program outputs. No generated diagram code runs.
function browserReview({ checks, selected, direction }) {
  const view = {
    passed: 0,
    skipped: 0,
    fixed: 0,
    failures: [],
    cases: [],
    index: -1,
  };
  for (const [i, c] of checks.entries()) {
    if (c.skipped) view.skipped++;
    else if (!c.pass) view.failures.push(i);
    else {
      view.passed++;
      if (!c.basePass || c.baseSkipped) view.fixed++;
    }
    if (c.sample) view.cases.push(i);
  }
  const n = view.cases.length;
  if (n) {
    const start =
      selected >= 0 && selected < n
        ? selected
        : Math.max(
            0,
            view.cases.findIndex((i) => checks[i].changed),
          );
    view.index = (start + direction + n) % n;
  }
  return view;
}

// Keep the actual inputs and outputs in the browser. Recorded samples
// must describe the same ordered measurements before we can compare them.
function reviewView(r, selected = -1, direction = 0) {
  const checks = r.tests.map((test, i) => {
    const before = r.before[i],
      base = before?.sample,
      change = test.sample;
    const sample = !!(
      base &&
      change &&
      typeof base.input === "string" &&
      base.input === change.input &&
      Array.isArray(base.values) &&
      Array.isArray(change.values) &&
      change.values.length &&
      base.values.length === change.values.length &&
      change.values.every((value, j) => {
        const prev = base.values[j];
        return (
          value &&
          prev &&
          typeof value.actual === "string" &&
          typeof prev.actual === "string" &&
          typeof value.path === "string" &&
          value.path === prev.path &&
          value.label === prev.label &&
          Object.hasOwn(item.files, value.path)
        );
      })
    );
    return {
      pass: !!test.pass,
      skipped: !!test.skipped,
      basePass: !!before?.pass,
      baseSkipped: !!before?.skipped,
      sample,
      changed:
        sample &&
        change.values.some((v, j) => base.values[j].actual !== v.actual),
    };
  });
  const input = { op: "review", checks, selected: selected ?? -1, direction };
  const view = projectSurface(
    input,
    (v) => Array.isArray(v.failures) && Array.isArray(v.cases),
  );
  if (!view) $("#detail").dataset.engine = "browser";
  return view || browserReview(input);
}

function caseView(r, { cases, index }) {
  if (!cases.length) return "";

  const options = cases
    .map(
      (test, i) =>
        `<option value="${i}" ${i === index ? "selected" : ""}>${esc(r.tests[test].name)}</option>`,
    )
    .join("");
  return `<section class="walkthrough"><div class="case-head"><strong>Test cases</strong><div>
  <button data-do="step" data-id="-1" aria-label="Previous case">${ico("back")}</button>
  <select aria-label="Test case" id="case-picker">${options}</select>
  <button data-do="step" data-id="1" aria-label="Next case">${ico("back")}</button></div></div>
  <div class="case-body" aria-live="polite">${drawCase(cases[index])}</div></section>`;
}
function drawCase(test) {
  const base = item.review.before[test].sample,
    change = item.review.tests[test].sample;
  const fields = change.values.map(({ label, path, actual, expected }, i) => {
    const was = base.values[i].actual;
    const file = Object.keys(item.files).sort().indexOf(path);
    return `<button data-do="file" data-id="${file}" title="Open ${esc(path)}">
      <span>${esc(label)}${ico("file")}</span>
      <span class="pair"><b class="${was === expected ? "" : "removed"}">${esc(was)}</b>
      <span class="arrow">→</span><b class="${actual !== expected ? "removed" : was === actual ? "" : "added"}">${esc(actual)}</b></span>
      ${actual !== expected ? `<small>Expected ${esc(expected)}</small>` : ""}
    </button>`;
  });
  const wide = change.values.some(
    (v, i) => Math.max(v.actual.length, base.values[i].actual.length) > 10,
  );
  return `<div class="sample-in"><span>${esc(change.label)}</span><b>${esc(change.input)}</b></div>
    <div class="sample-out${wide ? " wide" : ""}">${fields.join("")}</div>
    <small>Base → ${item.review.commit ? "Commit" : "Task copy"}</small>`;
}
function chooseCase(direction = 0) {
  const select = $("#case-picker");
  const { cases, index } = reviewView(
    item.review,
    select.selectedIndex,
    direction,
  );
  select.selectedIndex = index;
  browseState(current()).selectedCase = index;
  $(".case-body").innerHTML = drawCase(cases[index]);
}
document.addEventListener("change", (e) => {
  if (e.target.id === "case-picker") chooseCase();
});

function revisions(t, commit) {
  const refs = [["Base", t.base]];
  if (t.sourceRev) refs.unshift(["Source", t.sourceRev]);
  if (commit) refs.push(["Commit", commit]);
  return `<details class="revisions" data-seq="revisions"><summary>${ico("commit")}${refs.map(([label, oid]) => `<span>${label} <code>${shortID(oid)}</code></span>`).join(" → ")}</summary><pre>${refs.map(([label, oid]) => label.padEnd(8) + esc(oid)).join("\n")}</pre></details>`;
}
function reviewIndex(t, r, files, { failures, skipped, passed }) {
  const totals = [
    passed && passed + " passed",
    failures.length && failures.length + " failed",
    skipped && skipped + " skipped",
  ]
    .filter(Boolean)
    .join(" · ");
  const approved =
    t.stage === "Done" &&
    t.edit &&
    r.passed &&
    r.diff &&
    r.commit === t.commit &&
    /^[a-f0-9]{40}$/.test(t.commit);
  return `<div class="review-actions">
    ${btn("jump", ico(r.passed ? "done" : "error") + totals, r.passed ? "added" : "removed", "checks")}
    ${approved ? `<a href="/api/patch/${t.id}/${t.commit}" download>${ico("download")}Download patch</a>` : ""}
    </div>
    ${approved && t.parent ? `<small>This patch covers only changes since base <code>${shortID(t.base)}</code>.</small>` : ""}
    ${failures.length ? `<p class="failed-checks">Failed · ${failures.map((i) => esc(r.tests[i].name)).join(", ")}</p>` : ""}
    ${files.length > 1 ? `<div class="review-index" role="group" aria-label="Jump to a changed file">${files.map((f) => f.jump).join("")}</div>` : ""}`;
}
function changes(t) {
  const r = item.review;
  const filename = Object.keys(item.files)[0];
  const snapshot = `<p>${btn("tab", "Browse files", "", "Files")}</p>`;
  const refs =
    revisions(t, r?.commit) +
    codeScope() +
    (fileScope(item.scope)
      ? "<p>Static checks only. Run the project tests before merging.</p>"
      : "");
  if (!r) {
    if (item.scope) return refs + snapshot;
    const note = t.sourceRev
      ? docsNote(t.sourceRev)
      : "<p>Relay compares this copy with the base in a temporary Git worktree when the worker finishes. Only an edited copy that passes every test gets a local commit.</p>";
    return refs + snapshot + note;
  }
  const files = r.diff
    ? (r.patches || [{ path: filename, diff: r.diff }]).map(gitDiff)
    : [];
  const verdict = (check) =>
    check.skipped
      ? '<span class="skipped">Skipped</span>'
      : `<span class="${check.pass ? "added" : "removed"}">${ico(check.pass ? "check" : "close")}${check.pass ? "Pass" : "Fail"}</span>`;
  const view = reviewView(r, browseState(t).selectedCase);
  return (
    refs +
    reviewIndex(t, r, files, view) +
    caseView(r, view) +
    (files.length ? files.map((f) => f.patch).join("") : snapshot) +
    `<div class="compare" id="checks" tabindex="-1"><h3>${esc(r.suite || "Timer tests")}</h3><small>Base</small><small>${r.commit ? "Commit" : "Task copy"}</small>
 ${r.tests.map((test, i) => `<div class="name">${esc(test.name)}</div>${verdict(r.before[i])}${verdict(test)}`).join("")}</div>
 <details data-seq="test-log" class="test-log"><summary>${fileScope(item.scope) ? "Check details" : "Test output"}</summary><pre>${r.tests.map((test, i) => esc(test.name + "\n  Base    " + r.before[i].detail + "\n  Result  " + test.detail)).join("\n\n")}</pre></details>`
  );
}

// File navigation is local to the current task. No arbitrary filesystem paths.
let explorer = {};
function browseState(t) {
  if (explorer.id !== t.id)
    explorer = { id: t.id, query: "", closed: new Set() };
  const tip = t.commit || t.base;
  if (explorer.tip !== tip)
    Object.assign(explorer, { tip, history: null, selectedCase: null });
  return explorer;
}
function markMatch(text, q) {
  if (!q) return esc(text);
  const i = text.toLowerCase().indexOf(q);
  if (i < 0) return esc(text);
  return (
    esc(text.slice(0, i)) +
    "<mark>" +
    esc(text.slice(i, i + q.length)) +
    "</mark>" +
    esc(text.slice(i + q.length))
  );
}
function fileRows() {
  const q = explorer.query.trim().toLowerCase(),
    files = Object.keys(item.files).sort();
  const groups = new Map();
  const changed = new Set(item.review?.patches?.map((p) => p.path) || []);
  let count = 0;
  for (const [index, path] of files.entries()) {
    const slash = path.lastIndexOf("/"),
      dir = path.slice(0, slash + 1);
    const name = q ? path : path.slice(slash + 1);
    const results = [];
    if (q) {
      const lines = item.files[path].split("\n");
      const first =
        item.investigation?.ranges.find((r) => r.name === path)?.first ?? 1;
      for (let i = 0; i < lines.length && results.length < 6; i++)
        if (lines[i].toLowerCase().includes(q)) {
          results.push(
            btn(
              "file",
              `<span>${first + i}</span><code>${markMatch(lines[i], q)}</code>`,
              "hit",
              index + "-" + (i + 1),
            ),
          );
        }
      if (!results.length && !name.toLowerCase().includes(q)) continue;
    }
    const note = item.readonly.includes(path)
      ? "Read only"
      : changed.has(path)
        ? "Changed"
        : "";
    const row = btn(
      "file",
      ico("file") + `<span>${markMatch(name, q)}</span><small>${note}</small>`,
      "entry",
      index,
    );
    if (!groups.has(dir)) groups.set(dir, []);
    groups.get(dir).push(row + results.join(""));
    count++;
  }
  let body = "";
  for (const [dir, rows] of groups) {
    if (dir && !q) {
      const shut = explorer.closed.has(dir);
      body += btn(
        "folder",
        (shut ? "▸" : "▾") +
          ico("folder") +
          esc(dir) +
          `<small>${rows.length}</small>`,
        "folder",
        esc(dir),
      );
      if (shut) continue;
    }
    body += `<div class="${dir && !q ? "nested" : ""}">${rows.join("")}</div>`;
  }
  return count ? body : "<p>No matching files or lines.</p>";
}
function filesPanel(t) {
  const state = browseState(t);
  if (state.file) {
    const path = state.file,
      lines = item.files[path].split("\n");
    const range = item.investigation?.ranges.find((r) => r.name === path);
    const first = range?.first ?? 1;
    const source =
      range && cfg.source === item.investigation.revision
        ? `<a class="open-source" href="/source.html#${cfg.source}/file/${encodeURIComponent(range.path)}/${first}-${range.last}" target="_blank" rel="noopener">Open in source map ↗</a>`
        : "";
    if (!range && !lines.at(-1)) lines.pop();
    return `<div class="file-bar">${btn("tree", ico("back") + "Files")}<strong>${esc(path)}</strong><small>${item.readonly.includes(path) ? "Read only" : "Task copy"}</small></div>${source}<pre class="code-view">${lines.map((line, i) => `<span data-line="${i + first}" class="${i + 1 === state.line ? "focus-line" : ""}">${markMatch(line, state.query.trim().toLowerCase()) || " "}</span>`).join("\n")}</pre>`;
  }
  if (state.history) {
    return `<div class="file-bar">${btn("tree", ico("back") + "Files")}<strong>Git history</strong></div>
    <p>Latest commits on this task’s revision.</p><div class="git-list">${state.history.map((row) => `<details data-seq="git-${row.oid}"><summary><code>${shortID(row.oid)}</code> ${esc(row.title)}</summary><pre>${esc(row.oid + "\n\n" + row.paths.join("\n"))}</pre></details>`).join("")}</div>`;
  }
  return `<div class="file-bar"><input type="search" id="code-search" aria-label="Find a file or code" placeholder="Find a file or code…" maxlength="100" value="${esc(state.query)}">${t.base ? btn("commits", ico("commit") + "History") : ""}</div>
    <div id="file-rows">${fileRows()}</div>`;
}
function showFiles() {
  tab = "Files";
  document.body.classList.add("reading");
  detail();
  bookmark();
  $(".focus-line")?.scrollIntoView({ block: "nearest" });
}
document.addEventListener("input", (e) => {
  if (e.target.id === "code-search") {
    explorer.query = e.target.value;
    $("#file-rows").innerHTML = fileRows();
  }
});

function reviewCard(t, row, action) {
  const other = row.revision !== t.sourceRev;
  return `<div class="review-card">
    <div class="review-quote">${esc(row.text)}</div>
    <div class="review-tools">
      <a class="open-source" href="#task/${row.id}/activity" target="_blank" rel="noopener" title="Open task #${row.id} in a new tab">View task ↗</a>
      ${other ? "<strong>Different revision</strong>" : ""}
      ${action ? btn(action, action === "include-review" ? "Include" : "Remove", "", `${row.id}/${row.rev}`) : ""}
    </div>
  </div>`;
}
function handoffPanel(label) {
  return `<details class="handoff" data-seq="handoff"><summary>${label}</summary><div aria-live="polite"></div></details>`;
}
function handoffCard(data, action, t) {
  if (!data.text)
    return "<small>No other project history to include yet.</small>";
  const links = data.sources
    .filter((s) => Number.isSafeInteger(s.id) && s.id > 0)
    .map(
      (s) =>
        `<a class="open-source" href="#task/${s.id}/activity" target="_blank" rel="noopener">${esc(s.kind)} · #${s.id} ${esc(s.title)} ↗</a>`,
    );
  const sources = links.length
    ? `<div class="handoff-sources">${links.join("")}</div>`
    : "";
  const other =
    t && data.sources.some((s) => s.revision && s.revision !== t.sourceRev);
  return `<div class="review-card">
    <div class="review-quote">${esc(data.text)}</div>
    ${sources}
    <div class="review-tools">
      <small>${new TextEncoder().encode(data.text).length} bytes</small>
      ${other ? "<strong>Different revision</strong>" : ""}
      ${action ? btn(action, action === "include-handoff" ? "Include handoff" : "Remove handoff", "", esc(data.version)) : ""}
    </div>
  </div>`;
}
function bindHandoff(panel, project, t) {
  if (!panel) return;
  const target = panel.lastElementChild;
  let request = 0;
  panel.ontoggle = async () => {
    if (!panel.open) return;
    const tick = ++request;
    target.textContent = "Gathering project history…";
    try {
      const data = await api(
        t
          ? `handoff/${t.id}`
          : `handoff?project=${encodeURIComponent(project)}`,
      );
      if (tick !== request || !panel.isConnected) return;
      if (data.project !== project)
        throw Error("Project changed. Reopen the handoff.");
      const hint = t
        ? "Only the text below will be added. It uses one of two context slots."
        : "Local preview from saved work. Open a Ready task’s Context to share a handoff.";
      target.innerHTML =
        (data.text ? `<small>${hint}</small>` : "") +
        handoffCard(data, t && "include-handoff", t);
    } catch (e) {
      if (tick === request) target.textContent = e.message;
    }
  };
}
const slotsUsed = () =>
  (item?.references?.length || 0) +
  Number(!!item?.handoff) +
  Number(!!item?.projectMemory) +
  (item?.guides?.length || 0);

function projectMemory(t, preview = false) {
  const saved = item.projectMemory;
  const ready = !preview && t.stage === "Ready";
  if (saved)
    return `<section class="task-guides"><h3>Project memory</h3>
      <div class="guide saved"><p class="review-quote">${esc(saved.text)}</p>
      <div class="review-tools"><strong>${preview ? "Sending with this run" : "Saved with this task"}</strong>
      ${ready ? btn("remove-memory", "Remove", "", saved.version) : ""}</div></div></section>`;
  if (!ready || !cfg.memoryProjects?.includes(t.project) || slotsUsed() >= 2)
    return "";
  return `<details id="memory-picker" class="guide">
    <summary>Search project memory<small>Local search · One excerpt per task</small></summary>
    <form><input type="search" placeholder="Decision or topic" autocomplete="off" aria-label="Search project memory" required maxlength="160"><button>Search</button></form>
    <p>Only your search and the project key go to memory-mcp. Including an excerpt saves it with this task and sends it to the selected worker when you start.</p>
    <div role="status"></div><div class="review-results"></div></details>`;
}

function bindMemory(t) {
  const picker = $("#memory-picker");
  if (!picker) return;
  const input = picker.querySelector("input");
  const status = picker.querySelector('[role="status"]');
  const results = picker.querySelector(".review-results");
  let request = 0;
  input.oninput = () => {
    request++;
    results.replaceChildren();
    status.textContent = "";
  };
  picker.querySelector("form").onsubmit = async (e) => {
    e.preventDefault();
    const query = input.value.trim(),
      tick = ++request;
    status.textContent = "Searching locally…";
    results.replaceChildren();
    try {
      const hits = await api("memories", { id: t.id, rev: t.rev, query });
      if (tick !== request || !picker.isConnected) return;
      status.textContent = hits.length
        ? "Choose an excerpt"
        : "No matching project memories.";
      results.innerHTML = hits
        .map(
          (
            hit,
          ) => `<div class="guide"><p class="review-quote">${esc(hit.text)}</p>
        <div class="review-tools">${btn("include-memory", "Include excerpt", "", hit.version)}</div></div>`,
        )
        .join("");
    } catch (err) {
      if (tick === request) status.textContent = err.message;
    }
  };
}

function priorReviews(t, preview = false) {
  const rows = item?.references;
  if (!Array.isArray(rows)) return "";
  const ready = !preview && t.stage === "Ready";
  const saved = item.handoff;
  const count = rows.length + (saved ? 1 : 0);
  if (!ready && !count) return "";
  const selected = rows
    .map((row) => reviewCard(t, row, ready && "remove-review"))
    .join("");
  if (preview) {
    const other = rows.some((row) => row.revision !== t.sourceRev);
    const reviews = rows.length
      ? `<details class="review-preview"><summary>Sending ${rows.length} prior review excerpt${rows.length === 1 ? "" : "s"}${other ? " · Different revision" : ""}</summary>${selected}</details>`
      : "";
    if (!saved) return reviews;
    const changed = saved.sources.some(
      (s) => s.revision && s.revision !== t.sourceRev,
    );
    return (
      `<details class="handoff review-preview"><summary>Sending saved handoff${changed ? " · Different revision" : ""}</summary>${handoffCard(saved, null, t)}</details>` +
      reviews
    );
  }
  const find = ready && slotsUsed() < 2;
  if (!find && !count) return "";
  const handoff = saved
    ? `<div class="handoff"><strong>Saved handoff</strong><small>Snapshot · ${ready ? "Remove to refresh" : "Included in this task"}</small>${handoffCard(saved, ready && "remove-handoff", t)}</div>`
    : find
      ? handoffPanel("Preview project handoff")
      : "";
  return `<div class="history prior-head"><h3>${item.guides?.length || item.projectMemory ? "Context slots" : saved ? "Prior context" : "Prior reviews"} · ${slotsUsed()}${ready ? "/2" : ""}</h3>
    ${find ? btn("find-reviews", ico("search") + "Find reviews", "find") : ""}</div>
    ${handoff}${selected}${find ? '<div id="review-picker" hidden></div>' : ""}`;
}
function findReviews(t, button) {
  const picker = $("#review-picker");
  if (!picker.hidden) {
    picker.hidden = true;
    picker.replaceChildren();
    button.innerHTML = ico("search") + "Find reviews";
    return;
  }
  button.textContent = "Close search";
  picker.hidden = false;
  picker.innerHTML = `<small>Accepted reviews in ${esc(t.project)}. Only excerpts you include go to the worker.</small>
    <form><input type="search" autocomplete="off" maxlength="120" aria-label="Search accepted reviews" placeholder="Task, file or keyword"><button>Search</button></form>
    <div role="status"></div><div class="review-results"></div>`;
  const input = picker.querySelector("input");
  const status = picker.querySelector('[role="status"]');
  const results = picker.querySelector(".review-results");
  let request = 0;
  async function search() {
    const tick = ++request,
      query = input.value.trim();
    results.replaceChildren();
    status.textContent = "Finding reviews…";
    try {
      const rows = await api("reviews", { id: t.id, query });
      if (tick !== request || !results.isConnected) return;
      const matches = rows.filter(
        (r) =>
          !item.references.some((s) => s.id === r.id) &&
          !item.handoff?.sources.some((s) => s.id === r.id),
      );
      status.textContent = matches.length
        ? query
          ? "Matching reviews"
          : "Suggested for this task"
        : rows.length
          ? "These reviews are already included."
          : "No matching reviews.";
      results.innerHTML = matches
        .map((row) => reviewCard(t, row, "include-review"))
        .join("");
    } catch (e) {
      if (tick === request) status.textContent = e.message;
    }
  }
  picker.querySelector("form").onsubmit = (e) => {
    e.preventDefault();
    search();
  };
  input.focus();
  search();
}

function guideLines(row) {
  return row.line === row.end
    ? "Line " + esc(row.line)
    : `Lines ${esc(row.line)}–${esc(row.end)}`;
}
const canRate = (t, row) =>
  ["Review", "Done"].includes(t.stage) && typeof row.rating === "string";
function ratingButtons(row) {
  return `<div class="guide-rating" role="group" aria-label="Rate ${esc(row.id)}">
    ${["helpful", "not-useful"]
      .map((value) => {
        const active = row.rating === value;
        return `<button data-do="rate-guide" data-id="${esc(row.version)}" data-rating="${value}" aria-pressed="${active}">${active ? ico("check") : ""}${ratingLabel(value)}</button>`;
      })
      .join("")}
  </div>`;
}
function guideCard(row, action) {
  const rating = action === "rate-guide";
  const candidate = action === "include-guide";
  const note = candidate
    ? row.reasons.join(" · ")
    : action === "sending"
      ? "Sending this excerpt"
      : "Included in this task";
  const location =
    esc(row.path) + " · " + guideLines(row) + " · " + shortID(row.revision);
  const source = cfg.library
    ? `<a href="/library/#guide/${esc(row.revision)}/${esc(row.id)}/${esc(row.line)}-${esc(row.end)}" target="_blank" rel="noopener" title="Open passage in the skill library">${location} ↗</a>`
    : location;
  return `<details${rating ? " open" : ""} class="guide${candidate ? "" : " saved"}" data-seq="guide-${esc(row.version)}" data-skill="${esc(row.id)}" data-line="${esc(row.line)}">
    <summary><strong>${esc(row.id)}</strong><small>${esc(note)}</small></summary>
    <div class="review-quote">${esc(row.text)}</div>
    <div class="review-tools">
      <small>${source}</small>
      ${rating ? ratingButtons(row) : action && action !== "sending" ? btn(action, candidate ? "Include excerpt" : "Remove excerpt", "", esc(row.version)) : ""}
    </div>
  </details>`;
}
function skillPanel(t, sending = false) {
  const ready = !sending && t.stage === "Ready";
  const saved = item.guides || [];
  const find = ready && cfg.library && slotsUsed() < 2;
  if (!find && !saved.length) return "";
  const action = sending ? "sending" : ready && "remove-guide";
  const cards = saved
    .map((g) => guideCard(g, !sending && canRate(t, g) ? "rate-guide" : action))
    .join("");
  if (sending)
    return `<section class="task-guides"><h3>Skill excerpts</h3>${cards}</section>`;
  return `<section class="task-guides">
    <div class="history prior-head"><h3>Skill excerpts</h3>
      ${cfg.library ? '<a class="open-source" href="/library/" target="_blank" rel="noopener">Library ↗</a>' : ""}
    </div>
    ${saved.some((g) => canRate(t, g)) ? `<small>Private to this project. Ratings affect suggestions after approval. Select again to clear.</small>` : ""}
    ${cards}
    ${
      find
        ? `<div id="guide-picker">
      <small>Only excerpts you include go to the worker. ${2 - slotsUsed()} of 2 slots free.</small>
      <form><input type="search" aria-label="Find a skill or topic" placeholder="Skill or topic" maxlength="120" autocomplete="off"><button>Find skill</button></form>
      <div role="status"></div><div id="guide-results"></div>
    </div>`
        : ""
    }
  </section>`;
}
function bindGuides(t) {
  const picker = $("#guide-picker");
  if (!picker) return;
  const input = picker.querySelector("input");
  const status = picker.querySelector('[role="status"]');
  const results = $("#guide-results");
  let request = 0;
  async function search() {
    const tick = ++request,
      query = input.value.trim();
    results.replaceChildren();
    status.textContent = "Matching skills locally…";
    try {
      const rows = await api("guides", { id: t.id, rev: t.rev, query });
      if (tick !== request || !results.isConnected) return;
      status.textContent = rows.length
        ? query
          ? "Matching skills"
          : "Suggested for this task"
        : query
          ? "No matching skills."
          : "No suggestions. Try a skill name or topic.";
      results.innerHTML = rows
        .map((g) => guideCard(g, "include-guide"))
        .join("");
    } catch (e) {
      if (tick === request) status.textContent = e.message;
    }
  }
  picker.querySelector("form").onsubmit = (e) => {
    e.preventDefault();
    search();
  };
  input.oninput = () => {
    if (!input.value) search();
  };
  search();
}

function panel(t, timeline) {
  if (tab === "Files" && (t.base || item.investigation))
    return codeScope(t.sourceRev) + filesPanel(t);
  if (tab === "Changes") return changes(t);
  if (tab === "Activity") return activity(t, timeline);
  if (tab === "Files")
    return (
      item.events
        .filter((e) => e.kind === "evidence" && e.text.startsWith("---"))
        .map(
          (e) =>
            `<pre class="diff">${e.text
              .split("\n")
              .map(
                (l) =>
                  `<span class="${l.startsWith("+") ? "ins" : l.startsWith("-") ? "del" : ""}">${esc(l)}</span>`,
              )
              .join("\n")}</pre>`,
        )
        .join("") +
      Object.entries(item.files)
        .map(([p, s]) => `<h3>${esc(p)}</h3><pre>${esc(s)}</pre>`)
        .join("")
    );
  if (tab === "Context")
    return `${planSnapshot(item.plan)}${priorReviews(t)}${projectMemory(t)}${skillPanel(t)}${item.investigation || t.sourceRev ? "" : `<div class="memory-setting"><div><strong>Project memory</strong><div>${t.recall ? "Using simulated matches" : "Off"} · No live memory-mcp traffic</div></div>${t.stage === "Ready" ? btn("recall", t.recall ? "Exclude" : "Include matches") : ""}</div>`}<h3>Next model input · ${new TextEncoder().encode(item.context).length} bytes</h3><p>${item.investigation ? "The selected worker receives the saved question and excerpts, your direction and enabled skills." : rangeScope(item.scope) ? "File paths, requested excerpts, tool results and task context. Full history stays in Activity." : t.sourceRev ? "Selected files, checkpoint, recent activity and enabled skills. Full history stays in Activity." : "Recent work, older matches and enabled skills. Full history stays in Activity."}</p>${item.session?.turns ? "<p>Continuing the Codex session also uses earlier messages, including code, excerpts and tool output outside this preview.</p>" : ""}<pre>${esc(item.context)}</pre>`;
  return deliveryPanel(t);
}

function deliveryPanel(t) {
  const live =
    cfg.matrixProjects?.includes(t.project) &&
    Providers.expectedLive(cfg.providers, t);
  const policy = live
    ? "Only the project and reason go to Matrix when a worker needs you."
    : "New alerts for this assignment stay on the board.";
  const rows = item.previews.map(({ channel, data, delivery }) => {
    if (channel !== "Matrix")
      return `<section class="event"><strong>${esc(channel)} · Preview only</strong><pre>${esc(data)}</pre></section>`;
    const alert = JSON.parse(data);
    const [kind, label] = {
      queued: ["report", "Queued"],
      retrying: ["blocked", "Retry pending"],
      sent: ["checks", "Sent to Matrix"],
    }[delivery] || ["", "Preview only"];
    return `<section class="event ${kind}"><strong>${label}</strong><div class="prose">${esc(alert.Project)} · ${esc(alert.Reason)}</div></section>`;
  });
  const devices = cfg.matrixProjects?.length
    ? btn("matrix", "Matrix devices")
    : "";
  return `<h3>Matrix alerts</h3><p>${policy}</p>${devices}<h3>Recent activity</h3>${rows.join("") || "<p>No alerts or memory previews yet.</p>"}`;
}

function deviceRow(d) {
  const state = {
    approved: "Approved",
    new: "New",
    changed: "Key changed",
    removed: "Removed",
  }[d.state];
  const status =
    d.state === "removed" ? "" : d.ready ? "Session ready" : "Awaiting session";
  return `<section>
    <div><strong><bdi>${esc(d.name || "Unnamed device")}</bdi></strong>
      <span class="${d.state === "approved" ? "recurring" : "removed"}">${state}</span></div>
    <code dir="ltr">${esc(d.id)}</code>
    ${status ? `<small>${status}${d.optional ? " · Optional" : ""}</small>` : ""}
    <details ${d.state === "approved" ? "" : "open"}><summary>Ed25519 fingerprint</summary>
      <code dir="ltr">${esc(d.key)}</code></details>
  </section>`;
}

function matrixDevices() {
  // Keep device names, keys and approvals out of task state and the shared form.
  const dialog = document.createElement("dialog");
  dialog.id = "matrix-devices";
  dialog.setAttribute("aria-labelledby", "devices-title");
  dialog.innerHTML = `<h2 id="devices-title">Matrix devices</h2>
    <p role="status"></p><div class="device-list"></div>
    <label class="check" hidden><input type="checkbox" autocomplete="off">I checked these changes in Matrix.</label>
    <div class="buttons"><button>Close</button><button disabled>Checking…</button></div>`;
  const status = dialog.querySelector("p"),
    list = dialog.querySelector(".device-list"),
    check = dialog.querySelector("input"),
    [close, action] = dialog.querySelectorAll("button");
  document.body.append(dialog);
  close.onclick = () => dialog.close();
  let previous,
    busy = false;
  const timer = setInterval(() => {
    if (dialog.open && !document.hidden && !check.checked && previous)
      load(null, true);
  }, 30000);
  dialog.onclose = () => {
    clearInterval(timer);
    dialog.remove();
  };
  dialog.showModal();
  check.onchange = () => (action.disabled = !check.checked);
  async function load(version, quiet = false) {
    if (busy || (version && !check.checked)) return;
    busy = true;
    check.disabled = true;
    if (!quiet) {
      action.disabled = true;
      check.checked = false;
      check.parentElement.hidden = true;
      action.textContent = version ? "Approving…" : "Checking…";
      status.textContent = version
        ? "Confirming device changes…"
        : "Checking Matrix…";
      action.onclick = () => load();
    }
    try {
      const review = await api(
        version ? "matrix/approve" : "matrix/devices",
        version ? { version } : {},
      );
      if (!dialog.open) return;
      const changed = (d) => d.state === "new" || d.state === "changed";
      const pending = review.devices.some(changed);
      const rows = review.devices.sort((a, b) => changed(b) - changed(a));
      const snapshot = JSON.stringify([review.version, rows]);
      if (quiet && snapshot === previous) return;
      previous = snapshot;
      const offset = list.scrollTop;
      const expanded = new Set(
        Array.from(
          list.querySelectorAll("details[open]"),
          (el) => el.parentElement.querySelector("code").textContent,
        ),
      );
      list.innerHTML = rows.map(deviceRow).join("");
      for (const row of list.children) {
        if (expanded.has(row.querySelector("code").textContent))
          row.querySelector("details").open = true;
      }
      list.scrollTop = pending ? 0 : offset;
      status.textContent = pending
        ? "Alerts paused for all projects. Compare IDs and fingerprints with your Matrix sessions."
        : "Active devices approved. Refreshes every 30 seconds.";
      status.textContent += " Signed-out devices are removed automatically.";
      if (!pending && rows.some((d) => d.optional))
        status.textContent += " Optional devices can join later.";
      check.parentElement.hidden = !pending;
      action.textContent = pending ? "Approve changes" : "Refresh devices";
      action.classList.toggle("primary", pending);
      action.disabled = pending;
      action.onclick = pending ? () => load(review.version) : () => load();
    } catch {
      if (!dialog.open) return;
      previous = null;
      check.parentElement.hidden = true;
      action.onclick = () => load();
      list.replaceChildren();
      status.textContent = version
        ? "Approval unconfirmed. Review the latest devices before trying again."
        : "Couldn’t check Matrix devices. Try again when the sender is available.";
      action.classList.remove("primary");
      action.textContent = "Review again";
      action.disabled = false;
    } finally {
      busy = false;
      check.disabled = false;
    }
  }
  load();
}

const turnCount = (s) => `${Number(s.turns)} turn${s.turns === 1 ? "" : "s"}`;
function sessionFact(s) {
  if (!s) return "";
  const state =
    s.mode === "starting"
      ? "Saving first turn"
      : s.mode === "fork"
        ? `Fork pending · ${turnCount(s)}`
        : `${turnCount(s)} saved`;
  return `<span class="session-state" title="${esc(s.model)}">Codex · ${state}</span>`;
}
function renderDetail() {
  if (mode === "Learning") {
    learning();
    return;
  }
  const t = current();
  if (!t) {
    $("#detail").innerHTML =
      '<p class="empty">Choose a task to inspect its work.</p>';
    return;
  }
  const stage = displayStage(t);
  $("#detail").dataset.engine = surface ? "blood" : "browser";
  const timeline =
    tab === "Activity" || stage === "Working" ? activityView(t) : null;
  const footer = {
    Ready: () =>
      btn("assign", "Assign") +
      btn("start", ico("bolt") + "Start worker", "primary"),
    Review: () =>
      btn("revise", "Request changes") +
      btn("accept", ico("check") + "Accept review", "primary"),
    Blocked: () => btn("revise", "Return to Ready", "primary"),
    Paused: () => {
      if (t.pendingScope)
        return tab === "Activity"
          ? ""
          : btn("tab", "Review scope", "primary", "Activity");
      return (
        btn("revise", "Return to Ready") +
        btn("resume", ico("bolt") + "Resume worker", "primary")
      );
    },
    Working: () => btn("stop", "Stop worker"),
    Done: () => btn("fork", "Follow up", "primary"),
  }[stage]();
  const canGuide = stage === "Working" || stage === "Paused";
  const options = canGuide
    ? ["guide", "note", "checkpoint"]
    : ["note", "checkpoint", "learn"];
  $("#detail").innerHTML =
    `<div class="bar">${back()}<span class="meta"><span class="crumb">${project(t.project)}</span><span>/</span>${ref(t)}</span>
 <div class="controls">${btn("priority", ico("star") + (t.priority ? "Pinned" : "Pin"), t.priority ? "active" : "")}${t.stage !== "Working" && !t.pendingScope ? btn("fork", ico("fork") + "Fork") : ""}</div></div>
 <div class="intro"><h2>${esc(t.title)}</h2>
 <div class="facts"><span class="tag ${stage}"><i></i>${t.pendingScope ? "Scope review" : stage}</span><span title="${esc(t.model)}">${ico("bolt")}${esc(Providers.name(t))} · ${Providers.route(cfg.providers, t)}</span>${sessionFact(item.session)}<span>${esc(Providers.summary(cfg.providers, t))}</span></div>
 <div class="tabs">${taskTabs(t)
   .map((n) => btn("tab", n, n === tab ? "active" : "", n))
   .join("")}</div></div>
 <article>${panel(t, timeline)}</article>
 <footer><form id="note"><select aria-label="Note type">${options.map((k) => `<option value="${k}">${k === "learn" ? "Skill" : k[0].toUpperCase() + k.slice(1)}</option>`).join("")}</select>
 <input aria-label="Task note" placeholder="${canGuide ? "Guide the next step…" : "Add a note or decision…"}" maxlength="1800"><button aria-label="Add note" class="icon">${ico("send")}</button></form>
 <div class="buttons"${footer ? "" : " hidden"}>${stage === "Working" ? `<small class="calls" role="status">${timeline.testing ? "Running checks…" : callCount(t)}</small>` : `<small>${stage === "Review" ? "No merge or deployment" : "Revision " + t.rev}</small>`}${footer}</div></footer>`;
  bindHandoff($("article details.handoff"), t.project, t);
  bindGuides(t);
  bindMemory(t);
  const note = $("#note input"),
    choice = $("#note select"),
    draft = drafts.get(t.id);
  if (draft) {
    note.value = draft.text;
    if (options.includes(draft.type)) choice.value = draft.type;
  }
  note.oninput = choice.onchange = () =>
    drafts.set(t.id, { text: note.value, type: choice.value });
  $("#note button").disabled = sending.has(t.id);
  $("#note").onsubmit = async (e) => {
    e.preventDefault();
    if (!note.value.trim() || sending.has(t.id)) return;
    sending.add(t.id);
    $("#note button").disabled = true;
    const sent = drafts.get(t.id),
      request = seq;
    try {
      await api("action", {
        op: choice.value,
        id: t.id,
        rev: t.rev,
        text: note.value,
      });
      if (drafts.get(t.id) === sent) {
        drafts.delete(t.id);
        // A poll can replace the form before the write returns.
        if (current()?.id === t.id) $("#note input").value = "";
      }
      if (request === seq && current()?.id === t.id)
        await refresh(t.id, { soft: true });
    } catch (e) {
      say(e.message);
    } finally {
      sending.delete(t.id);
      if (current()?.id === t.id) $("#note button").disabled = false;
    }
  };
}
// Keep reading state only for the current task. Identify a tool by the
// evidence event so a split page can acquire its summary without closing.
let readingTask, readingTab, readingTip;
const positions = new Map();
function rememberPosition(article) {
  const { top, bottom } = article.getBoundingClientRect();
  const row =
    article.scrollTop > 0 &&
    [...article.querySelectorAll("[data-event]")].find((el) => {
      const rect = el.getBoundingClientRect();
      return rect.bottom > top && rect.top < bottom;
    });
  const folds = new Map();
  for (const el of article.querySelectorAll("details[data-seq]")) {
    const pre = el.open && el.querySelector("pre");
    folds.set(el.dataset.seq, {
      open: el.open,
      left: pre?.scrollLeft,
      top: pre?.scrollTop,
    });
  }
  return {
    folds,
    scroll: article.scrollTop,
    event: row?.dataset?.event,
    offset: row ? row.getBoundingClientRect().top - top : 0,
  };
}
function restorePosition(article, state) {
  if (!article || !state) return;
  for (const el of article.querySelectorAll("details[data-seq]")) {
    const saved = state.folds.get(el.dataset.seq);
    if (!saved) continue;
    el.open = saved.open;
    const pre = el.open && el.querySelector("pre");
    if (pre) {
      pre.scrollTop = saved.top || 0;
      pre.scrollLeft = saved.left || 0;
    }
  }
  const row =
    state.event && article.querySelector(`[data-event="${state.event}"]`);
  article.scrollTop = row
    ? row.getBoundingClientRect().top -
      article.getBoundingClientRect().top -
      state.offset
    : state.scroll;
}

function detail({ live = false, reset = false } = {}) {
  const id = current()?.id;
  const old = $("#detail article");
  if (!id || readingTask !== id || reset) positions.clear();
  else if (old && (live || readingTab !== tab || tab === "Activity"))
    positions.set(readingTab, rememberPosition(old));
  const tip = current()?.commit || current()?.base;
  if (readingTip !== tip) positions.delete("Changes");
  readingTip = tip;
  const focus =
    live &&
    ["#note input", "#note select", "#code-search", "#case-picker"].find(
      (s) => document.activeElement === $(s),
    );
  const summary =
    live &&
    document.activeElement?.closest("#detail summary")?.parentElement.dataset
      .seq;
  const { selectionStart, selectionEnd, selectionDirection } =
    document.activeElement;
  readingTask = id;
  readingTab = tab;
  renderDetail();
  restorePosition($("#detail article"), positions.get(tab));
  positions.delete(tab);
  if (focus && $(focus)) {
    $(focus).focus({ preventScroll: true });
    if (selectionStart != null)
      $(focus).setSelectionRange(
        selectionStart,
        selectionEnd,
        selectionDirection,
      );
  } else if (summary) {
    const fold = [
      ...document.querySelectorAll("#detail details[data-seq]"),
    ].find((d) => d.dataset.seq === summary);
    fold?.querySelector("summary")?.focus({ preventScroll: true });
  }
}

// A page is ordered by global sequence, with gaps between tasks. Only
// extend the new head where it overlaps. A disjoint head still has More.
function retainHistory(next) {
  if (!next?.more || next.task.id !== current()?.id || !next.events.length)
    return;
  const overlap = item.events.findIndex(
    (row) => row.seq === next.events[0].seq,
  );
  if (overlap > 0) {
    next.events = item.events.slice(0, overlap).concat(next.events);
    next.more = item.more;
  }
}

function mayRefresh() {
  return (
    !document.hidden &&
    !$("dialog[open]") &&
    mode !== "Learning" &&
    !window.getSelection()?.toString()
  );
}

// Bookmarks contain only a task number and view. Opening one cannot run an action.
const taskTabs = (t) => [
  "Activity",
  ...(t.base ? ["Changes"] : []),
  "Files",
  "Context",
  "Delivery",
];
function bookmark() {
  const active = current() && document.body.classList.contains("reading");
  const hash = active ? `#task/${current().id}/${tab.toLowerCase()}` : "";
  if (location.hash !== hash)
    history.replaceState(null, "", location.pathname + hash);
}
function openLink() {
  const match = /^#task\/([1-9]\d*)\/([a-z]+)$/.exec(location.hash);
  refresh(match ? Number(match[1]) : 0, { linked: match?.[2] }).catch((e) =>
    say(e.message),
  );
}
// A selection can take several requests. Keep the old controls out of
// reach until the selected task is ready, and let navigation outrank polls.
let loading = 0;
async function refresh(id, options = {}) {
  if (options.soft && loading) return;
  const tick = ++seq;
  if (options.soft) return renderBoard(tick, id, options);
  const panel = $("#detail");
  loading = tick;
  panel.inert = true;
  panel.setAttribute("aria-busy", "true");
  try {
    await renderBoard(tick, id, options);
  } finally {
    if (loading === tick) {
      panel.inert = false;
      panel.removeAttribute("aria-busy");
      loading = 0;
    }
  }
}
async function renderBoard(tick, id, { soft, linked, reveal }) {
  const [board, settings, page] = await Promise.all([
    api("board"),
    api("settings"),
    soft && id ? api("task/" + id) : null,
  ]);
  if (tick !== seq || (soft && !mayRefresh())) return;
  const skillsChanged =
    JSON.stringify(cfg.skills) !== JSON.stringify(settings.skills);
  tasks = board;
  const sourceChanged = cfg.source !== settings.source;
  const deliveryChanged =
    JSON.stringify(cfg.matrixProjects) !==
      JSON.stringify(settings.matrixProjects) ||
    (current() &&
      Providers.expectedLive(cfg.providers, current()) !==
        Providers.expectedLive(settings.providers, current()));
  const previousRequest = current()?.pendingScope;
  cfg = settings;
  if (linked) {
    const target = tasks.find((t) => t.id === id);
    mode = target?.stage === "Done" ? "Completed" : "Board";
    filter = "";
    resetFilters();
    tab =
      (target && taskTabs(target).find((v) => v.toLowerCase() === linked)) ||
      "Activity";
    reveal = !!target;
    if (!target) {
      id = 0;
      say("That task isn't on this board.");
    }
  }
  const view = boardView();
  const filters = [stagePicker.value, search.value];
  const updateList = () =>
    list(
      stagePicker.value === filters[0] && search.value === filters[1]
        ? view
        : boardView(),
    );
  nav(view);
  if (mode === "Learning") {
    item =
      !id && lessons.compare
        ? { pair: cfg.related.pairs[0] }
        : { skill: id || cfg.skills[0]?.id };
  } else {
    id = id || tasks[view.groups.find((g) => g.rows.length)?.rows[0]]?.id;
    const next = page || (id ? await api("task/" + id) : null);
    if (tick !== seq || (soft && !mayRefresh())) return;
    if (
      soft &&
      !skillsChanged &&
      !sourceChanged &&
      !deliveryChanged &&
      JSON.stringify(next?.previews) === JSON.stringify(item?.previews) &&
      next?.task.id === current()?.id &&
      next?.task.rev === current()?.rev &&
      next?.scopeRequest?.version === item?.scopeRequest?.version &&
      next?.events.at(-1)?.seq === item?.events.at(-1)?.seq &&
      JSON.stringify(next?.session) === JSON.stringify(item?.session) &&
      JSON.stringify(next?.guides) === JSON.stringify(item?.guides) &&
      next?.context === item?.context
    ) {
      updateList();
      return;
    }
    retainHistory(next);
    item = next;
  }
  if (reveal !== undefined) document.body.classList.toggle("reading", reveal);
  updateList();
  detail({ live: soft, reset: current()?.pendingScope !== previousRequest });
  bookmark();
}
function sourceLabel(rev) {
  return `Source <code title="${esc(rev)}">${shortID(rev)}</code>`;
}
function docsNote(rev) {
  return `<p>${sourceLabel(rev)} · <code>README.md</code> and <code>peek/README.md</code>. Relay checks Markdown without running project code. The original checkout stays unchanged.</p>`;
}
const fileScope = (scope) => scope && /^(files|ranges)-/.test(scope.id);
const rangeScope = (scope) =>
  scope?.id === "context" || /^(ranges|expanded)-/.test(scope?.id);
function scopeReview(t) {
  const request = item.scopeRequest;
  if (request?.version !== t.pendingScope)
    return '<p role="alert">Scope request unavailable. Reload this task before deciding.</p>';
  const { paths, reason, scope, totalBytes } = request;
  const kept = scope.files.filter(
    (path) => !paths.some((p) => p.path === path),
  );
  return `<section class="scope-review review-card" aria-label="Edit scope request">
    <div class="line"><strong>Expand edit scope?</strong><small>${sourceLabel(t.sourceRev)}</small></div>
    <div class="prose">${esc(reason)}</div>
    <div class="scope-targets">
      ${paths.map(({ path, bytes }) => `<div>${ico("plus")}<code>${esc(path)}</code><small>${esc(bytes)} B</small></div>`).join("")}
    </div>
    <div class="scope-files">Current scope ${kept.map((path) => `<code>${esc(path)}</code>`).join("")}</div>
    <div class="scope-checks">
      <strong>After approval · ${scope.files.length} files · ${esc(totalBytes)} bytes</strong>
      <div>${esc(scope.checks)}${fileScope(scope) ? ". No build or test run." : ""}</div>
    </div>
    <div>Approval adds the requested files to this task copy. Decline keeps the current scope. Both return the task to Ready. Start the worker separately.</div>
    <div class="buttons">${btn("deny-scope", "Decline")}${btn("approve-scope", ico("check") + "Approve scope", "primary")}</div>
  </section>`;
}
function repositoryAccess(scope, choosing) {
  const repo = scope?.repository;
  if (!repo) return "";
  const count = repo.files.length;
  return `<div class="repository-access">
    ${choosing ? `<label class="check"><input type="checkbox" name="repository" value="${esc(repo.version)}"> Allow read-only repository access</label>` : "<strong>Read-only repository access</strong>"}
    <details data-seq="repository-files">
      <summary>${count} ${count === 1 ? "file" : "files"} · ${Math.ceil(repo.bytes / 1024)} KiB</summary>
      <div>${repo.files.map((path) => `<code>${esc(path)}</code>`).join("")}</div>
    </details>
    <div>${choosing ? "If enabled, the" : "The"} worker can list and search these files after you confirm the run. Paths and requested excerpts go to the selected provider. Forks keep this access.</div>
    ${rangeScope(scope) || fileScope(scope) || ["markdown", "navigation"].includes(scope.id) ? "<div>After reading a file, the worker can request edit access. Adding files to the task copy requires separate approval.</div>" : ""}
    ${rangeScope(scope) ? "" : "<div>To leave room for results, editable files and paths can total 11,000 UTF-8 bytes.</div>"}
  </div>`;
}
function scopeInfo(scope, choosing = false) {
  const files = scope.files
    .map((path) => `<code>${esc(path)}</code>`)
    .join(" ");
  const staticOnly = fileScope(scope);
  const disclosure = rangeScope(scope)
    ? `The model receives file paths, requested excerpts and tool results alongside task context. Each prompt fits 20,000 bytes. ${scope.repository ? "" : "Other project files stay local."}`
    : scope.repository
      ? "The model receives the editable files and task context."
      : `The model sees only ${scope.files.length === 1 ? "this file" : "these files"} and task context. Other project files stay local.`;
  const verification = staticOnly
    ? "Relay skips builds and test runs."
    : "Relay runs the build and checks in isolation.";
  return `<div class="scope-info">
    <div class="scope-files">Editable ${files}</div>
    <div>${staticOnly ? "" : "Checks · "}${esc(scope.checks)}</div>
    ${rangeScope(scope) ? "<div>Editable files and paths share a 128 KiB limit. The worker can change only exact text on lines it read in full during this run.</div>" : ""}
    <div>${disclosure} ${verification}</div>
    ${repositoryAccess(scope, choosing)}
  </div>`;
}
function scopeNote(rev, scope, choosing = false) {
  return `<div class="scope-title"><strong>${esc(scope.label)}</strong><span>${sourceLabel(rev)}</span></div>${scopeInfo(scope, choosing)}`;
}
function codeScope(rev) {
  if (!item.scope) return "";
  const title = rev ? sourceLabel(rev) : "Edit scope";
  return `<details class="code-scope" data-seq="code-scope"><summary>${title} · ${esc(item.scope.label)}</summary>${scopeInfo(item.scope)}</details>`;
}
const projectPlan = (project) => cfg.plans?.find((p) => p.project === project);
const progress = (m) =>
  `${m.done}/${m.total} ${m.total === 1 ? "review" : "reviews"} accepted`;
function planButton({ current }) {
  return btn(
    "plan",
    `<span>Project plan</span>${
      current
        ? `<small>${current.done}/${current.total} accepted</small><span title="${esc(current.title)}">${esc(current.title)}</span>`
        : ico("board")
    }`,
    "plan-button",
  );
}
function planSnapshot(plan, preview = false) {
  if (!plan) return "";
  const title = preview ? plan.current?.title : plan.title;
  if (!plan.brief && !title) return "";
  return `${preview ? '<label class="check"><input type="checkbox" name="plan"> Include project plan</label>' : ""}
  <details class="plan-snapshot" data-seq="plan"><summary>${preview ? "Preview plan" : "Project plan"} · Revision ${esc(plan.rev)}</summary>
    ${plan.brief ? `<div>Brief</div><div class="plan-text">${esc(plan.brief)}</div>` : ""}
    ${title ? `<div>Milestone</div><div class="plan-text">${esc(title)}</div>` : ""}
  </details>`;
}
function milestonePanel(m, label = m.title) {
  return `<details class="milestone" data-milestone="${m.id}" data-seq="milestone-${m.id}">
    <summary>${esc(label)} <small>${progress(m)}</small></summary>
    <div aria-live="polite"></div></details>`;
}
function milestoneTasks({ counts, tasks, omitted }) {
  if (!tasks.length) return "No tasks attached.";
  const status = stages
    .filter((stage) => counts[stage])
    .map(
      (stage) =>
        `${counts[stage]} ${stage === "Review" ? "in review" : stage.toLowerCase()}`,
    )
    .join(" · ");
  const rows = tasks.map((t) => {
    const view = t.checks ? "changes" : "activity";
    const checks = t.checks ? ` · ${t.passed}/${t.checks} checks passed` : "";
    return `<a href="#task/${t.id}/${view}" target="_blank" rel="noopener" title="Open task in a new tab">
      <span class="worker"><i class="${esc(t.stage)}"></i>${esc(t.stage)}${t.priority ? ico("star") : ""}${checks}</span>
      <strong>${esc(t.title)} ↗</strong>
      ${t.files.length ? `<small>${esc(t.files.join(" · "))}</small>` : ""}
    </a>`;
  });
  return `<small>${status}</small>${rows.join("")}${omitted ? `<small>Showing ${tasks.length} of ${tasks.length + omitted} tasks</small>` : ""}`;
}
function editPlan(plan) {
  const { project, rev, brief, current, history } = plan;
  const fields = $("#fields"),
    save = $("#submit");
  const title = current?.title ?? "";
  fields.innerHTML = `<h2>Project plan</h2><small class="plan-hint">${esc(project)} · New tasks include this plan only when you choose it.</small>
    <label class="plan-field"><span>Project brief<small></small></span><textarea rows="4" name="brief"></textarea></label>
    <label class="plan-field"><span>Current milestone<small></small></span><input type="text" name="title"></label>
    ${current ? `<div class="milestone-actions">${milestonePanel(current, "Summary")}<button type="button" id="close-milestone">Close milestone…</button></div>` : ""}
    ${
      history.length
        ? `<details class="past-plans" data-seq="past"><summary>Past milestones · ${history.length}</summary>
      ${history.map((m) => milestonePanel(m)).join("")}</details>`
        : ""
    }
    ${handoffPanel("Project handoff")}
    <div role="alert" class="plan-error"></div>`;
  bindHandoff(fields.querySelector("details.handoff"), project);
  for (const panel of fields.querySelectorAll(".milestone")) {
    let request = 0;
    panel.ontoggle = async () => {
      if (!panel.open) return;
      const target = panel.lastElementChild;
      const tick = ++request;
      target.textContent = "Loading tasks…";
      try {
        const result = await api(
          `milestone/${panel.dataset.milestone}?project=${encodeURIComponent(project)}`,
        );
        if (tick !== request) return;
        panel.querySelector("summary small").textContent = progress(result);
        target.innerHTML = milestoneTasks(result);
      } catch (e) {
        if (tick === request) target.textContent = e.message;
      }
    };
  }
  const description = $('#fields [name="brief"]');
  const milestone = $('#fields [name="title"]');
  const close = $("#close-milestone");
  description.value = brief;
  milestone.value = title;
  save.textContent = "Save plan";
  function withinLimit(input, limit) {
    const bytes = new TextEncoder().encode(input.value).length;
    const counter = input.closest("label").querySelector("small");
    counter.textContent = `${bytes}/${limit} bytes`;
    counter.classList.toggle("removed", bytes > limit);
    return bytes <= limit;
  }
  function validate() {
    const validBrief = withinLimit(description, 480);
    const validTitle = withinLimit(milestone, 160);
    const changed = description.value !== brief || milestone.value !== title;
    save.disabled =
      !changed ||
      !validBrief ||
      !validTitle ||
      (current && !milestone.value.trim());
    if (close) {
      close.disabled = changed;
      close.textContent = changed ? "Save before closing" : "Close milestone…";
    }
  }
  description.oninput = milestone.oninput = validate;
  validate();
  async function update(op, values) {
    try {
      const saved = await api("action", { op, project, rev, ...values });
      cfg.plans = [...cfg.plans.filter((p) => p.project !== project), saved];
      list();
      say(op === "plan" ? "Plan saved" : "Milestone closed");
    } catch (e) {
      $("#fields .plan-error").textContent = e.message;
      return "keep";
    }
  }
  submit = (values) => update("plan", values);
  if (close)
    close.onclick = () => {
      fields.innerHTML = `<h2>Close milestone?</h2><p class="plan-text">${esc(title)}</p>
      <small>${progress(current)}</small>
      <p>This moves the milestone into history. The project brief and all tasks stay unchanged.</p>
      <div role="alert" class="plan-error"></div>`;
      save.textContent = "Confirm close";
      save.disabled = false;
      submit = () => update("close-milestone");
    };
  $("#dialog").showModal();
}
function projectPicker(sources) {
  const project = $('#fields select[name="project"]');
  const note = $("#project-source");
  project.onchange = () => {
    const source = sources.get(project.value);
    if (!source) {
      note.innerHTML = "";
      return;
    }
    const { revision, scopes, plan } = source;
    if (!scopes) {
      note.innerHTML = docsNote(revision);
      return;
    }
    if (scopes.length === 1) {
      note.innerHTML =
        scopeNote(revision, scopes[0], true) + planSnapshot(plan, true);
      return;
    }
    note.innerHTML = `<label>Edit scope<select name="scope" required>${scopes.map((s) => `<option value="${esc(s.id)}">${esc(s.label)}</option>`).join("")}</select></label>
      <div class="scope-title"><span>${sourceLabel(revision)}</span></div><div id="scope-preview"></div>${planSnapshot(plan, true)}`;
    const picker = $('#fields select[name="scope"]');
    picker.onchange = () => {
      $("#scope-preview").innerHTML = scopeInfo(
        scopes.find((s) => s.id === picker.value),
        true,
      );
    };
    picker.onchange();
  };
  project.onchange();
}
function startNote(t) {
  if (item?.scope) return scopeNote(t.sourceRev, item.scope);
  if (t?.sourceRev) return docsNote(t.sourceRev);
  if (!t?.base) return "";
  const check = ["Folio", "Parcel"].includes(t.project)
    ? "Relay will compile Blood and run the program in isolated environments without external network access. It will compare results with"
    : "Relay will check the timer presets against";
  return `<p>${check} <code>${shortID(t.base)}</code>. Passing edits create a local review commit as Relay Lab. The main branch stays unchanged.</p>`;
}
function savedProgress(t) {
  return `<section class="saved-progress review-card">
    <div class="line"><strong>Saved progress</strong><small>${callCount(t)}</small></div>
    <div class="prose">${esc(t.progress)}</div>
  </section>`;
}
const sameCodexModel = (t, s) => t?.worker === "openai" && t.model === s.model;
function forkSession(t, s) {
  if (s?.mode !== "saved" || !sameCodexModel(t, s)) return "";
  return `<label class="check"><input type="checkbox" name="inheritSession" aria-describedby="fork-hint">Fork Codex history · ${turnCount(s)}</label>
    <div class="run-hint" id="fork-hint">Pin the latest saved turn. Codex copies the conversation only when you start the new task with this history.</div>`;
}
function runSession(t, catalog, s) {
  const live = t.worker === "openai" && Providers.expectedLive(catalog, t);
  if (!s)
    return live
      ? `<label class="check"><input type="checkbox" name="session" value="save" aria-describedby="session-hint">Keep a Codex session</label>
        <div class="run-hint" id="session-hint">Save prompts and replies, including code and tool output, in Relay’s Codex account for later runs and forks.</div>`
      : "";
  const detach =
    "Detaching uses only Relay’s task context and leaves the original in Codex.";
  if (!live || !sameCodexModel(t, s))
    return `<label class="check"><input type="checkbox" name="session" value="temporary" required aria-describedby="session-hint">Detach the Codex session</label>
      <div class="run-hint" id="session-hint">Continuing requires a live ${esc(s.model)} assignment. ${detach}</div>`;
  return `<label class="session-choice">Codex session
    <select name="session" aria-describedby="session-hint">
      <option value="continue">${s.mode === "fork" ? "Fork" : "Continue"} · ${turnCount(s)}</option>
      <option value="temporary">Detach session</option>
    </select></label>
    <div class="run-hint" id="session-hint">OpenAI can reuse earlier prompts, code, excerpts and tool output. ${detach}</div>`;
}
function runForm(t, catalog, resume) {
  const canRepair =
    item.scope ||
    (["Folio", "Parcel"].includes(t.project) && t.worker === "strata");
  const access = item.scope
    ? "Task context includes enabled project skills."
    : "The worker can inspect this snapshot, the context shown in the task and enabled project skills.";
  const review = item.investigation
    ? `<p>Review the saved question and cited lines from <code>${shortID(item.investigation.revision)}</code> with the context shown in this task. The worker has read-only access to those excerpts and no checkout access.</p>`
    : `${startNote(t)}${priorReviews(t, true)}<p>${access}</p>`;
  let permissions = "";
  if (!item.investigation) {
    if (resume && !t.edit) permissions = "<p>This run stays read only.</p>";
    else {
      permissions = `<label class="check"><input type="checkbox" name="edit" ${resume ? "required" : ""}> ${resume ? "Confirm continued edits" : "Allow edits"} in this task copy</label>`;
      if (canRepair)
        permissions +=
          '<label class="check"><input type="checkbox" name="repair" disabled> Allow one repair for a text mismatch or failed checks</label>';
    }
  }
  return [
    resume ? "Resume worker" : "Start worker",
    resume ? "Resume" : "Start",
    `<div class="assignment">${esc(Providers.summary(catalog, t))}</div><div class="provider-info"></div>
    ${runSession(t, catalog, item.session)}
    ${resume && t.progress ? savedProgress(t) : ""}
    ${projectMemory(t, true)}${skillPanel(t, true)}${review}
    <label class="call-limit">Model call limit
      <select name="budget">${[6, 12, 24].map((n) => `<option value="${n}">${n} calls</option>`).join("")}</select>
    </label>
    <div class="run-hint">Relay saves progress automatically. Each resume starts a fresh allowance.${resume && t.edit && rangeScope(item.scope) ? " The worker must reread the lines before editing." : ""}</div>
    ${permissions}`,
  ];
}
let submit;
function form(op) {
  const t = current();
  const catalog = cfg.providers;
  const sources = new Map();
  if (op === "add") {
    for (const source of cfg.registered)
      sources.set(source.project, {
        ...source,
        plan: projectPlan(source.project),
      });
    if (cfg.docs) sources.set("Relay docs", { revision: cfg.docs });
  }
  // Bind confirmation to the scope shown when this dialog opened.
  const launching = op === "start" || op === "resume";
  const withMemory = launching && !!item?.projectMemory;
  const expectedScope = launching ? item?.scope?.id : undefined;
  const expectedRepository = launching
    ? item?.scope?.repository?.version
    : undefined;
  const forms = {
    add: [
      "New task",
      "Create task",
      `<label>Project<select name="project">${cfg.projects.map((p) => `<option ${p === filter ? "selected" : ""}>${esc(p)}</option>`).join("")}</select></label><div id="project-source" aria-live="polite"></div><p class="assignment">Ready · ${esc(Providers.summary(catalog, catalog.default))}. You can change the model before starting.</p>`,
      "Task title",
    ],
    fork: [
      "Fork into a new task",
      "Create fork",
      (t?.commit
        ? `<p>Start from commit <code>${shortID(t.commit)}</code> with the saved activity. The new task starts in Ready.</p>`
        : "<p>Copy files and the saved activity up to this revision. The new task starts in Ready.</p>") +
        (rangeScope(item?.scope)
          ? scopeNote(t.sourceRev, item.scope)
          : repositoryAccess(item?.scope)) +
        forkSession(t, item?.session),
      "Follow-up task",
    ],
    assign: [
      "Assign a model",
      "Assign",
      '<div class="provider-picker"></div>' +
        (item?.scope ? scopeNote(t.sourceRev, item.scope) : ""),
    ],
    accept: [
      "Accept review",
      "Mark done",
      t?.commit
        ? `<p>Mark commit <code>${shortID(t.commit)}</code> reviewed and move this task to Done. The commit stays in the lab. Nothing will be merged or pushed.</p>`
        : "<p>Mark the task Done. The changes remain in the lab.</p>",
    ],
    stop: [
      "Stop this run",
      "Stop",
      "<p>Relay keeps completed steps and ignores any outstanding response. Resume when you’re ready to continue.</p>",
    ],
    revise: [
      "What should change?",
      "Return to Ready",
      t?.stage === "Review" && t.base
        ? `<p>Short corrections can appear in Learning after you accept two tasks that pass checks in this project.${cfg.related && cfg.related.state !== "disabled" ? " Local Ollama compares eligible corrections after approval." : ""}</p>`
        : "",
      "Direction for the next run",
    ],
  };
  const [title, verb, body, label] = launching
    ? runForm(t, catalog, op === "resume")
    : forms[op];
  // Focus the heading so a narrow dialog opens on the provider disclosure.
  $("#fields").innerHTML =
    `<h2${launching ? ' tabindex="-1" autofocus' : ""}>${title}</h2>${body}${label ? `<label>${label}<textarea name="text" maxlength="240" rows="3" required></textarea></label>` : ""}`;
  const repair = $('#fields input[name="repair"]');
  if (op === "add") projectPicker(sources);
  if (repair)
    $('#fields input[name="edit"]').onchange = (e) => {
      repair.disabled = !e.target.checked;
      if (repair.disabled) repair.checked = false;
    };
  const confirm = $("#submit");
  confirm.textContent = verb;
  confirm.disabled = false;
  let selection;
  if (op === "assign")
    selection = Providers.mount(
      $("#fields .provider-picker"),
      catalog,
      t,
      confirm,
    );
  if (launching)
    confirm.disabled = !Providers.describe(
      $("#fields .provider-info"),
      catalog,
      t,
    );
  submit = async (values) => {
    const source = op === "add" ? sources.get(values.project) : undefined;
    const reply = await api("action", {
      op,
      id: t?.id,
      rev: t?.rev,
      project: values.project,
      sourceRev: source?.revision,
      planRev: values.plan ? source?.plan?.rev : undefined,
      repository: values.repository,
      scope: source?.scopes?.length === 1 ? source.scopes[0].id : values.scope,
      text: values.text,
      ...selection?.(),
      edit: !!values.edit,
      repair: !!values.repair,
      confirm: launching,
      budget: launching ? Number(values.budget) : undefined,
      withMemory: withMemory || undefined,
      expectedScope,
      expectedRepository,
      expectedLive: launching ? Providers.expectedLive(catalog, t) : undefined,
      session: launching ? values.session : undefined,
      inheritSession: op === "fork" && values.inheritSession ? true : undefined,
      oid: op === "accept" ? t?.commit : undefined,
    });
    mode = reply.stage === "Done" ? "Completed" : "Board";
    filter = "";
    tab = "Activity";
    resetFilters();
    await refresh(reply.id, { reveal: true });
  };
  $("#dialog").showModal();
}
$("#form").onsubmit = async (e) => {
  e.preventDefault();
  const run = submit,
    dialog = $("#dialog"),
    button = $("#submit");
  button.disabled = true;
  try {
    const result = await run(Object.fromEntries(new FormData(e.target)));
    if (submit === run && dialog.open && result !== "keep") dialog.close();
  } catch (error) {
    if (submit === run && dialog.open) {
      dialog.close();
      say(error.message);
    }
  } finally {
    if (submit === run) button.disabled = false;
  }
};
document.addEventListener("click", async (e) => {
  const button = e.target.closest("[data-do]");
  if (!button) return;
  $("#toast").hidden = true;
  const action = button.dataset.do,
    id = button.dataset.id,
    t = current();
  try {
    if (action === "matrix") return matrixDevices();
    if (action === "clear-filters") {
      resetFilters();
      list();
      search.focus();
      return;
    }
    if (action === "theme") {
      const root = document.documentElement;
      root.dataset.theme = root.dataset.theme === "light" ? "dark" : "light";
      showTheme();
      try {
        localStorage.setItem("relay.theme", root.dataset.theme);
      } catch {}
      return;
    }
    if (action === "menu") {
      document.body.classList.toggle("menu");
      return;
    }
    document.body.classList.remove("menu");
    if (action === "back") {
      document.body.classList.remove("reading");
      bookmark();
      return;
    }
    if (action === "cancel") {
      $("#dialog").close();
      return;
    }
    if (action === "view" || action === "project" || action === "learning") {
      mode =
        action === "view" ? id : action === "learning" ? "Learning" : "Board";
      filter = action === "project" ? id : "";
      resetFilters();
      tab = "Activity";
      document.body.classList.remove("reading");
      await refresh(action === "learning" ? +id : 0, {
        reveal: action === "learning",
      });
    } else if (action === "compare") {
      const rule = $("#rule");
      document.body.classList.add("reading");
      if (rule && rule.value !== rule.defaultValue) {
        rule.focus();
        return say("Save or undo your edit before comparing corrections.");
      }
      const pair = cfg.related?.pairs?.[+id];
      if (!pair || item?.pair === pair) return;
      ++seq;
      item = { pair };
      list();
      detail();
    } else if (action === "suggest" || action === "separate") {
      await decidePair(action);
    } else if (["open", "source", "skillview"].includes(action)) {
      if (action === "source") {
        mode =
          tasks.find((x) => x.id === +id)?.stage === "Done"
            ? "Completed"
            : "Board";
        filter = "";
        resetFilters();
      }
      tab = "Activity";
      await refresh(+id, { reveal: true });
    } else if (action === "plan") {
      editPlan(projectPlan(filter));
    } else if (action === "step") {
      chooseCase(Number(id));
    } else if (action === "jump") {
      const target = document.getElementById(id);
      target.focus({ preventScroll: true });
      target.scrollIntoView({ block: "start" });
    } else if (action === "file") {
      const state = browseState(t),
        [index, line] = id.split("-").map(Number);
      if (button.classList.contains("citation")) state.query = "";
      state.file = Object.keys(item.files).sort()[index];
      state.line = line;
      state.history = null;
      showFiles();
    } else if (action === "folder") {
      const { closed } = browseState(t);
      if (closed.has(id)) closed.delete(id);
      else closed.add(id);
      $("#file-rows").innerHTML = fileRows();
    } else if (action === "tree") {
      Object.assign(browseState(t), { file: null, history: null });
      showFiles();
    } else if (action === "commits") {
      const currentPage = item;
      const data = await api("commits/" + t.id);
      if (item !== currentPage || tab !== "Files") return;
      browseState(t).history = data;
      showFiles();
    } else if (action === "tab") {
      tab = id;
      document.body.classList.add("reading");
      detail();
      bookmark();
      if (button.classList.contains("rate-skills"))
        $(".task-guides")?.scrollIntoView();
    } else if (action === "approve-scope" || action === "deny-scope") {
      const version = item.scopeRequest?.version;
      if (!version || version !== t.pendingScope || !button.isConnected) return;
      const controls = button.closest(".buttons").querySelectorAll("button");
      for (const b of controls) b.disabled = true;
      try {
        await api("action", { op: action, id: t.id, rev: t.rev, version });
      } finally {
        if (button.isConnected)
          await refresh(t.id).finally(() => {
            for (const b of controls) b.disabled = false;
          });
      }
    } else if (action === "rate-guide") {
      const row = item.guides.find((g) => g.version === id);
      if (!row || !canRate(t, row)) return;
      const value = button.dataset.rating;
      const controls = button
        .closest(".guide-rating")
        .querySelectorAll("button");
      for (const b of controls) b.disabled = true;
      try {
        await api("action", {
          op: action,
          id: t.id,
          rev: t.rev,
          skill: row.id,
          version: row.version,
          previous: row.rating,
          rating: value === row.rating ? "" : value,
        });
      } finally {
        for (const b of controls) b.disabled = false;
        if (button.isConnected) await refresh(t.id, { soft: true });
      }
    } else if (action === "include-memory" || action === "remove-memory") {
      const query =
        action === "include-memory"
          ? $("#memory-picker input").value.trim()
          : undefined;
      button.disabled = true;
      try {
        await api("action", {
          op: action,
          id: t.id,
          rev: t.rev,
          version: id,
          query,
        });
        if (current()?.id === t.id) await refresh(t.id);
      } finally {
        button.disabled = false;
      }
    } else if (action === "find-reviews") {
      findReviews(t, button);
    } else if (action === "include-guide" || action === "remove-guide") {
      const { skill, line } = button.closest(".guide").dataset;
      button.disabled = true;
      try {
        await api("action", {
          op: action,
          id: t.id,
          rev: t.rev,
          skill,
          line: Number(line),
          version: id,
        });
        if (current()?.id === t.id) await refresh(t.id);
      } finally {
        button.disabled = false;
      }
    } else if (
      [
        "include-review",
        "remove-review",
        "include-handoff",
        "remove-handoff",
      ].includes(action)
    ) {
      const [source, sourceRev] = id.split("/").map(Number);
      button.disabled = true;
      try {
        await api("action", {
          op: action,
          id: t.id,
          rev: t.rev,
          ...(action.endsWith("-handoff")
            ? { version: id }
            : { source, sourceRev }),
        });
        if (current()?.id === t.id) await refresh(t.id);
      } finally {
        button.disabled = false;
      }
    } else if (action === "find") {
      searchHistory(t);
    } else if (action === "older") {
      const before = item.events[0].seq;
      button.disabled = true;
      try {
        const prev = await api("task/" + t.id + "?before=" + before);
        if (
          tab !== "Activity" ||
          current()?.id !== t.id ||
          item.events[0]?.seq !== before
        )
          return;
        item.events = prev.events.concat(item.events);
        item.more = prev.more;
        detail({ live: true });
      } finally {
        button.disabled = false;
      }
    } else if (action === "priority" || action === "recall") {
      await api("action", {
        op: action === "priority" ? "priority" : "memory",
        id: t.id,
        rev: t.rev,
      });
      await refresh(t.id);
    } else if (
      ["save", "enable", "disable", "dismiss", "memory"].includes(action)
    ) {
      const s = cfg.skills.find((x) => x.id === item.skill);
      const rule = $("#rule");
      if (action !== "save" && rule.value !== rule.defaultValue) {
        say("Save your edit before continuing.");
        return;
      }
      const res = await api("action", {
        op: "skill",
        action,
        id: s.id,
        rev: s.rev,
        text: rule.value,
      });
      if (action === "memory") {
        if (rule.isConnected && rule.value === rule.defaultValue)
          $("#memory").textContent = JSON.stringify(res, null, 2);
        return;
      }
      await refresh(action === "dismiss" ? 0 : s.id);
      say("Skill updated");
    } else form(action);
  } catch (e) {
    say(e.message);
  }
});
search.oninput = stagePicker.onchange = () => {
  list();
  $("#list").scrollTop = 0;
};
search.onkeydown = (event) => {
  if (event.key === "Enter" && !event.isComposing && !event.repeat)
    $("#list [data-do=open]")?.click();
};
document.addEventListener("keydown", (e) => {
  if ($("dialog[open]") || /INPUT|TEXTAREA|SELECT/.test(e.target.tagName))
    return;
  if (e.key === "Escape") {
    document.body.classList.remove("reading", "menu");
    bookmark();
  }
  if (e.key === "/" && mode !== "Learning") {
    e.preventDefault();
    document.body.classList.remove("reading");
    bookmark();
    $("#search").focus();
  }
});
$(".mobile.icon").innerHTML = ico("menu");
$(".task-search").insertAdjacentHTML("afterbegin", ico("search"));
openLink();
window.addEventListener("hashchange", openLink);
setInterval(() => {
  if (mayRefresh())
    refresh(current()?.id, { soft: true }).catch(() =>
      say("Reconnecting to Relay…"),
    );
}, 4000);
