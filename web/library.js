"use strict";
// This reader never sends a document or a search term to a worker.
const $ = (s) => document.querySelector(s);
const input = $("#search"),
  filter = $("#category"),
  results = $("#results");
const refs = $("#references"),
  page = $("#page"),
  content = $("#content");
const catalog = new Map();
let revision,
  searchId = 0,
  readId = 0,
  timer,
  category = "",
  selected;
function node(tag, text = "") {
  const el = document.createElement(tag);
  el.textContent = text;
  return el;
}
function count(n, noun) {
  return n + " " + noun + (n === 1 ? "" : noun === "match" ? "es" : "s");
}
async function request(path = "", params) {
  const response = await fetch(
    "/api/library" + path,
    params && {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Relay": "1" },
      body: JSON.stringify({ revision, ...params }),
    },
  );
  const data = await response.json();
  if (!response.ok)
    throw Error(data.error || "Library unavailable. Reload to retry.");
  if (params && data.revision !== revision)
    throw Error("Library changed. Reload to see the new revision.");
  return data;
}

function pathButton(path, label = path) {
  const b = node("button", label);
  b.dataset.path = path;
  return b;
}
function markCurrent() {
  for (const b of results.querySelectorAll("button")) {
    if (b.dataset.id === selected?.id && b.dataset.path === selected.path)
      b.setAttribute("aria-current", "true");
    else b.removeAttribute("aria-current");
  }
}
function valid(skill, path) {
  return skill && (path === "SKILL.md" || skill.references.includes(path));
}
function render(rows, total, query) {
  const hits = document.createDocumentFragment();
  let last;
  for (const { id, path = "SKILL.md", line, snippet } of rows) {
    const skill = catalog.get(id);
    if (!valid(skill, path)) continue;
    if (!query && !category && last !== skill.category) {
      last = skill.category;
      hits.append(node("h3", last));
    }
    const b = pathButton(path, "");
    b.dataset.id = id;
    b.append(node("strong", skill.name));
    if (query) b.append(node("small", path + " · " + line));
    b.append(
      node(
        "span",
        query && snippet && snippet !== "---" ? snippet : skill.description,
      ),
    );
    b.onclick = () => openFile(skill, path, line);
    hits.append(b);
  }
  $("#status").textContent = !total
    ? "No matches"
    : rows.length < total
      ? rows.length + " of " + total
      : count(total, query ? "match" : "skill");
  results.replaceChildren(hits);
  results.scrollTop = 0;
  markCurrent();
}
function search(now = false) {
  clearTimeout(timer);
  const ticket = ++searchId,
    query = input.value.trim();
  filter.disabled = !!query;
  filter.value = query ? "" : category;
  if (!query) {
    const rows = [...catalog.values()].filter(
      (s) => !category || s.category === category,
    );
    render(rows, rows.length);
    return;
  }
  results.replaceChildren();
  $("#status").textContent = "Searching…";
  timer = setTimeout(
    async () => {
      try {
        const data = await request("/search", { query });
        if (ticket === searchId) render(data.hits, data.total, query);
      } catch (e) {
        if (ticket === searchId) $("#status").textContent = e.message;
      }
    },
    now ? 0 : 240,
  );
}

