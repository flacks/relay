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
  Folio: "M5 3h11v14H5zM9 20h10V7M8 7h5m-5 4h5",
  Cadence:
    "M12 6v6l4 2M9 2h6M12 2v2M19 5l2 2M21 13a9 9 0 1 1-18 0 9 9 0 0 1 18 0Z",
  commit: "M2 12h6m8 0h6M16 12a4 4 0 1 1-8 0 4 4 0 1 1 8 0Z",
  file: "M14 2H5v20h14V7l-5-5v5h5M9 12h6m-6 4h6",
  error: "M12 7v6m0 4h.01M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0Z",
  moon: "M21 14a9.5 9.5 0 0 1-11-11A9.5 9.5 0 1 0 21 14Z",
  board: "M3 4h18v16H3zM10 4v16M10 11h11",
  star: "m12 2 3 6.6 7 .8-5 5 1.3 7-6.3-3.5-6.3 3.5 1.3-7-5-5 7-.8z",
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
const where = (t) =>
  t.worker === "strata" && cfg.live
    ? "Local · Racecar"
    : "Simulated · No external call";
const stages = ["Review", "Working", "Blocked", "Ready", "Done"];
let tasks = [],
  cfg = {},
  item = null,
  mode = "Board",
  filter = "",
  tab = "Activity",
  seq = 0,
  toastTimer;
