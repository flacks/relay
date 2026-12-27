"use strict";
// One private download per visit. All navigation and queries stay in this tab.
const $ = (s) => document.querySelector(s);
function node(tag, text, cls) {
  const n = document.createElement(tag);
  if (text != null) n.textContent = text;
  if (cls) n.className = cls;
  return n;
}
function link(text, href, cls) {
  const a = node("a", text, cls);
  a.href = href;
  return a;
}
function highlight(target, line, q) {
  const offset = q ? line.toLowerCase().indexOf(q) : -1;
  if (offset < 0) target.textContent = line;
  else
    target.append(
      line.slice(0, offset),
      node("mark", line.slice(offset, offset + q.length)),
      line.slice(offset + q.length),
    );
}
function drawer(open) {
  document.body.classList.toggle("browsing", open);
  $("#toggle").setAttribute("aria-expanded", String(open));
  $("#toggle").textContent = open ? "Close" : "Browse";
}
// Preserve the original text. Search marks take precedence over token colors.
function paint(row, line, language, q) {
  if (!language || (q && line.toLowerCase().includes(q))) {
    highlight(row, line, q);
    return;
  }
  if (line.trimStart().startsWith(language === "py" ? "#" : "//")) {
    row.append(node("span", line, "comment"));
    return;
  }
  let start = 0;
  const tokens =
    /"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|\b(?:fn|let|if|else|pub|return|def|elif|for|while|from|import|in|true|false|True|False|None|const|function|struct|namespace|continue|break|async|await|try|catch|except|with|class|assert|raise)\b/g;
  for (const match of line.matchAll(tokens)) {
    const token = match[0];
    row.append(
      line.slice(start, match.index),
      node("span", token, /^["']/.test(token) ? "literal" : "keyword"),
    );
    start = match.index + token.length;
  }
  row.append(line.slice(start));
}

function show({ revision, files, routes, history: commits }) {
  const paths = new Map(files.map((f) => [f.path, f.text]));
  const prefix = "#" + revision + "/";
  const goto = (path, n = 1) =>
    prefix + "file/" + encodeURIComponent(path) + "/" + n;
  const step = (r, i = 0) => prefix + "guide/" + (r + 1) + "/" + (i + 1);
  const query = $("#query"),
    items = $("#items"),
    code = $("#source");
  let path = "",
    line = 1,
    log = false;
  $("#revision").textContent = revision.slice(0, 9);
  $("#revision").title = revision;
  $("#toggle").onclick = () =>
    drawer(!document.body.classList.contains("browsing"));

  function markCurrent() {
    for (const a of items.querySelectorAll("a")) {
      const current =
        a.hash === goto(path, line) ||
        (a.classList.contains("filelink") && a.hash === goto(path));
      if (current) a.setAttribute("aria-current", "location");
      else a.removeAttribute("aria-current");
    }
  }
  function list() {
    items.replaceChildren();
    if (log) {
      items.append(node("p", "Paths open the pinned revision.", "hint"));
      for (const c of commits) {
        const group = node("details");
        const head = node("summary");
        head.append(node("code", c.oid.slice(0, 9)), node("span", c.title));
        group.append(head);
        for (const file of c.paths)
          if (paths.has(file)) group.append(link(file, goto(file), "filelink"));
        items.append(group);
      }
    } else {
      const q = query.value.trim().toLowerCase();
      let count = 0,
        prior = null,
        hits = 0;
      for (const f of files) {
        const dir = f.path.slice(0, f.path.lastIndexOf("/") + 1);
        const matches = [];
        if (q) {
          const lines = f.text.split("\n");
          for (let i = 0; i < lines.length; i++) {
            if (!lines[i].toLowerCase().includes(q)) continue;
            if (++hits > 80) continue;
            const a = link(null, goto(f.path, i + 1), "result");
            const excerpt = node("span");
            const at = lines[i].toLowerCase().indexOf(q);
            highlight(
              excerpt,
              lines[i].slice(Math.max(0, at - 36), at + q.length + 75),
              q,
            );
            a.append(node("small", i + 1), excerpt);
            matches.push(a);
          }
          if (!matches.length && !f.path.toLowerCase().includes(q)) continue;
        } else if (prior !== dir) {
          items.append(node("h3", dir || "Root"));
          prior = dir;
        }
        const a = link(null, goto(f.path), "filelink");
        const label = node("span");
        highlight(label, q ? f.path : f.path.slice(dir.length), q);
        a.append(label);
        items.append(a, ...matches);
        count++;
      }
      if (!count)
        items.append(node("p", "No matching files or lines.", "hint"));
      else if (hits > 80)
        items.prepend(
          node("p", "Showing 80 lines. Refine your search for more.", "hint"),
        );
    }
    markCurrent();
  }
  function tab(history) {
    log = history;
    $("#files").setAttribute("aria-pressed", String(!log));
    $("#log").setAttribute("aria-pressed", String(log));
    query.hidden = log;
    list();
    items.scrollTop = 0;
  }
  $("#files").onclick = () => tab(false);
  $("#log").onclick = () => tab(true);
  query.oninput = () => {
    list();
    items.scrollTop = 0;
  };
  items.onclick = (e) => {
    const a = e.target.closest("a");
    if (a?.hash === location.hash) open();
    else if (a) drawer(false);
  };
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") drawer(false);
    if (
      e.key === "/" &&
      e.target !== query &&
      !e.ctrlKey &&
      !e.metaKey &&
      !e.altKey
    ) {
      e.preventDefault();
      if ($("#toggle").offsetWidth) drawer(true);
      tab(false);
      query.focus();
    }
  });
  function guide(r, i) {
    const { steps } = routes[r],
      here = steps[i];
    $("#stops").replaceChildren(
      ...steps.map((s, k) => {
        const a = link(null, step(r, k), "stop");
        if (i === k) a.setAttribute("aria-current", "step");
        a.append(
          node("b", "0" + (k + 1)),
          node("strong", s.name),
          node("small", s.path),
        );
        return a;
      }),
    );
    $("#which").textContent = here.name;
    $("#why").textContent = here.note;
    $("#prev").disabled = i === 0;
    $("#next").disabled = i + 1 === steps.length;
    $("#prev").onclick = () => (location.hash = step(r, i - 1));
    $("#next").onclick = () => (location.hash = step(r, i + 1));
    return here;
  }
  function open() {
    drawer(false);
    const hash = location.hash || step(0);
    const parts = hash.split("/");
    const r = Number(parts[2]) - 1,
      i = Number(parts[3]) - 1;
    const valid = hash.startsWith(prefix) && parts.length === 4;
    const isGuide = valid && parts[1] === "guide" && routes[r]?.steps[i];
    $("#guides").replaceChildren(
      ...routes.map((route, index) => {
        const a = link(route.name, step(index), "route");
        if (isGuide && index === r) a.setAttribute("aria-current", "true");
        return a;
      }),
    );
    $("#map").hidden = !isGuide;
    $("#notice").hidden = true;
    if (isGuide) ({ path, line } = guide(r, i));
    else {
      path =
        valid && parts[1] === "file"
          ? files.find((f) => encodeURIComponent(f.path) === parts[2])?.path
          : "";
      line = i + 1;
    }
    const text = paths.get(path);
    const lines = text?.split("\n") || [];
    if (lines.at(-1) === "") lines.pop();
    if (!Number.isInteger(line) || line < 1 || line > lines.length) {
      $("#notice").hidden = false;
      $("#notice").textContent =
        "This link does not match the loaded snapshot. Choose a walkthrough or open a file.";
      $("#path").textContent = "Source unavailable";
      $("#line").removeAttribute("href");
      $("#line").textContent = $("#size").textContent = "";
      code.replaceChildren();
      markCurrent();
      return;
    }
    $("#path").textContent = path;
    $("#line").href = goto(path, line);
    $("#line").textContent = "L" + line;
    $("#line").title = "Direct link to this line";
    $("#size").textContent = lines.length + " lines";
    const q = log || isGuide ? "" : query.value.trim().toLowerCase();
    const fragment = document.createDocumentFragment();
    const language = path.match(/\.(blood|py|c?js)$/)?.[1];
    for (const [index, value] of lines.entries()) {
      const row = node("span", null, index + 1 === line ? "target" : "");
      row.dataset.line = index + 1;
      paint(row, value, language, q);
      const gutter = link(null, goto(path, index + 1), "gutter");
      gutter.dataset.line = index + 1;
      gutter.setAttribute("aria-label", "Link to line " + (index + 1));
      gutter.tabIndex = index + 1 === line ? 0 : -1;
      row.prepend(gutter);
      fragment.append(row);
      if (index + 1 < lines.length) fragment.append("\n");
    }
    code.replaceChildren(fragment);
    align();
    markCurrent();
  }
  function align() {
    const target = code.querySelector(".target");
    if (target && code.clientHeight)
      code.scrollTop = target.offsetTop - Math.min(86, code.clientHeight * 0.2);
  }
  window.addEventListener("resize", align);
  list();
  open();
  window.addEventListener("hashchange", open);
}
fetch("/api/source")
  .then((r) => {
    if (!r.ok) throw Error();
    return r.json();
  })
  .then(show)
  .catch(() => {
    $("#path").textContent = "Snapshot unavailable. Reopen the board to retry.";
  });