// Interpret only local links from the manifest. Leave HTML and arbitrary URLs inert.
function prose(row, line, skill) {
  let start = 0;
  for (const token of line.matchAll(
    /\[([^\]\n]{1,240})\]\(([^)\n]+)\)|`([^`\n]+)`/g,
  )) {
    const path = (token[2] || token[3]).replace(/^\.\//, "");
    row.append(line.slice(start, token.index));
    if (valid(skill, path)) row.append(pathButton(path, token[1] || path));
    else row.append(token[3] ? node("code", token[3]) : token[0]);
    start = token.index + token[0].length;
  }
  row.append(line.slice(start));
}
function display(text, skill, line) {
  const fragment = document.createDocumentFragment();
  const lines = text.split(/\r?\n/);
  const end = lines[0] === "---" ? lines.indexOf("---", 1) : -1;
  const first = lines.findIndex((s, i) => i > end && s.trim());
  const heading = lines[first]?.match(/^# (.+)/);
  const title = node("h2", heading ? heading[1] : skill.name);
  title.id = "name";
  if (heading) {
    title.dataset.line = first + 1;
    if (first + 1 === line) title.className = "match";
  }
  fragment.append(title);
  if (selected.path === "SKILL.md" && skill.description) {
    const purpose = node("p", skill.description);
    purpose.id = "purpose";
    fragment.append(purpose);
  }
  const meta = node("details");
  if (end > 0) {
    meta.append(node("summary", "Metadata"));
    meta.open = !!line && line <= end + 1;
    fragment.append(meta);
  }
  let fence = "";
  for (const [i, value] of lines.entries()) {
    if (heading && i === first) continue;
    const row = node("div");
    row.dataset.line = i + 1;
    if (i <= end) {
      row.textContent = value;
      meta.append(row);
    } else {
      const marker = value.match(/^\s*(```|~~~)/)?.[1];
      if (marker || fence) {
        row.className = "literal";
        row.textContent = value;
        if (marker && (!fence || marker === fence)) fence = fence ? "" : marker;
      } else {
        const heading = value.match(/^#{1,6} (.+)/);
        if (heading) row.className = "heading";
        prose(row, heading ? heading[1] : value, skill);
      }
      fragment.append(row);
    }
    if (i + 1 === line) row.classList.add("match");
  }
  content.replaceChildren(fragment);
  page.focus();
  page.scrollTop = 0;
  $("#content .match")?.scrollIntoView({ block: "center" });
}

async function openFile(skill, path, line) {
  if (!valid(skill, path)) return;
  const ticket = ++readId;
  selected = { id: skill.id, path };
  document.body.classList.add("reading");
  $("#welcome").hidden = true;
  $("#tools").hidden = page.hidden = false;
  $("#guide").disabled = path === "SKILL.md";
  $("#file").textContent = skill.id + (path === "SKILL.md" ? "" : " / " + path);
  refs.open = false;
  refs.hidden = !skill.references.length;
  refs.querySelector("summary").textContent =
    "References · " + skill.references.length;
  refs
    .querySelector("div")
    .replaceChildren(
      ...skill.references.map((p) =>
        pathButton(p, p.slice("references/".length)),
      ),
    );
  content.replaceChildren();
  page.scrollTop = 0;
  markCurrent();
  const message = $("#reader-error");
  message.textContent = "Opening…";
  try {
    const data = await request("/read", { id: skill.id, path });
    if (ticket !== readId) return;
    if (data.id !== skill.id || data.path !== path)
      throw Error("File changed. Reload to retry.");
    message.textContent = "";
    display(data.text, skill, line);
  } catch (e) {
    if (ticket === readId) message.textContent = e.message;
  }
}
function back() {
  document.body.classList.remove("reading");
  refs.open = false;
  (results.querySelector("[aria-current]") || input).focus();
}
$("#back").onclick = back;
$("#reader").onclick = (e) => {
  const b = e.target.closest("button[data-path]");
  if (b) openFile(catalog.get(selected.id), b.dataset.path);
};
input.oninput = () => search();
filter.onchange = () => {
  category = filter.value;
  search();
};
document.onkeydown = (e) => {
  if (e.metaKey || e.ctrlKey || e.altKey) return;
  if (e.key === "Enter" && e.target === input) search(true);
  if (e.key === "/" && e.target !== input) {
    e.preventDefault();
    back();
    input.focus();
  } else if (e.key === "Escape" && e.target !== input) {
    if (refs.open) refs.open = false;
    else back();
  }
};
request()
  .then((data) => {
    revision = data.revision;
    $("#revision").textContent = revision.slice(0, 9);
    $("#revision").title = revision;
    const groups = new Set();
    let total = 0;
    for (const skill of data.skills) {
      catalog.set(skill.id, skill);
      total += skill.references.length;
      groups.add(skill.category);
    }
    for (const name of groups) filter.append(node("option", name));
    $("#total").textContent =
      count(catalog.size, "skill") + " · " + count(total, "reference");
    input.disabled = false;
    search();
  })
  .catch((e) => {
    $("#status").textContent = e.message;
  });