const drafts = new Map();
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
function nav() {
  const choices = [
    ["Board", "board", tasks.filter((t) => t.stage !== "Done").length],
    [
      "Learning",
      "learn",
      cfg.skills.filter((x) => x.state === "Suggested").length,
    ],
    ["Completed", "done", tasks.filter((t) => t.stage === "Done").length],
  ];
  $("#nav").innerHTML =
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
    "<h3>Projects</h3>" +
    cfg.projects
      .map((p) => btn("project", project(p), p === filter ? "selected" : "", p))
      .join("");
  $("header h1").textContent = filter || mode;
  $("#filter").hidden = mode === "Learning";
  $("#add").hidden = mode === "Learning";
}
function visible() {
  const query = $("#search").value.toLowerCase();
  return tasks.filter(
    (t) =>
      (mode === "Completed") === (t.stage === "Done") &&
      (!filter || t.project === filter) &&
      [t.title, t.project, ref(t), t.worker]
        .join(" ")
        .toLowerCase()
        .includes(query),
  );
}
function list() {
  if (mode === "Learning") {
    $("#list").innerHTML =
      cfg.skills
        .map((s) =>
          btn(
            "skillview",
            `<span class="meta">${project(s.project)} <b>${s.state}</b></span><strong>${code(s.text)}</strong>`,
            "row " + (item?.skill === s.id ? "selected" : ""),
            s.id,
          ),
        )
        .join("") ||
      '<p class="empty">Suggestions appear here after a verified run.</p>';
    return;
  }
  $("#list").innerHTML =
    stages
      .map((stage) => {
        const rows = visible().filter((t) => t.stage === stage);
        if (!rows.length) return "";
        return (
          `<div class="group"><h3><i class="${stage}"></i>${stage} <b>${rows.length}</b></h3>` +
          rows
            .map((t) =>
              btn(
                "open",
                `<span class="meta">${project(t.project)}<small>${ref(t)}</small></span><strong>${esc(t.title)}</strong><span class="worker">${t.priority ? ico("star") : ""}${ico("bolt")}${esc(t.worker === "strata" ? "Strata" : t.worker === "subq" ? "SubQ" : "OpenAI")} ${t.parent ? " · Fork of #" + t.parent : ""}</span>`,
                "row " + (t.id === current()?.id ? "selected" : ""),
                t.id,
              ),
            )
            .join("") +
          "</div>"
        );
      })
      .join("") || '<p class="empty">No matching tasks</p>';
}
function showTheme() {
  const light = document.documentElement.dataset.theme === "light";
  $("#theme").innerHTML =
    ico(light ? "moon" : "Sundial") + (light ? "Dark mode" : "Light mode");
}
showTheme();
const back = () => btn("back", ico("back") + "Back", "mobile");
function learning() {
  const s = cfg.skills.find((s) => s.id === item?.skill);
  $("#detail").innerHTML =
    `<div class="bar">${back()}<div class="meta">${ico("learn")} Learning</div></div><article><h2>${s ? "Project skill" : "Learn from verified work"}</h2>` +
    (s
      ? `<p class="meta">${project(s.project)} · ${s.state} · revision ${s.rev}</p>
 <p>Suggestions stay inactive until enabled. Editing an enabled rule returns it to review.</p>
 <label>Rule<textarea id="rule" rows="6">${esc(s.text)}</textarea></label>
 <div class="buttons">${s.state === "Suggested" ? btn("dismiss", "Dismiss suggestion") : ""}${btn("save", "Save edit")}${btn(s.state === "Enabled" ? "disable" : "enable", s.state === "Enabled" ? "Disable" : "Enable skill", "primary")}</div>
 <h3>Evidence</h3>${btn("source", "Open source task #" + s.task, "", s.task)}
 <h3>Shared memory</h3><p>Preview a project-scoped memory entry here. No shared writes in this lab.</p>
 ${s.state === "Enabled" ? btn("memory", "Preview memory-mcp") : "<p>Enable this skill to preview a shared entry.</p>"}<pre id="memory"></pre>`
      : "<p>After a review, propose a rule from the task. Enabled rules are included in future work for the same project.</p>") +
    "</article>";
}
function activity(t) {
  const rows = item.events;
  const latest = (kind) => rows.findLast((e) => e.kind === kind);
  const lastRun = latest("started")?.seq || 0;
  const report = latest("report"),
    checks = latest("checks"),
    suggestion = latest("suggestion");
  const finished =
    ["Review", "Done"].includes(t.stage) &&
    report?.seq > lastRun &&
    checks?.seq > lastRun;
  const labels = {
    started: "Worker started",
    read: "Read",
    edit: "Edited",
    checks: "Checks passed",
    testing: "Git worktree",
    repair: "Repair attempt",
    blocked: "Needs you",
    suggestion: "Skill suggested",
    created: "Task created",
    report: "Worker report",
    guide: "Direction",
    recall: "Searched history",
    memory: "Memory",
    checkpoint: "Checkpoint",
    fork: "Forked task",
  };
  let skip = new Set(),
    top = "";
  if (finished) {
    skip.add(report);
    skip.add(checks);
    const review = cfg.skills.find(
      (s) =>
        s.task === t.id &&
        s.state === "Suggested" &&
        s.text === suggestion?.text,
    );
    if (review) skip.add(suggestion);
    top = `<div class="outcome">
   <div class="line"><h3>${ico("bolt")} Worker report</h3><time>${age(report)}</time></div>
   <div class="prose">${code(report.text)}</div>
   ${item.review ? resultCard(item.review) : `<div class="checked">${ico("done")}<div><strong>Checks passed</strong><div>${esc(checks.text)}</div></div></div>`}
   ${review ? `<div class="proposed">${ico("learn")}<div><strong>Suggested skill</strong><div>${code(review.text)}</div></div>${btn("learning", "Review →")}</div>` : ""}</div>`;
  }
  if (!finished && item.review && t.stage !== "Ready")
    top = resultCard(item.review);
  const feed = rows.map((e, i) => {
    if (
      skip.has(e) ||
      (e.kind === "evidence" &&
        ["read", "edit", "recall"].includes(rows[i - 1]?.kind))
    )
      return "";
    const obs =
      ["read", "edit", "recall"].includes(e.kind) &&
      rows[i + 1]?.kind === "evidence"
        ? rows[i + 1]
        : null;
    const label = esc(labels[e.kind] || e.kind);
    if (obs)
      return `<section class="event"><details data-seq="${e.seq}"><summary><time>${age(e)}</time><strong>${label}</strong> <code>${esc(e.text)}</code></summary><pre>${esc(obs.text)}</pre></details></section>`;
    const mini = e.kind === "started" || e.kind === "created";
    return (
      `<section class="event ${esc(e.kind)}"><div class="line"><strong>${label}</strong>${e.kind === "started" ? `<small>${esc(e.text)}</small>` : ""}<time>${age(e)}</time></div>` +
      (mini ? "" : `<div class="prose">${code(e.text)}</div>`) +
      "</section>"
    );
  });
  const searchable = item.more || rows.length > 12;
  const find = searchable
    ? btn("find", ico("search") + "Search history", "find")
    : "";
  return (
    top +
    '<div class="history"><h3>Timeline</h3>' +
    find +
    '</div><div class="timeline">' +
    feed.reverse().join("") +
    "</div>" +
    (item.more ? btn("older", "Load earlier events", "older") : "")
  );
}
function searchHistory(t) {
  $("#fields").innerHTML =
    '<h2>Search task history</h2><label>Words or phrase<input required minlength="2" maxlength="100" name="phrase" autocomplete="off"></label><div id="hits" aria-live="polite"></div>';
  $("#submit").textContent = "Search";
  submit = async ({ phrase }) => {
    const hits = await api("history", { id: t.id, phrase });
    const box = $("#hits");
    if (!box) return;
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
  const fixed = r.tests.filter(
    (test, i) => test.pass && !r.before[i].pass,
  ).length;
  const note = r.commit
    ? `Commit ${shortID(r.commit)}${fixed ? " · " + fixed + " fixed" : ""}`
    : r.passed
      ? "Read-only check"
      : "No commit created";
  return `<div class="checked result ${r.passed ? "" : "failure"}">${ico(r.passed ? "done" : "error")}<div><strong>${esc(r.summary)}</strong>${note}</div>${btn("tab", "View changes →", "", "Changes")}</div>`;
}
function gitDiff(filename, diff) {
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
  return `<div class="patch"><div class="path">${ico("file")}${esc(filename)} <span class="added">+${plus}</span><span class="removed">−${minus}</span></div><pre>${body}</pre></div>`;
}
function changes(t) {
  const r = item.review;
  const [filename, source] = Object.entries(item.files)[0];
  const snapshot = `<h3>Task copy · ${esc(filename)}</h3><pre>${esc(source)}</pre>`;
  const refs = `<details class="revisions" data-seq="revisions"><summary>${ico("commit")}<span>Base <code>${shortID(t.base)}</code></span>${r?.commit ? ` → <span>Commit <code>${shortID(r.commit)}</code></span>` : ""}</summary><pre>Base    ${esc(t.base)}${r?.commit ? "\nCommit  " + esc(r.commit) : ""}</pre></details>`;
  if (!r)
    return (
      refs +
      snapshot +
      "<p>Relay compares this copy with the base in a temporary Git worktree when the worker finishes. Only an edited copy that passes every test gets a local commit.</p>"
    );
  const verdict = (check) =>
    check.skipped
      ? '<span class="skipped">Skipped</span>'
      : `<span class="${check.pass ? "added" : "removed"}">${ico(check.pass ? "check" : "close")}${check.pass ? "Pass" : "Fail"}</span>`;
  return (
    refs +
    (r.diff ? gitDiff(filename, r.diff) : snapshot) +
    `<div class="compare"><h3>${esc(r.suite || "Timer tests")}</h3><small>Base</small><small>${r.commit ? "Commit" : "Task copy"}</small>
 ${r.tests.map((test, i) => `<div class="name">${esc(test.name)}</div>${verdict(r.before[i])}${verdict(test)}`).join("")}</div>
 <details data-seq="test-log" class="test-log"><summary>Test output</summary><pre>${r.tests.map((test, i) => esc(test.name + "\n  Base    " + r.before[i].detail + "\n  Result  " + test.detail)).join("\n\n")}</pre></details>`
  );
}

function panel(t) {
  if (tab === "Changes") return changes(t);
  if (tab === "Activity") return activity(t);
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
    return `<div class="memory-setting"><div><strong>Project memory</strong><div>${t.recall ? "Using simulated matches" : "Off"} · No live memory-mcp traffic</div></div>${t.stage === "Ready" ? btn("recall", t.recall ? "Exclude" : "Include matches") : ""}</div><h3>Next model input · ${new TextEncoder().encode(item.context).length} bytes</h3><p>Recent work, older matches and enabled skills. Full history stays in Activity.</p><pre>${esc(item.context)}</pre>`;
  return (
    `<h3>Private previews</h3><p>Matrix receives only the project and reason when delivery is connected. All alerts and memory requests here are simulated.</p>` +
    item.previews
      .map((p) => `<h3>${esc(p.channel)}</h3><pre>${esc(p.data)}</pre>`)
      .join("")
  );
}

function detail() {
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
  const footer = {
    Ready: () =>
      btn("assign", "Assign") +
      btn("start", ico("bolt") + "Start worker", "primary"),
    Review: () =>
      btn("revise", "Request changes") +
      btn("accept", ico("check") + "Accept review", "primary"),
    Blocked: () => btn("revise", "Return to Ready", "primary"),
    Working: () => btn("stop", "Stop worker"),
    Done: () => btn("fork", "Follow up", "primary"),
  }[t.stage]();
  const options =
    t.stage === "Working"
      ? ["guide", "note", "checkpoint"]
      : ["note", "checkpoint", "learn"];
  $("#detail").innerHTML =
    `<div class="bar">${back()}<span class="meta"><span class="crumb">${project(t.project)}</span><span>/</span>${ref(t)}</span>
 <div class="controls">${btn("priority", ico("star") + (t.priority ? "Pinned" : "Pin"), t.priority ? "active" : "")}${t.stage !== "Working" ? btn("fork", ico("fork") + "Fork") : ""}</div></div>
 <div class="intro"><h2>${esc(t.title)}</h2>
 <div class="facts"><span class="tag ${t.stage}"><i></i>${t.stage}</span><span title="${esc(t.model)}">${ico("bolt")}${esc({ strata: "Strata", openai: "OpenAI", subq: "SubQ" }[t.worker])}</span><span>${where(t)}</span></div>
 <div class="tabs">${taskTabs(t)
   .map((n) => btn("tab", n, n === tab ? "active" : "", n))
   .join("")}</div></div>
 <article>${panel(t)}</article>
 <footer><form id="note"><select aria-label="Note type">${options.map((k) => `<option value="${k}">${k === "learn" ? "Skill" : k[0].toUpperCase() + k.slice(1)}</option>`).join("")}</select>
 <input aria-label="Task note" placeholder="${t.stage === "Working" ? "Guide the next step…" : "Add a note or decision…"}" maxlength="1800"><button aria-label="Add note" class="icon">${ico("send")}</button></form>
 <div class="buttons"><small>${t.stage === "Working" ? (item.events.at(-1)?.kind === "testing" ? "Running checks…" : "Call " + t.turn + " / 6") : t.stage === "Review" ? "No merge or deployment" : "Revision " + t.rev}</small>${footer}</div></footer>`;
  const note = $("#note input"),
    choice = $("#note select"),
    draft = drafts.get(t.id);
  if (draft) {
    note.value = draft.text;
    if (options.includes(draft.type)) choice.value = draft.type;
  }
  note.oninput = choice.onchange = () =>
    drafts.set(t.id, { text: note.value, type: choice.value });
  $("#note").onsubmit = async (e) => {
    e.preventDefault();
    if (!note.value.trim()) return;
    try {
      await api("action", {
        op: choice.value,
        id: t.id,
        rev: t.rev,
        text: note.value,
      });
      drafts.delete(t.id);
      await refresh(t.id);
    } catch (e) {
      say(e.message);
    }
  };
}
const openEvents = () =>
  new Set(
    [...document.querySelectorAll("details[open]")].map((d) => d.dataset.seq),
  );
const restoreEvents = (opened) =>
  document
    .querySelectorAll("details")
    .forEach((d) => (d.open = opened.has(d.dataset.seq)));
// Bookmarks contain only a task number and view. Opening one cannot run an action.
const taskTabs = (t) => [
  "Activity",
  t.base ? "Changes" : "Files",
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
  refresh(match ? Number(match[1]) : 0, false, match?.[2] || "").catch((e) =>
    say(e.message),
  );
}
async function refresh(id, soft = false, linked = "") {
  const tick = ++seq;
  const [board, settings] = await Promise.all([api("board"), api("settings")]);
  if (tick !== seq) return;
  tasks = board;
  cfg = settings;
  if (linked) {
    const target = tasks.find((t) => t.id === id);
    mode = target?.stage === "Done" ? "Completed" : "Board";
    filter = "";
    $("#search").value = "";
    tab =
      (target && taskTabs(target).find((v) => v.toLowerCase() === linked)) ||
      "Activity";
    document.body.classList.toggle("reading", !!target);
    if (!target) {
      id = 0;
      say("That task isn't on this board.");
    }
  }
  nav();
  if (mode === "Learning") {
    item = { skill: id || cfg.skills[0]?.id };
  } else {
    id =
      id ||
      [...visible()].sort(
        (a, b) => stages.indexOf(a.stage) - stages.indexOf(b.stage),
      )[0]?.id;
    const next = id ? await api("task/" + id) : null;
    if (tick !== seq) return;
    if (
      soft &&
      next?.task.id === current()?.id &&
      next?.task.rev === current()?.rev &&
      next?.events.at(-1)?.seq === item?.events.at(-1)?.seq &&
      next?.context === item?.context
    ) {
      list();
      return;
    }
    item = next;
  }
  const scroll = soft ? $("#detail article")?.scrollTop : 0;
  const focus = soft && document.activeElement === $("#note input");
  const pos = focus ? document.activeElement.selectionStart : 0;
  const opened = soft ? openEvents() : new Set();
  list();
  detail();
  bookmark();
  restoreEvents(opened);
  if (scroll) $("#detail article").scrollTop = scroll;
  if (focus && $("#note input")) {
    $("#note input").focus();
    $("#note input").setSelectionRange(pos, pos);
  }
}
let submit;
function form(op) {
  const t = current(),
    choices = Object.entries(cfg.models).flatMap(([w, models]) =>
      models.map(
        (m) =>
          `<option value="${w}|${m}" ${m === t?.model ? "selected" : ""}>${w} · ${m}</option>`,
      ),
    );
  const forms = {
    add: [
      "New task",
      "Create task",
      `<label>Project<select name="project">${cfg.projects.map((p) => `<option ${p === filter ? "selected" : ""}>${esc(p)}</option>`).join("")}</select></label>`,
      "Task title",
    ],
    fork: [
      "Fork into a new task",
      "Create fork",
      t?.commit
        ? `<p>Start from commit <code>${shortID(t.commit)}</code> with the saved activity. The new task starts in Ready.</p>`
        : "<p>Copy files and the saved activity up to this revision. The new task starts in Ready.</p>",
      "Follow-up task",
    ],
    assign: [
      "Assign a model",
      "Assign",
      `<label>Provider and model<select name="model">${choices.join("")}</select></label><p>Strata runs locally. OpenAI and SubQ are simulated in this lab.</p>`,
    ],
    start: [
      "Start worker",
      "Start",
      `<p>${esc(t?.model)} · ${t ? where(t) : ""}</p><p>The worker can inspect this disposable snapshot, the context shown in the task and enabled project skills. Six model calls maximum.</p>${t?.base ? `<p>${t.project === "Folio" ? "Relay will compile Blood and run the program in isolated environments without external network access. It will compare results with" : "Relay will check the timer presets against"} <code>${shortID(t.base)}</code>. Passing edits create a local review commit as Relay Lab. The main branch stays unchanged.</p>` : ""}<label class="check"><input type="checkbox" name="edit"> Allow edits in this task copy</label>${t?.project === "Folio" && t.worker === "strata" ? '<label class="check"><input type="checkbox" name="repair" disabled> Try one repair if checks fail, within six calls</label>' : ""}`,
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
      "<p>Ignore any outstanding response and stop before the next call.</p>",
    ],
    revise: [
      "What should change?",
      "Return to Ready",
      "",
      "Direction for the next run",
    ],
  };
  const [title, verb, body, label] = forms[op];
  $("#fields").innerHTML =
    `<h2>${title}</h2>${body}${label ? `<label>${label}<textarea name="text" maxlength="240" rows="3" required></textarea></label>` : ""}`;
  const repair = $('#fields input[name="repair"]');
  if (repair)
    $('#fields input[name="edit"]').onchange = (e) => {
      repair.disabled = !e.target.checked;
      if (repair.disabled) repair.checked = false;
    };
  $("#submit").textContent = verb;
  submit = async (values) => {
    const model = values.model?.split("|");
    const reply = await api("action", {
      op,
      id: t?.id,
      rev: t?.rev,
      project: values.project,
      text: values.text,
      worker: model?.[0],
      model: model?.[1],
      edit: !!values.edit,
      repair: !!values.repair,
      confirm: op === "start",
      oid: op === "accept" ? t?.commit : undefined,
    });
    mode = reply.stage === "Done" ? "Completed" : "Board";
    filter = "";
    tab = "Activity";
    $("#search").value = "";
    document.body.classList.add("reading");
    await refresh(reply.id);
  };
  $("#dialog").showModal();
}
$("#form").onsubmit = async (e) => {
  e.preventDefault();
  $("#submit").disabled = true;
  try {
    if ((await submit(Object.fromEntries(new FormData(e.target)))) !== "keep")
      $("#dialog").close();
  } catch (e) {
    $("#dialog").close();
    say(e.message);
  } finally {
    $("#submit").disabled = false;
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
      $("#search").value = "";
      tab = "Activity";
      document.body.classList.remove("reading");
      await refresh(
        action === "learning"
          ? cfg.skills.find((s) => s.task === t.id && s.state === "Suggested")
              ?.id
          : 0,
      );
      if (action === "learning") document.body.classList.add("reading");
    } else if (["open", "source", "skillview"].includes(action)) {
      if (action === "source") {
        mode =
          tasks.find((x) => x.id === +id)?.stage === "Done"
            ? "Completed"
            : "Board";
        filter = "";
      }
      tab = "Activity";
      document.body.classList.add("reading");
      await refresh(+id);
    } else if (action === "tab") {
      tab = id;
      document.body.classList.add("reading");
      detail();
      bookmark();
    } else if (action === "find") {
      searchHistory(t);
    } else if (action === "older") {
      const page = item;
      button.disabled = true;
      try {
        const prev = await api(
          "task/" + t.id + "?before=" + page.events[0].seq,
        );
        if (item !== page || tab !== "Activity") return;
        const opened = openEvents(),
          scroll = $("#detail article").scrollTop;
        page.events = prev.events.concat(page.events);
        page.more = prev.more;
        detail();
        restoreEvents(opened);
        $("#detail article").scrollTop = scroll;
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
      if (action !== "save" && $("#rule").value !== s.text) {
        say("Save your edit before continuing.");
        return;
      }
      const res = await api("action", {
        op: "skill",
        action,
        id: s.id,
        rev: s.rev,
        text: $("#rule").value,
      });
      if (action === "memory") {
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
$("#search").oninput = list;
document.addEventListener("keydown", (e) => {
  if ($("#dialog").open || /INPUT|TEXTAREA|SELECT/.test(e.target.tagName))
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
$("#filter").insertAdjacentHTML("afterbegin", ico("search"));
openLink();
window.addEventListener("hashchange", openLink);
setInterval(() => {
  if (
    !document.hidden &&
    !$("#dialog").open &&
    mode !== "Learning" &&
    !window.getSelection()?.toString()
  )
    refresh(current()?.id, true).catch(() => say("Reconnecting to Racecar…"));
}, 4000);
