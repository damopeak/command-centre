// Must-action list (nag.py, user 8 Nov 2026): "keep reminding me, be annoying ... put it in big on the dashboard,
// somewhere i have to action it ... in all the days leading up".
// - Home: the full list, big, at the top of the page.
// - Every other page: a red bar with the counts that opens the same list.
// - A pop-up over the whole dashboard when anything urgent is open. "Remind me in 1 hour" is the only way to close it
//   without dealing with the items, and it comes back after that hour (and on every new day).
// - The browser tab title shows the count.
(() => {
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const store = {
    get(k) { try { return localStorage.getItem(k); } catch { return null; } },
    set(k, v) { try { localStorage.setItem(k, v); } catch {} },
  };
  const BASE_TITLE = document.title;
  let data = null, open = false, busy = false;

  async function load() {
    try {
      const r = await fetch("/api/nag", { cache: "no-store" });
      if (!r.ok) throw new Error(r.status);
      data = await r.json();
    } catch { if (!data) data = null; }
    draw();
  }

  async function act(action, keys, extra = {}) {
    if (busy) return;
    busy = true;
    try {
      const r = await fetch("/api/nag/" + action, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify(Object.assign({ keys }, extra)),
      });
      const j = await r.json();
      if (j && j.items) data = j;
    } catch {}
    busy = false;
    draw();
  }

  const isHome = () => { const h = location.hash.slice(1).split("?")[0]; return !h || h === "overview"; };

  function row(g, compact) {
    const keys = esc(g.keys.join(","));
    const links = (g.links || []).map((l) =>
      `<a class="btn" href="${esc(l.url)}"${/^https?:/.test(l.url) ? ' target="_blank" rel="noopener"' : ""} title="${esc(l.account)}">${esc(l.label)}</a>`).join("");
    const meta = [g.who, g.account, g.daysOnList >= 1 ? `on your list ${g.daysOnList} day${g.daysOnList === 1 ? "" : "s"}` : "added today",
      g.sources.length > 1 ? "found in " + g.sources.join(" + ") : ""].filter(Boolean).map(esc).join(" · ");
    if (compact) {
      return `<div class="nag-mini lvl-${esc(g.level)}${g.snoozedUntil ? " snoozed" : ""}">
        <span class="nag-mini-badge">${esc(g.label)}</span>
        <span class="nag-mini-title">${esc(g.title)}${g.todo ? ` <span class="nag-mini-todo">· ${esc(g.todo)}</span>` : ""}</span>
        <span class="nag-mini-btns">${links}<button class="btn nag-done" data-nag="done" data-keys="${keys}">✓ Done</button>
        <button class="btn ghost" data-nag="notneeded" data-keys="${keys}">Not needed</button></span>
      </div>`;
    }
    return `<div class="nag-row lvl-${esc(g.level)}${g.snoozedUntil ? " snoozed" : ""}">
      <div class="nag-badge">${esc(g.label)}</div>
      <div class="nag-main">
        <div class="nag-title">${esc(g.title)}</div>
        ${g.todo ? `<div class="nag-todo">👉 ${esc(g.todo)}</div>` : ""}
        <div class="nag-meta">${meta}${g.snoozedUntil ? ` · <b>snoozed until ${esc(g.snoozedUntil.slice(11, 16))}</b>` : ""}</div>
      </div>
      <div class="nag-actions">
        ${links}
        <button class="btn nag-done" data-nag="done" data-keys="${keys}">✓ Done</button>
        <button class="btn" data-nag="snooze" data-keys="${keys}">Snooze 2h</button>
        <button class="btn ghost" data-nag="notneeded" data-keys="${keys}">Not needed</button>
      </div>
    </div>`;
  }

  function panel(full) {
    const items = data.items || [];
    const c = data.counts || {};
    const loud = items.filter((g) => g.loud && !g.snoozedUntil);
    const snoozed = items.filter((g) => g.snoozedUntil);
    const week = items.filter((g) => !g.loud && !g.snoozedUntil && g.level !== "later");
    const later = items.filter((g) => !g.loud && !g.snoozedUntil && g.level === "later");
    const bits = [c.overdue ? `<b>${c.overdue}</b> overdue` : "", c.today ? `<b>${c.today}</b> due today` : "",
      c.replies ? `<b>${c.replies}</b> waiting for your reply` : "", `<b>${items.length}</b> open`].filter(Boolean).join(" · ");
    const done = (data.done || []);
    return `<section class="nag-panel${loud.length ? " hot" : ""}">
      <div class="nag-head">
        <div>
          <div class="nag-h1">🚨 You need to action ${items.length === 1 ? "this" : "these"} <span class="nag-count">${items.length}</span></div>
          <div class="nag-sub">${bits}. Each one stays here every day until you press Done. An email that only needs a reply clears itself once you've replied.</div>
        </div>
        ${full ? "" : `<button class="btn" data-nag-toggle>Hide</button>`}
      </div>
      ${loud.length ? `<div class="nag-list">${loud.map((g) => row(g)).join("")}</div>` : `<div class="nag-clear">Nothing urgent right now. The items below are coming up.</div>`}
      ${week.length ? `<div class="nag-sec">This week</div><div class="nag-list">${week.map((g) => row(g)).join("")}</div>` : ""}
      ${later.length ? `<div class="nag-sec">Coming up · still here every day until done</div><div class="nag-minis">${later.map((g) => row(g, true)).join("")}</div>` : ""}
      ${snoozed.length ? `<div class="nag-sec">Snoozed · back within 2 hours</div><div class="nag-minis">${snoozed.map((g) => row(g, true)).join("")}</div>` : ""}
      ${done.length ? `<details class="nag-donebox"><summary>Done in the last day (${done.length})</summary>${done.map((d) =>
        `<div class="nag-doneitem"><span>✓ ${esc(d.title)} <span class="cell-sub">· ${esc(d.why === "replied" ? "you replied" : d.why)} ${esc((d.at || "").slice(11, 16))}</span></span>
         <button class="btn ghost" data-nag="undo" data-keys="${esc(d.key)}">Undo</button></div>`).join("")}</details>` : ""}
      ${(data.errors || []).length ? `<div class="nag-err">${data.errors.map(esc).join("<br>")}</div>` : ""}
    </section>`;
  }

  function bar() {
    const c = data.counts || {};
    const items = data.items || [];
    const loud = items.filter((g) => g.loud && !g.snoozedUntil);
    const top = loud[0] || items[0];
    return `<button class="nag-bar${loud.length ? " hot" : ""}" data-nag-toggle>
      <span class="nag-bar-icon">🚨</span>
      <span class="nag-bar-text"><b>${items.length} thing${items.length === 1 ? "" : "s"} need you</b>${c.overdue ? ` · ${c.overdue} overdue` : ""}${c.today ? ` · ${c.today} due today` : ""}${c.replies ? ` · ${c.replies} replies owed` : ""}
        ${top ? `<span class="nag-bar-top">${esc(top.label)}: ${esc(top.title)}</span>` : ""}</span>
      <span class="btn">Show them</span>
    </button>`;
  }

  // ---------- The pop-up ----------
  function overlayDue(loud) {
    if (!loud.length) return false;
    const next = Number(store.get("cc-nag-next") || 0);
    const day = store.get("cc-nag-day");
    const today = new Date().toDateString();
    if (day !== today) return true;   // first open of a new day: always
    return Date.now() >= next;
  }

  function overlay() {
    let el = document.getElementById("nagOverlay");
    const items = (data && data.items) || [];
    const loud = items.filter((g) => g.loud && !g.snoozedUntil);
    if (!overlayDue(loud)) { if (el) el.remove(); return; }
    if (!el) {
      el = document.createElement("div");
      el.id = "nagOverlay";
      el.className = "nag-overlay";
      document.body.appendChild(el);
    }
    el.innerHTML = `<div class="nag-modal" role="dialog" aria-modal="true" aria-label="Things you need to action">
      <div class="nag-h1">🚨 Before you carry on: ${loud.length} thing${loud.length === 1 ? "" : "s"} need${loud.length === 1 ? "s" : ""} you</div>
      <div class="nag-sub">Press Done once you've dealt with each one. This comes back every hour until they're cleared.</div>
      <div class="nag-list">${loud.map((g) => row(g)).join("")}</div>
      <div class="nag-modal-foot"><button class="btn" data-nag-later>Remind me in 1 hour</button></div>
    </div>`;
  }

  function draw() {
    const host = document.getElementById("nag");
    if (!host) return;
    if (!data || !data.configured || !(data.items || []).length) {
      host.innerHTML = "";
      document.title = BASE_TITLE;
      const el = document.getElementById("nagOverlay");
      if (el) el.remove();
      return;
    }
    const loud = data.items.filter((g) => g.loud && !g.snoozedUntil).length;
    document.title = (loud ? `(${loud}) 🚨 ` : `(${data.items.length}) `) + BASE_TITLE;
    host.innerHTML = isHome() || open ? panel(isHome()) : bar();
    overlay();
  }

  document.addEventListener("click", (e) => {
    const b = e.target.closest("[data-nag]");
    if (b) {
      e.preventDefault();
      const keys = (b.dataset.keys || "").split(",").filter(Boolean);
      const a = b.dataset.nag;
      if (a === "done") act("done", keys, { why: "done" });
      else if (a === "notneeded") act("done", keys, { why: "not needed" });
      else if (a === "snooze") act("snooze", keys, { hours: 2 });
      else if (a === "undo") act("undo", keys);
      return;
    }
    if (e.target.closest("[data-nag-toggle]")) { open = !open; draw(); if (open) document.getElementById("nag").scrollIntoView({ behavior: "smooth", block: "start" }); return; }
    if (e.target.closest("[data-nag-later]")) {
      store.set("cc-nag-next", String(Date.now() + 3600e3));
      store.set("cc-nag-day", new Date().toDateString());
      const el = document.getElementById("nagOverlay");
      if (el) el.remove();
    }
  });
  window.addEventListener("hashchange", () => { open = false; draw(); });
  document.addEventListener("visibilitychange", () => { if (!document.hidden) load(); });

  load();
  setInterval(load, 60e3);
  setInterval(() => { if (data) overlay(); }, 60e3);   // the hour runs out while the page is open
})();
