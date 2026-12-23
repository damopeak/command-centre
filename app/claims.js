// Claims dashboard (23 Oct 2026): the user's own ReclaimHQ, in the Command Centre's dark look.
// Tabs: Overview · Claims · Leak detector · Stock + removals · Claude (case assistant) · Scorecard.
// Data: /api/claims (claims_hub.py); the assistant and the form fill-in: /api/claims/chat, /api/claims/file (claims_ai.py).
// app.js calls installClaims() with its helpers just before the first render.
// Data calls retry a few times, so a request dropped over Wi-Fi or Tailscale (the Mac) doesn't leave a tab on "Loading…" until its next refresh
async function getJSON(url) {
  for (let i = 0; ; i++) {
    try {
      const r = await fetch(url);
      if (r.status >= 500 && i < 3) throw new Error("HTTP " + r.status);
      return await r.json();
    } catch (e) {
      if (i >= 3) throw e;
      await new Promise((res) => setTimeout(res, [1500, 4000, 10000][i]));
    }
  }
}
window.installClaims = (cc) => {
  const { views, render, icon, gbp, esc, kpi, pageHead, deferred, D, I } = cc;
  const $ = (s, el = document) => el.querySelector(s);
  const IC = {
    spark: '<path d="M12 3v4M12 17v4M3 12h4M17 12h4M6 6l2.5 2.5M15.5 15.5 18 18M6 18l2.5-2.5M15.5 8.5 18 6"/>',
    send: '<path d="m4 12 16-8-6 16-3-7z"/>',
    copy: '<rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V5a1 1 0 0 0-1-1H5a1 1 0 0 0-1 1v10a1 1 0 0 0 1 1h3"/>',
    check: '<path d="m5 12 5 5 9-10"/>',
    back: '<path d="M15 6l-6 6 6 6"/>',
    search: '<circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/>',
    mail: '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="m3 7 9 6 9-6"/>',
    leak: '<path d="M12 3s6 6.5 6 11a6 6 0 0 1-12 0c0-4.5 6-11 6-11z"/>',
  };
  Object.keys(IC).forEach((k) => { if (!I[k]) I[k] = IC[k]; });   // so kpi() tiles can use them too
  const ic = (n) => icon(n);

  // ---------- State ----------
  const S = { tab: "overview", filter: "To file", q: "", type: "", open: null, leakKind: "All", remFilter: "To tick", remOpen: {},
    stockFilter: "Flagged", stockQ: "", stockN: 50, chatKey: null, chatQ: "", ev: {}, evOpen: {}, mailOpen: {} };
  try { Object.assign(S, JSON.parse(localStorage.getItem("cc-claims") || "{}"), { open: null, ev: {}, evOpen: {}, mailOpen: {}, remOpen: {} }); } catch {}
  const keep = () => { try { localStorage.setItem("cc-claims", JSON.stringify({ tab: S.tab, filter: S.filter, leakKind: S.leakKind, remFilter: S.remFilter, stockFilter: S.stockFilter, chatKey: S.chatKey })); } catch {} };
  const chats = {}, drafts = {};
  let focusChat = null;
  D.claimsHub = { loading: true };

  // ---------- Small helpers ----------
  const H = () => D.claimsHub || {};
  const claimByKey = (k) => (H().claims || []).find((c) => c.key === k);
  const dmy = (s) => s ? new Date(String(s).slice(0, 10) + "T12:00:00").toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" }) : "—";
  const dm = (s) => s ? new Date(String(s).slice(0, 10) + "T12:00:00").toLocaleDateString("en-GB", { day: "numeric", month: "short" }) : "—";
  const n0 = (v) => (v === null || v === undefined || v === 0) ? '<span class="cell-sub">0</span>' : v;
  const STAGE = { found: ["To file", "amber"], filed: ["Filed", "blue"], paid: ["Paid", "green"], refused: ["Refused", "red"], closed: ["Closed", "muted"] };
  const COST_TYPES = new Set(["Lost inbound", "Lost in warehouse", "Damaged in warehouse", "Disposed against your settings", "Removal not shipped",
    "Removal short", "Removal not delivered"]);   // Amazon pays the sourcing cost on file for these
  const TYPE_TINT = { "Lost inbound": "red", "Lost in warehouse": "red", "Damaged in warehouse": "amber", "Not returned": "amber", "Wrong item returned": "amber",
    "Carrier-damaged return": "amber", Underpaid: "blue", "Disposed against your settings": "red", "Removal not shipped": "red", "Removal short": "red",
    "Removal not delivered": "red" };
  const thumb = (img, ico = "shield", tint = "accent") => img ? `<img class="cl-thumb" src="${esc(img)}" alt="" loading="lazy">` : `<span class="cl-thumb tint-${tint}">${ic(ico)}</span>`;
  const urgencyTint = (d) => d === null || d === undefined ? "muted" : d <= 7 ? "red" : d <= 14 ? "amber" : "blue";
  function deadlineChip(c) {
    if (c.stage === "paid") return `<span class="chip tint-green">Paid ${dm(c.paid && c.paid.date)}</span>`;
    if (c.stage === "closed") return '<span class="cell-sub">—</span>';
    if (c.window === "soon") return `<span class="chip tint-muted">Opens in ${c.opensIn}d</span>`;
    if (c.daysLeft === null || c.daysLeft === undefined) return '<span class="cell-sub">—</span>';
    if (c.daysLeft < 0) return `<span class="chip tint-muted">Closed ${-c.daysLeft}d ago</span>`;
    return `<span class="chip tint-${c.stage === "found" ? urgencyTint(c.daysLeft) : "muted"}">${c.daysLeft === 0 ? "Last day" : c.daysLeft + "d left"}</span>`;
  }
  function stepper(c, wide) {
    const end = c.stage === "refused" ? ["Refused", "red", c.refusedAt] : ["Paid", "green", c.paid && c.paid.date];
    const steps = [["Found", "amber", c.firstSeen || c.date], ["Filed", "blue", c.filedAt], end];
    const at = { found: 0, filed: 1, paid: 2, refused: 2, closed: 0 }[c.stage] ?? 0;
    return `<div class="cl-steps ${wide ? "wide" : ""}">${steps.map(([l, t, d], i) => `
      <div class="cl-step ${i <= at ? "on tint-" + t : ""}"><i></i><span>${l}${wide && d && i <= at ? `<em>${/^\d{4}-/.test(d) ? dm(d) : esc(d)}</em>` : ""}</span></div>`).join('<b></b>')}</div>`;
  }
  async function post(url, body) {
    try { return await (await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) })).json(); }
    catch (e) { return { ok: false, error: String(e) }; }
  }
  const md = (t) => {   // the assistant's light markdown: headings, bold, bullets, numbered lists, drafts
    const parts = String(t || "").replace(/^\s*\[\[CHIPS:.*\]\]\s*$/m, "").split(/^--- DRAFT ---\s*$([\s\S]*?)^--- END ---\s*$/m);
    return parts.map((p, i) => i % 2 ? draftBox(p.trim())
      : esc(p.replace(/\n{2,}(?=[ \t]*(?:[-•*]|\d+[.)]) )/g, "\n")).replace(/\*\*(.+?)\*\*/g, "<b>$1</b>").replace(/`([^`]+)`/g, "<code>$1</code>")
        .split(/\n{2,}/).map((blk) => {
          const lines = blk.split("\n");
          if (lines.every((l) => /^\s*[-•*] /.test(l))) return `<ul>${lines.map((l) => `<li>${l.replace(/^\s*[-•*] /, "")}</li>`).join("")}</ul>`;
          if (lines.every((l) => /^\s*\d+[.)] /.test(l))) return `<ol>${lines.map((l) => `<li>${l.replace(/^\s*\d+[.)] /, "")}</li>`).join("")}</ol>`;
          return `<div class="cl-p">${lines.map((l) => /^#{1,4} /.test(l) ? `<h4>${l.replace(/^#+ /, "")}</h4>`
            : /^\s*[-•*] /.test(l) ? `<div class="cl-li">• ${l.replace(/^\s*[-•*] /, "")}</div>`
            : /^\s*\d+[.)] /.test(l) ? `<div class="cl-li">${l.trim()}</div>` : `<div>${l}</div>`).join("")}</div>`;
        }).join("")).join("");
  };

  // Tarquin-style draft: editable, Copy stays blocked while [DETAIL: ...] placeholders are left
  const gaps = (text) => (String(text).match(/\[DETAIL:[^\]]*\]/g) || []).length;
  function draftBox(text) {
    const n = gaps(text);
    return `<div class="cl-draft"><div class="cl-draft-head"><span>Suggested reply</span><button class="mini-btn" data-cl-copydraft ${n ? "disabled" : ""}>${ic("copy")} Copy suggested reply</button></div>
      <textarea class="cl-draft-ta" rows="${Math.min(14, Math.max(4, text.split("\n").length + 2))}">${esc(text)}</textarea>
      <div class="cl-gaps ${n ? "" : "ok"}">${n ? `${n} detail${n === 1 ? "" : "s"} needed before you send this: replace each [DETAIL: …]` : "Ready to send"}</div></div>`;
  }
  const chipsOf = (text) => { const m = /^\s*\[\[CHIPS:(.*)\]\]\s*$/m.exec(text || ""); return m ? m[1].split("|").map((x) => x.trim()).filter(Boolean).slice(0, 4) : []; };

  // ---------- Page ----------
  const TABS = [["overview", "Overview"], ["claims", "Claims"], ["leaks", "Leak detector"], ["stock", "Stock + removals"], ["claude", "Claude"], ["scorecard", "Scorecard"]];
  views.claims = () => {
    const h = H();
    const toFile = (h.claims || []).filter((c) => c.stage === "found" && c.window === "open").length;
    const sub = h.configured ? `Your own ReclaimHQ, built from Amazon's reports · reports ${esc(h.reportsAt || "—")} · case emails ${esc(h.mailAt || "—")} · updated ${esc(h.updated || "—")}`
      : "Claims, leaks, stock and removals from Amazon's own reports.";
    const counts = { claims: toFile, leaks: (h.leaks || []).length, stock: (h.overview || {}).removalsToTick };
    return `${pageHead("Claims", sub, `<button class="btn" id="clRefresh">${icon("refresh")}Refresh</button><a class="btn" href="https://sellercentral.amazon.co.uk/reportcentral/IDR_PORTAL/1" target="_blank" rel="noopener">${icon("ext")}Seller Central</a>`)}
      <div class="cl-tabs">${TABS.map(([id, l]) => `<button class="${S.tab === id ? "on" : ""}" data-cl-tab="${id}">${id === "claude" ? ic("spark") : ""}${l}${counts[id] ? `<span class="cl-count">${counts[id]}</span>` : ""}</button>`).join("")}</div>
      ${(h.errors || []).slice(0, 3).map((e) => `<div class="banner">${icon("alert")}<span>${esc(e)}</span></div>`).join("")}
      ${h.loading || h.configured === null ? `<div class="card"><div class="empty">Loading your claims…</div></div>` : (TABS_VIEW[S.tab] || TABS_VIEW.overview)()}`;
  };
  const TABS_VIEW = {};

  // ---------- Overview ----------
  TABS_VIEW.overview = () => {
    const h = H(), o = h.overview || {}, todo = h.todo || [];
    const radar = (h.claims || []).filter((c) => c.stage === "found" && c.window === "open" && c.daysLeft !== null && c.daysLeft <= 14);
    const pipe = [["To file", o.toFile, "amber"], ["Not open yet", o.soon, "muted"], ["Filed", o.filed, "blue"], ["Paid", o.paid, "green"], ["Refused", o.refused, "red"], ["Past window", o.past, "muted"]];
    const maxV = Math.max(1, ...pipe.map(([, x]) => (x || {}).value || 0));
    const months = o.months || [];
    return `<div class="grid">
      <div class="span-3">${kpi({ label: "Recovered · 30 days", value: gbp(o.recovered30), foot: o.fromClaims ? `${gbp(o.fromClaims)} from your filed claims` : "all reimbursements", ic: "trend", tint: "green" })}</div>
      <div class="span-3">${kpi({ label: "Recovered · all time", value: gbp(o.recoveredAll), foot: o.recoveredSince ? `since ${dm(o.recoveredSince)} ${String(o.recoveredSince).slice(0, 4)} (Amazon keeps 18 months)` : "", ic: "shield", tint: "accent" })}</div>
      <div class="span-3">${kpi({ label: "Money at risk · 14 days", value: gbp((o.atRisk14 || {}).value), foot: `${(o.atRisk14 || {}).count || 0} claims to file before the window closes`, ic: "alert", tint: "red" })}</div>
      <div class="span-3">${kpi({ label: "Still to claim", value: gbp((o.toFile || {}).value), foot: `${(o.toFile || {}).count || 0} open · ${gbp((o.leaks || {}).value)} more in leaks`, ic: "pound", tint: "amber" })}</div>

      <div class="card span-7 cl-static">
        <div class="card-head"><div><div class="card-title">Do this next</div><div class="card-sub">Everything with a deadline, most urgent first</div></div><span class="chip tint-${todo.length ? "red" : "green"}">${todo.length} to do</span></div>
        ${todoList(todo, 8)}
        ${todo.length > 8 ? `<div class="cl-more"><a class="link" data-cl-tab="claims">See all ${todo.length}</a></div>` : ""}
      </div>
      <div class="card span-5 cl-static cl-radar">
        <div class="card-head"><div><div class="card-title">${ic("alert")} Deadline radar</div><div class="card-sub">${radar.length} claim${radar.length === 1 ? "" : "s"} close within 14 days · ${gbp(radar.reduce((t, c) => t + (c.value || 0), 0))}</div></div><a class="link" data-cl-tab="claims">All claims</a></div>
        ${radar.length ? `<div class="list">${radar.slice(0, 7).map((c) => `
          <a class="list-item cl-row" data-cl-open="${esc(c.key)}">${thumb(c.image)}
            <div class="list-body"><div class="list-title">${esc(c.title || c.sku)}</div><div class="list-meta">${esc(c.type)} · <span class="mono">${esc(c.asin || c.sku || "")}</span></div></div>
            <div class="list-right">${deadlineChip(c)}<div class="cell-sub" style="margin-top:3px">${gbp(c.value)}</div></div></a>`).join("")}</div>` : `<div class="empty">Nothing closes in the next 14 days ✓</div>`}
      </div>

      <div class="card span-4 cl-static">
        <div class="card-head"><div><div class="card-title">Pipeline</div><div class="card-sub">Found → filed → paid</div></div></div>
        <div class="cl-pipe">${pipe.map(([l, x, t]) => `<div class="cl-pipe-row"><span>${l}</span><div class="cl-bar"><i class="tint-${t}" style="width:${Math.max(2, ((x || {}).value || 0) / maxV * 100)}%"></i></div><b>${(x || {}).count || 0}</b><em>${gbp((x || {}).value, 0)}</em></div>`).join("")}</div>
      </div>
      <div class="card span-4 cl-static">
        <div class="card-head"><div><div class="card-title">Leak detector</div><div class="card-sub">Money that isn't claimable yet</div></div><a class="link" data-cl-tab="leaks">Open</a></div>
        <div class="cl-big">${gbp((o.leaks || {}).value)}</div>
        <div class="cell-sub" style="margin-bottom:12px">${(o.leaks || {}).count || 0} leaks · ${gbp((o.leaksSoon || {}).value)} becomes claimable this week</div>
        <div class="list">${(h.leaks || []).slice(0, 3).map((l) => `<div class="list-item">${thumb(l.image, "leak", "amber")}<div class="list-body"><div class="list-title">${esc(l.title || l.sku || l.ref)}</div><div class="list-meta">${esc(l.kind)}${l.opens ? " · claimable " + dm(l.opens) : ""}</div></div><div class="list-right cell-sub">${gbp(l.value)}</div></div>`).join("")}</div>
      </div>
      <div class="card span-4 cl-static">
        <div class="card-head"><div><div class="card-title">Recovered by month</div><div class="card-sub">Every reimbursement Amazon paid · last 12 months</div></div></div>
        ${deferred((w) => bars(months, w))}
      </div>
    </div>`;
  };
  function bars(months, w) {
    const h = 150, pad = 22, max = Math.max(1, ...months.map((m) => m.v)), bw = (w - 8) / Math.max(1, months.length);
    return `<svg viewBox="0 0 ${w} ${h}" width="${w}" height="${h}" style="width:100%;height:${h}px">${months.map((m, i) => {
      const bh = Math.max(1, (Math.max(0, m.v) / max) * (h - pad - 14)), x = 4 + i * bw + bw * 0.18;
      return `<rect x="${x}" y="${h - pad - bh}" width="${bw * 0.64}" height="${bh}" rx="3" fill="var(--accent)" opacity="${i === months.length - 1 ? 1 : 0.55}"><title>${m.label}: ${gbp(m.v)}</title></rect>
        <text x="${x + bw * 0.32}" y="${h - 6}" fill="var(--muted)" font-size="10" text-anchor="middle">${m.label}</text>`;
    }).join("")}</svg>`;
  }
  function todoList(items, limit) {
    if (!items.length) return `<div class="empty">Nothing needs action right now ✓</div>`;
    const icoFor = { file: ["shield", "red"], reply: ["mail", "blue"], removal: ["truck", "amber"], leak: ["leak", "amber"] };
    return `<div class="list">${items.slice(0, limit).map((a) => {
      const [i, t] = icoFor[a.kind] || ["clock", "blue"];
      return `<a class="list-item cl-row" data-cl-todo="${esc(a.kind)}" data-key="${esc(a.key)}">
        ${a.image ? thumb(a.image) : `<span class="cl-thumb tint-${t}">${ic(i)}</span>`}
        <div class="list-body"><div class="list-title">${esc(a.title || "")}</div><div class="list-meta"><b>${esc(a.verb)}</b> · ${esc(a.sub || "")}</div></div>
        <div class="list-right">${a.kind === "reply" ? `<span class="chip tint-blue">New reply</span>` : ""}${a.days != null ? `<span class="chip tint-${urgencyTint(a.days)}">${a.kind === "leak" ? (a.days ? "in " + a.days + "d" : "today") : a.days <= 0 ? "Last day" : a.days + "d left"}</span>` : ""}${a.value != null ? `<div class="cell-sub" style="margin-top:3px">${gbp(a.value)}</div>` : ""}</div></a>`;
    }).join("")}</div>`;
  }
  window.claimsRadar = (limit = 5) => H().todo ? todoList(H().todo, limit) : `<div class="empty">Loading claims…</div>`;
  window.claimsRadarSub = () => { const o = H().overview; return o ? `${gbp((o.atRisk14 || {}).value)} at risk · ${gbp((o.leaks || {}).value)} in leaks` : "Claims & deadlines"; };

  // ---------- Claims ----------
  const FILTERS = {
    "To file": (c) => c.stage === "found" && c.window === "open",
    "Not open yet": (c) => c.stage === "found" && c.window === "soon",
    Filed: (c) => c.stage === "filed",
    Paid: (c) => c.stage === "paid",
    Refused: (c) => c.stage === "refused",
    "Past window": (c) => c.stage === "found" && c.window === "past",
    "Not owed": (c) => c.stage === "closed",
    All: () => true,
  };
  TABS_VIEW.claims = () => {
    if (S.open && claimByKey(S.open)) return claimDetail(claimByKey(S.open));
    const all = H().claims || [];
    const types = [...new Set(all.map((c) => c.type))].sort();
    const q = S.q.trim().toLowerCase();
    const rows = all.filter(FILTERS[S.filter] || FILTERS["To file"]).filter((c) => !S.type || c.type === S.type)
      .filter((c) => !q || [c.title, c.sku, c.asin, c.ref, c.caseId, c.type].some((x) => x && String(x).toLowerCase().includes(q)));
    const val = rows.reduce((t, c) => t + ((c.stage === "paid" ? (c.paid || {}).amount : c.value) || 0), 0);
    const statCards = [["To file", "shield", "amber"], ["Not open yet", "clock", "muted"], ["Filed", "mail", "blue"], ["Paid", "check", "green"], ["Refused", "alert", "red"], ["Past window", "calendar", "muted"]];
    const paidAll = all.filter(FILTERS.Paid).reduce((t, c) => t + ((c.paid || {}).amount || 0), 0);
    return `<div class="cl-stats">${statCards.map(([f, i, t]) => {
        const xs = all.filter(FILTERS[f]);
        return `<button class="cl-stat ${f === S.filter ? "on" : ""}" data-cl-filter="${f}"><div class="cl-stat-head"><span>${f}</span><span class="cl-stat-ic tint-${t}">${ic(i)}</span></div>
          <div class="cl-stat-n">${xs.length}</div><div class="cell-sub">${gbp(xs.reduce((s2, c) => s2 + ((f === "Paid" ? (c.paid || {}).amount : c.value) || 0), 0))}</div></button>`;
      }).join("")}
      <div class="cl-stat cl-stat-rec"><div class="cl-stat-head"><span>Recovered</span><span class="cl-stat-ic tint-green">${ic("pound")}</span></div><div class="cl-stat-n" style="color:var(--green)">${gbp(paidAll)}</div><div class="cell-sub">from claims · ${gbp((H().overview || {}).recovered30)} all reimbursements in 30 days</div></div></div>
    <div class="card flush cl-static">
      <div class="card-head cl-toolbar">
        <div class="row-flex" style="gap:14px"><a class="link" data-cl-filter="All">${S.filter === "All" ? "Showing all claims" : `Showing: ${esc(S.filter)} · show all ${all.length}`}</a>
          <a class="link" data-cl-filter="Not owed" title="Claims the old finder listed that Amazon's own reports show aren't owed">Checked, not owed · ${all.filter(FILTERS["Not owed"]).length}</a></div>
        <div class="row-flex" style="gap:8px">
          <select class="cl-select" id="clType"><option value="">All types</option>${types.map((t) => `<option ${t === S.type ? "selected" : ""}>${esc(t)}</option>`).join("")}</select>
          <label class="cl-search">${ic("search")}<input id="clSearch" placeholder="Product, SKU, order, case…" value="${esc(S.q)}" autocomplete="off"></label>
        </div>
      </div>
      <div class="cl-sum">${rows.length} claim${rows.length === 1 ? "" : "s"} · ${gbp(val)}${S.filter === "Past window" ? " · Amazon's window has closed: late cases sometimes still pay" : S.filter === "Not open yet" ? " · Amazon doesn't accept these yet: each opens on the date shown" : ""}</div>
      <div class="table-wrap"><table class="cl-table">
        <thead><tr><th>Product</th><th>Claim</th><th>Stage</th><th>Deadline</th><th class="num">Amazon cost</th><th class="num">Value</th><th></th></tr></thead>
        <tbody>${rows.map((c) => `<tr class="cl-row" data-cl-open="${esc(c.key)}">
          <td><div class="row-flex">${thumb(c.image)}<div class="cl-prod"><div class="cell-main" title="${esc(c.title || "")}">${esc(c.title || c.sku || "")}</div><div class="cell-sub mono">${esc(c.sku || "")}</div></div></div></td>
          <td><span class="chip tint-${TYPE_TINT[c.type] || "blue"}">${esc(c.type)}</span><div class="cell-sub mono" style="margin-top:3px">${esc(c.ref || "")}${c.caseId ? ` · case ${esc(c.caseId)}` : ""}</div></td>
          <td>${c.stage === "closed" ? '<span class="chip tint-muted">Not owed</span>' : stepper(c)}${c.unread && c.unread.length ? '<div class="cell-sub" style="color:var(--blue)">New reply from Amazon</div>' : c.amazonSays ? `<div class="cell-sub" style="color:var(--red)">${c.amazonSays === "refused" ? "Amazon said no" : "Amazon paid only part"}</div>` : ""}</td>
          <td>${deadlineChip(c)}</td>
          <td class="num">${costCell(c)}</td>
          <td class="num"><b>${gbp(c.stage === "paid" ? (c.paid || {}).amount : c.value)}</b>${c.units ? `<div class="cell-sub">${c.units} unit${c.units === 1 ? "" : "s"}</div>` : ""}</td>
          <td class="num"><button class="mini-btn">Open</button></td></tr>`).join("") || `<tr><td colspan="7" class="cell-sub" style="text-align:center;padding:30px">Nothing here</td></tr>`}</tbody></table></div>
    </div>`;
  };
  // Amazon's sourcing cost on file for the claim's FNSKU (what a pre-order claim pays per unit)
  function costCell(c) {
    const k = c.cost || {};
    if (!COST_TYPES.has(c.type) && c.type !== "Underpaid") return '<span class="cell-sub" title="Customer-order claims pay the refund minus fees and VAT">refund-based</span>';
    if (k.amazonCost == null) return '<span class="cell-sub" title="Not read from Seller Central yet">not read</span>';
    return `<div>${gbp(k.amazonCost)}</div><span class="chip tint-${k.accepted ? "green" : "amber"}" title="${esc(k.source || "")}">${k.accepted ? "accepted" : "estimate"}</span>`;
  }

  function claimDetail(c) {
    const busy = (H().assistantBusy || {})[c.key] || ((chats[c.key] || {}).live || {}).kind;
    const ev = S.ev[c.key];
    if (!ev) loadEvidence(c.key);
    const emails = (ev && ev.emails) || [];
    const evRows = ev && ev.rows ? Object.entries(ev.rows).filter(([, r]) => r && (Array.isArray(r) ? r.length : true)) : [];
    const canFile = (c.stage === "found" || c.stage === "refused") && !c.gone;
    return `<a class="link cl-back" data-cl-back>${ic("back")} All claims</a>
    <div class="grid">
      <div class="card span-12 cl-static cl-head">
        <div class="row-flex" style="align-items:flex-start;gap:16px">
          ${c.image ? `<img class="cl-hero-img" src="${esc(c.image)}" alt="">` : `<span class="cl-hero-img tint-accent">${ic("shield")}</span>`}
          <div style="flex:1;min-width:0">
            <div class="row-flex" style="gap:8px;flex-wrap:wrap"><span class="chip tint-${TYPE_TINT[c.type] || "blue"}">${esc(c.type)}</span><span class="chip tint-${(STAGE[c.stage] || [])[1]}">${(STAGE[c.stage] || [c.stage])[0]}</span>${c.window === "past" && c.stage === "found" ? '<span class="chip tint-muted">Past window</span>' : ""}${c.proactive ? '<span class="chip tint-blue">Amazon opened a case itself</span>' : ""}</div>
            <h2 class="cl-title">${esc(c.title || c.sku)}</h2>
            <div class="cell-sub mono">SKU ${esc(c.sku || "—")} · ASIN ${esc(c.asin || "—")}${c.fnsku ? " · FNSKU " + esc(c.fnsku) : ""} · ref ${esc(c.ref || "—")}${c.caseId ? ` · case ${esc(c.caseId)}${c.caseFrom === "email" ? " (from Amazon's email)" : ""}` : ""}</div>
          </div>
          <div class="cl-hero-v"><div class="cl-big">${gbp(c.stage === "paid" ? (c.paid || {}).amount : c.value)}</div><div class="cell-sub">${c.stage === "paid" ? `paid · claimed ${gbp(c.value)}` : `${c.units || "?"} unit${c.units === 1 ? "" : "s"}${c.unitCost ? ` × ${gbp(c.unitCost)}` : ""}`}</div><div style="margin-top:6px">${deadlineChip(c)}</div></div>
        </div>
        ${c.stage === "closed" ? `<div class="banner" style="margin:16px 0 0">${icon("alert")}<span>${esc(c.closedWhy || "Closed")}</span>${c.dismissed ? `<button class="mini-btn" style="margin-left:auto" data-cl-act="undismiss" data-key="${esc(c.key)}">Undo</button>` : ""}</div>` : stepper(c, true)}
      </div>

      <div class="span-7 cl-col">
        ${costBox(c)}
        <div class="card cl-static">
          <div class="card-head"><div><div class="card-title">Case text</div><div class="card-sub">Ready to paste · quotes Amazon's own policy</div></div><button class="mini-btn" data-cl-copy="${esc(c.case || "")}">${ic("copy")} Copy</button></div>
          <pre class="cl-case">${esc(c.case || "No case text for this claim.")}</pre>
          <div class="cl-where"><b>Where:</b> ${esc(c.where || "Seller Central > Help > Get support")}</div>
          ${c.needsInvoice ? `<div class="cl-where"><b>Invoice:</b> ${c.invoice ? `<span class="mono">${esc(c.invoice)}</span>` : vatLine(c.vatInvoice) || esc(c.findInvoice || "needed (proof of cost) · not found on this PC yet")}</div>` : ""}
          <div class="cl-actions">
            ${canFile ? `<button class="btn primary" data-cl-file="${esc(c.key)}" ${busy || c.window === "soon" || (c.cost || {}).blocksFiling ? "disabled" : ""} title="${esc((c.cost || {}).why || "")}">${ic("spark")}${busy === "file" ? "Filling the form…" : "File with Claude"}</button>` : ""}
            ${c.stage !== "filed" && c.stage !== "paid" ? `<span class="cl-submitted"><input id="clCase" placeholder="Case ID (optional)" value="${esc(c.caseId || "")}"><button class="btn" data-cl-act="filed" data-key="${esc(c.key)}">${ic("check")}I pressed Submit</button></span>` : ""}
            ${c.stage === "filed" ? `<button class="btn" data-cl-act="refused" data-key="${esc(c.key)}">Amazon refused</button><button class="btn" data-cl-act="unfiled" data-key="${esc(c.key)}">Not filed after all</button>` : ""}
            ${c.stage === "refused" ? `<button class="btn" data-cl-act="reopen" data-key="${esc(c.key)}">Back to filed</button>` : ""}
            ${c.stage === "found" || c.stage === "refused" ? `<button class="btn" data-cl-dismiss="${esc(c.key)}" title="Checked: nothing is owed (it's kept with your reason under Checked, not owed)">Not a claim</button>` : ""}
          </div>
          <div class="cell-sub" style="margin-top:8px">${(c.cost || {}).blocksFiling && canFile ? `<b style="color:var(--amber)">Before filing:</b> ${esc(c.cost.why)}` : c.window === "soon" ? `Amazon accepts this claim from ${dmy(c.opens)}.` : "File with Claude fills the form in your Chrome (new tab) with the invoice attached and stops before Submit: you press Submit."}</div>
        </div>

        <div class="card cl-static">
          <div class="card-head"><div><div class="card-title">Amazon's window</div><div class="card-sub">${esc(c.event ? "Counted from the " + c.event : "")}</div></div>${c.policy ? `<a class="link" href="${esc(c.policy.url)}" target="_blank" rel="noopener">Policy page</a>` : ""}</div>
          ${c.policy ? `<blockquote class="cl-quote">“${esc(c.policy.quote)}”<cite>${esc(c.policy.name)}</cite></blockquote>` : ""}
          <div class="cl-facts">
            <div><span>Event</span><b>${dmy(c.date)}</b></div><div><span>Window opens</span><b>${dmy(c.opens)}</b></div><div><span>Window closes</span><b>${dmy(c.closes)}</b></div>
            <div><span>First found</span><b>${dmy(c.firstSeen)}</b></div><div><span>Filed</span><b>${c.filedAt ? (/^\d{4}-/.test(c.filedAt) ? dmy(c.filedAt) : esc(c.filedAt)) : "—"}</b></div><div><span>${c.stage === "refused" ? "Refused" : "Paid"}</span><b>${c.stage === "refused" ? dmy(c.refusedAt) : c.paid ? `${gbp(c.paid.amount)} · ${dm(c.paid.date)}` : "—"}</b></div>
          </div>
          ${c.note ? `<div class="cell-sub" style="margin-top:10px">${esc(c.note)}</div>` : ""}
        </div>

        <div class="card cl-static">
          <div class="card-head"><div><div class="card-title">Amazon's replies</div><div class="card-sub">Seller Support emails from your inboxes, matched by case ID or reference</div></div><span class="chip tint-${emails.length ? "blue" : "muted"}">${(c.emails || []).length}</span></div>
          ${!ev ? `<div class="cell-sub">Loading…</div>` : emails.length ? `<div class="list">${emails.slice().reverse().map((m) => `
            <div class="list-item cl-mail ${S.mailOpen[m.id] ? "open" : ""}" data-cl-mail="${esc(m.id)}">
              <span class="cl-thumb tint-${{ paid: "green", refused: "red", "part paid": "amber", "needs info": "amber" }[m.verdict] || "blue"}">${ic("mail")}</span>
              <div class="list-body"><div class="list-title">${esc(m.subject || "(no subject)")}</div><div class="list-meta">${esc(m.date || "")} · ${esc(m.account || "")} · <b>${esc(m.verdict || "reply")}</b></div>
                ${S.mailOpen[m.id] ? `<div class="cl-mail-body">${esc(m.body || "")}</div>` : ""}</div></div>`).join("")}</div>
            <div class="cl-actions"><button class="mini-btn" data-cl-ask="${esc(c.key)}" data-q="Explain Amazon's latest reply on this case in plain words: what they decided and why, then what I should do next. If it's a refusal or partial payment, draft a rebuttal.">${ic("spark")} Ask Claude to explain the latest reply</button>
            ${c.unread && c.unread.length ? `<button class="mini-btn" data-cl-seen="${esc(c.key)}">Mark read</button>` : ""}</div>`
          : `<div class="cell-sub">No emails about this claim yet.</div>`}
        </div>

        <div class="card cl-static">
          <div class="card-head"><div><div class="card-title">Evidence</div><div class="card-sub">Amazon's own rows behind this claim</div></div></div>
          ${!ev ? `<div class="cell-sub">Loading…</div>` : evRows.length ? evRows.map(([name, r]) => `
            <div class="cl-ev"><a class="link" data-cl-ev="${esc(name)}">${S.evOpen[name] ? "▾" : "▸"} ${esc(name)} <span class="cell-sub">(${Array.isArray(r) ? r.length : 1})</span></a>
            ${S.evOpen[name] ? evTable(Array.isArray(r) ? r : [r]) : ""}</div>`).join("") : `<div class="cell-sub">No rows found.</div>`}
        </div>

        <div class="card cl-static">
          <div class="card-head"><div class="card-title">Your notes</div><span class="cell-sub" id="clNoteSaved"></span></div>
          <textarea class="cl-note" id="clNote" data-key="${esc(c.key)}" placeholder="Anything to remember about this case (saved automatically)">${esc(c.userNote || "")}</textarea>
        </div>
      </div>

      <div class="span-5 cl-col"><div class="cl-sticky">${chatPanel(c.key, c)}</div></div>
    </div>`;
  }
  function vatLine(v) {   // the VAT chaser's status for this claim's purchase (every non-Amazon order is chased)
    if (!v) return "";
    const who = `${esc(v.supplier || "the shop")}${v.order ? ` order <span class="mono">${esc(v.order)}</span>` : ""}`;
    return {
      requested: `VAT invoice requested from ${who} on ${dm(v.requestedAt)}${v.contact ? ` (${esc(v.contact)})` : ""}: waiting for their reply`,
      reminded: `VAT invoice requested from ${who}, reminded ${dm(v.remindedAt)}: waiting for their reply`,
      waiting: `${who}: the VAT chaser checks your inboxes then requests the invoice on its next run`,
      "would send": `${who}: VAT invoice request queued for the next run`,
      "needs ok": `${who}: VAT invoice request queued for the next run`,
      "no contact": `${who}: no shop email address found, so the invoice can't be requested by email: download it from the shop's order page`,
      "bad address": `${who}: the request went to ${esc(v.badContact || "an address")} that doesn't take mail: download it from the shop's order page or find their real email`,
      replied: `${who}: the shop wrote back${v.reply ? ` (${esc(v.reply.from)}: ${esc(v.reply.subject)})` : ""}: read it before anything else goes to them`,
      "wrong account": `${who}: the order is on ${esc((v.orderTo || []).join(", ") || "an email")} which can't send, so nothing was emailed: ask from that email or download it from the shop's order page`,
      "invoice link in email": `${who}: the order email has an invoice link: open it and save the PDF`,
      "invoice in email": `${who}: the invoice is in the order email`,
      missing: `${who}: no invoice after a request and a reminder: chase by phone or chat`,
      amazon: `bought on ${who}: download the invoice from the Amazon order page`,
      queued: `${who}: the VAT chaser picks this order up on its next run`,
      unknown: `purchase not matched to an order email yet: tell Claude where you bought it`,
    }[v.status] || `${who}: ${esc(v.status)}`;
  }
  function costBox(c) {
    const k = c.cost || {};
    const pre = COST_TYPES.has(c.type), under = c.type === "Underpaid";
    if (!pre && !under) return `<div class="card cl-static cl-cost"><div class="card-head"><div><div class="card-title">What Amazon pays</div>
      <div class="card-sub">${esc(k.payoutBasis || "")}</div></div></div>
      <div class="cl-facts"><div><span>Amazon's sourcing cost on file</span><b>${k.amazonCost != null ? `${gbp(k.amazonCost)} · ${esc(k.source || "")}` : "not read"}</b></div>
      <div><span>Your cost ex VAT</span><b>${gbp(k.yourCost)}</b></div><div><span>Claim value</span><b>${gbp(c.value)}</b></div></div></div>`;
    const run = H().costsRun || {};
    const confirmed = k.confirmedAt && k.userCost != null;
    const status = k.accepted ? `<span class="chip tint-green">${ic("check")} Accepted</span>` : k.amazonCost != null ? '<span class="chip tint-amber">Amazon estimate</span>' : '<span class="chip tint-muted">Not read</span>';
    return `<div class="card cl-static cl-cost ${k.blocksFiling ? "warn" : ""}">
      <div class="card-head"><div><div class="card-title">Sourcing cost · what you'll be paid</div><div class="card-sub">FNSKU <span class="mono">${esc(k.fnsku || "—")}</span> · ${esc(k.payoutBasis || "")}</div></div>${status}</div>
      <div class="cl-facts">
        <div><span>Amazon's cost on file</span><b>${k.amazonCost != null ? gbp(k.amazonCost) : "—"}</b><em>${esc(k.source || "not read yet")}${k.readAt ? " · read " + dm(k.readAt) : ""}</em></div>
        <div><span>Your cost ex VAT</span><b>${gbp(k.yourCost)}</b><em>from your purchase records</em></div>
        <div><span>${pre ? "Expected payout" : "Expected extra"}</span><b class="${k.accepted || under ? "" : "cl-warn-v"}">${k.payout != null ? gbp(k.payout) : "—"}</b><em>${c.units || "?"} unit${c.units === 1 ? "" : "s"}${pre && k.amazonCost != null && k.yourCost && k.amazonCost < k.yourCost ? ` · ${gbp((k.yourCost - k.amazonCost) * (c.units || 0))} less than your cost` : ""}</em></div>
      </div>
      ${k.submitted ? `<div class="cell-sub" style="margin-top:10px">You submitted ${gbp(k.submitted)} before${k.proofNeeded ? " but Amazon still needs a proof-of-value document (invoice) to use it" : ""}.</div>` : ""}
      <div class="cl-actions">
        ${confirmed ? `<span class="cl-confirmed">${ic("check")} You confirmed ${gbp(k.userCost)} on ${dm(k.confirmedAt)}${k.sentAt ? ` · saved in Seller Central ${dm(k.sentAt)}` : ""}</span>
            ${pre && !k.sentAt && !k.accepted ? `<button class="btn primary" data-cl-costupdate="${esc(c.key)}">${ic("spark")}Update it in Seller Central</button><button class="btn" data-cl-costsaved="${esc(c.key)}">${ic("check")}I pressed Save</button>` : ""}
            <button class="mini-btn" data-cl-costchange="${esc(c.key)}">Change</button>`
          : `<label class="cl-costin">£<input id="clCostIn" type="number" step="0.01" min="0" value="${esc(String(k.userCost ?? k.yourCost ?? ""))}"></label>
            <button class="btn primary" data-cl-costconfirm="${esc(c.key)}">${ic("check")}Confirm cost</button>
            <span class="cell-sub">${under ? "The unit value you'll enter in the dispute (ex VAT, the full value, not the difference)." : "The unit cost ex VAT to submit to Amazon. You see the payout before anything is sent."}</span>`}
        <button class="mini-btn" data-cl-costread="${esc(c.key)}" ${run.busy ? "disabled" : ""}>${run.busy ? "Reading Seller Central…" : "Read from Seller Central"}</button>
      </div>
      ${run.last && run.last.error ? `<div class="cell-sub" style="color:var(--red);margin-top:6px">${esc(run.last.error)}</div>` : ""}
    </div>`;
  }
  function evTable(rows) {
    if (!rows.length || typeof rows[0] !== "object") return `<pre class="cl-case">${esc(JSON.stringify(rows, null, 1))}</pre>`;
    const cols = [...new Set(rows.flatMap((r) => Object.keys(r)))].filter((k) => !/^(Country|currency-unit|condition|Title|product-name|title)$/.test(k)).slice(0, 12);
    return `<div class="table-wrap cl-evt"><table><thead><tr>${cols.map((k) => `<th>${esc(k)}</th>`).join("")}</tr></thead>
      <tbody>${rows.map((r) => `<tr>${cols.map((k) => `<td>${esc(r[k] === undefined || r[k] === null ? "" : typeof r[k] === "object" ? JSON.stringify(r[k]) : r[k])}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
  }
  async function loadEvidence(key) {
    if (S.ev[key] === "loading") return;
    S.ev[key] = "loading";
    try {
      const d = await getJSON("/api/claims/evidence?key=" + encodeURIComponent(key));
      S.ev[key] = d.ok ? d : { rows: {}, emails: [] };
    } catch { S.ev[key] = { rows: {}, emails: [] }; }
    if (location.hash.startsWith("#claims")) render();
  }

  // ---------- Claude (case assistant) ----------
  const SUGGEST = ["Is this worth filing?", "Write the case text for this claim", "What evidence do I need?", "Explain Amazon's last reply", "Draft a rebuttal"];
  const SUGGEST_GENERAL = ["Which claims should I file first this week?", "Which open claims are weakest?", "Summarise what Amazon owes me", "What should I do about the leaks?"];
  function chatPanel(key, c) {
    const ch = chats[key];
    if (!ch) loadChat(key);
    const msgs = (ch && ch.messages) || [], live = ch && ch.live;
    const general = key === "_general";
    return `<div class="card cl-static cl-chat" data-chat="${esc(key)}">
      <div class="cl-chat-head"><span class="cl-avatar">${ic("spark")}</span><div style="flex:1;min-width:0"><div class="card-title">Claude</div><div class="card-sub">${general ? "Any question about your claims" : "Case assistant for this claim"} · Opus on your Claude plan</div></div>
        ${msgs.length ? `<button class="mini-btn" data-cl-clear="${esc(key)}">Clear</button>` : ""}</div>
      <div class="cl-msgs" id="clMsgs">${msgs.length || live ? msgs.map((m) => msgHtml(m, key)).join("") : `<div class="cl-hello">${general ? "Ask about any claim, leak or deadline. I read your claims list, Amazon's policy library and the totals." : "I've read this claim, Amazon's rows behind it, their emails about it and the policy library. Ask me anything about it, or pick one:"}</div>`}
        <div id="clLive">${live ? liveHtml(live) : ""}</div></div>
      ${!msgs.length && !live ? `<div class="cl-sugg">${(general ? SUGGEST_GENERAL : SUGGEST).map((s) => `<button class="mini-btn" data-cl-ask="${esc(key)}" data-q="${esc(s)}">${esc(s)}</button>`).join("")}</div>` : ""}
      <div class="cl-input"><textarea id="clChatIn" data-key="${esc(key)}" rows="2" placeholder="${live ? "Claude is working…" : "Message Claude about this " + (general ? "account" : "case") + "…"}" ${live ? "disabled" : ""}>${esc(drafts[key] || "")}</textarea>
        <button class="btn primary" data-cl-send="${esc(key)}" ${live ? "disabled" : ""} aria-label="Send">${ic("send")}</button></div>
      <div class="cell-sub" style="padding:0 16px 12px">Claude advises and drafts. It never presses Submit: the form fill-in always stops for you.</div>
    </div>`;
  }
  function msgHtml(m, key) {
    if (m.role === "user") return `<div class="cl-msg me"><div>${esc(m.text).replace(/\n/g, "<br>")}</div></div>`;
    if (m.role === "error") return `<div class="cl-msg err">${ic("alert")}<div>${esc(m.text)}</div></div>`;
    if (m.role === "run") return `<div class="cl-msg run"><div class="cl-run-tag">${ic("spark")} Form fill-in${m.filled ? " · stopped before Submit" : ""}</div><div>${md(m.text)}</div>
      ${m.filled ? `<div class="cl-run-note">Check the form in your Chrome, press Submit yourself, then click <b>I pressed Submit</b> on this claim.</div>` : ""}</div>`;
    const chips = chipsOf(m.text);
    return `<div class="cl-msg ai"><div>${md(m.text)}</div>${chips.length ? `<div class="cl-sugg cl-chips">${chips.map((c) => `<button class="mini-btn" data-cl-ask="${esc(key)}" data-q="${esc(c)}">${esc(c)}</button>`).join("")}</div>` : ""}${m.offerFile ? `<button class="btn primary cl-file-offer" data-cl-file="${esc(key)}">${ic("spark")}Fill the form in Chrome (stops before Submit)</button>` : ""}<div class="cl-at">${esc(m.at || "")}</div></div>`;
  }
  function liveHtml(live) {
    const secs = Math.max(0, Math.round(Date.now() / 1000 - (live.started || Date.now() / 1000)));
    if (live.kind === "file") return `<div class="cl-msg run"><div class="cl-run-tag">${ic("spark")} Filling the form in your Chrome… ${secs}s</div>
      <div class="cl-steps-log">${(live.steps || []).slice(-8).map((s) => `<span>${esc(s)}</span>`).join("")}</div>${live.partial ? `<div>${md(live.partial.slice(-1500))}</div>` : ""}</div>`;
    return `<div class="cl-msg ai">${live.partial ? `<div>${md(live.partial)}</div>` : `<div class="cl-typing"><i></i><i></i><i></i><span>Claude is reading the case… ${secs}s</span></div>`}</div>`;
  }
  async function loadChat(key, poll) {
    if (!chats[key]) chats[key] = { messages: [], live: null, loading: true };
    let d;
    try { d = await getJSON("/api/claims/chat?key=" + encodeURIComponent(key)); } catch { return; }
    const was = chats[key], wasLive = !!(was && was.live), n = (was.messages || []).length;
    chats[key] = d;
    const box = document.querySelector(`.cl-chat[data-chat="${CSS.escape(key)}"]`);
    if (box && d.live && wasLive && n === (d.messages || []).length) {   // streaming: update the live bubble only
      const el = $("#clLive", box);
      if (el) { el.innerHTML = liveHtml(d.live); scrollChat(); }
    } else if (box && (was.loading || n !== (d.messages || []).length || wasLive !== !!d.live)) {
      render();
      scrollChat();
    }
    if (d.live) setTimeout(() => loadChat(key, true), 1200);
    else if (wasLive) loadClaims();   // a run finished: refresh stages
  }
  const scrollChat = () => { const m = $("#clMsgs"); if (m) m.scrollTop = m.scrollHeight; };
  async function send(key, text) {
    text = (text || "").trim();
    if (!text) return;
    drafts[key] = "";
    chats[key] = { ...(chats[key] || {}), messages: [...((chats[key] || {}).messages || []), { role: "user", text }], live: { kind: "chat", partial: "", started: Date.now() / 1000 } };
    render(); scrollChat();
    const r = await post("/api/claims/chat", { key, message: text });
    if (!r.ok) { chats[key].live = null; chats[key].messages.push({ role: "error", text: r.error || "Couldn't reach Claude" }); render(); return; }
    loadChat(key, true);
  }
  async function fileClaim(key) {
    const c = claimByKey(key);
    if (!c) return;
    if (!confirm(`Fill the Seller Central form for this claim in your Chrome?\n\n${c.type} · ${c.title || c.sku}\n${gbp(c.value)}\n\nClaude opens a new tab, fills the form and attaches the invoice, then STOPS before Submit. You check it and press Submit yourself.`)) return;
    const r = await post("/api/claims/file", { key });
    if (!r.ok) { alert(r.error || "Couldn't start the form fill-in"); return; }
    chats[key] = { ...(chats[key] || { messages: [] }), live: { kind: "file", partial: "", steps: [], started: Date.now() / 1000 } };
    if (S.tab !== "claude" && S.open !== key) { S.open = key; S.tab = "claims"; }
    render(); loadChat(key, true);
  }

  TABS_VIEW.claude = () => {
    const all = H().claims || [];
    const q = S.chatQ.trim().toLowerCase();
    const withChat = all.filter((c) => c.chatCount), rest = all.filter((c) => !c.chatCount && c.stage !== "closed");
    const list = [...withChat, ...rest].filter((c) => !q || [c.title, c.sku, c.ref, c.type, c.caseId].some((x) => x && String(x).toLowerCase().includes(q)));
    const key = S.chatKey && (S.chatKey === "_general" || claimByKey(S.chatKey)) ? S.chatKey : "_general";
    const c = claimByKey(key);
    return `<div class="grid">
      <div class="card flush span-4 cl-static cl-cases">
        <div class="card-head"><div><div class="card-title">Cases</div><div class="card-sub">Pick a claim to talk about</div></div></div>
        <label class="cl-search" style="margin:12px 16px">${ic("search")}<input id="clChatSearch" placeholder="Search cases…" value="${esc(S.chatQ)}" autocomplete="off"></label>
        <div class="cl-case-list">
          <a class="cl-case-item ${key === "_general" ? "on" : ""}" data-cl-chat="_general"><span class="cl-thumb tint-accent">${ic("spark")}</span><div class="list-body"><div class="list-title">All claims</div><div class="list-meta">General questions · priorities · leaks</div></div></a>
          ${[["Conversations", list.filter((x) => x.chatCount), "accent"], ["To file", list.filter((x) => !x.chatCount && x.stage === "found" && x.window !== "past"), "amber"],
             ["Filed · waiting on Amazon", list.filter((x) => !x.chatCount && (x.stage === "filed" || x.stage === "refused")), "blue"],
             ["Past window · paid", list.filter((x) => !x.chatCount && (x.window === "past" && x.stage === "found" || x.stage === "paid")), "muted"]]
            .filter(([, xs]) => xs.length).map(([name, xs, t]) => `<div class="cl-group tint-${t}">${esc(name)} <span>${xs.length}</span></div>
            ${xs.slice(0, 60).map((x) => `<a class="cl-case-item ${x.key === key ? "on" : ""}" data-cl-chat="${esc(x.key)}">${thumb(x.image)}
              <div class="list-body"><div class="list-title">${esc(x.title || x.sku)}</div>
                <div class="list-meta">${esc(x.type)} · ${gbp(x.value)} · <span class="chip tint-${(STAGE[x.stage] || [])[1]}">${(STAGE[x.stage] || [x.stage])[0]}</span></div>
                ${x.chatLast ? `<div class="cl-preview">${esc(x.chatLast.text)}</div><div class="cl-at">${x.chatCount} message${x.chatCount === 1 ? "" : "s"} · ${esc(x.chatLast.at || "")}</div>` : ""}</div></a>`).join("")}`).join("")}
        </div>
      </div>
      <div class="span-8 cl-col">
        ${c ? `<div class="card cl-static cl-mini-head"><div class="row-flex">${thumb(c.image)}<div style="flex:1;min-width:0"><div class="cell-main cl-ellipsis">${esc(c.title || c.sku)}</div><div class="cell-sub">${esc(c.type)} · ${gbp(c.value)} · ${(STAGE[c.stage] || [c.stage])[0]}</div></div>${deadlineChip(c)}<a class="mini-btn" data-cl-open="${esc(c.key)}">Open claim</a></div></div>` : ""}
        ${chatPanel(key, c)}
      </div>
    </div>`;
  };

  // ---------- Leak detector ----------
  TABS_VIEW.leaks = () => {
    const all = H().leaks || [], o = H().overview || {};
    const kinds = ["All", ...new Set(all.map((l) => l.kind))];
    const rows = all.filter((l) => S.leakKind === "All" || l.kind === S.leakKind);
    const notPolicy = all.filter((l) => l.kind === "Paid below cost (customer order)");
    return `<div class="grid">
      <div class="span-3">${kpi({ label: "Total leaks", value: all.length, foot: "money Amazon may owe, not claimable yet", ic: "leak", tint: "amber" })}</div>
      <div class="span-3">${kpi({ label: "Leak value", value: gbp((o.leaks || {}).value), foot: "at your cost ex VAT", ic: "pound", tint: "amber" })}</div>
      <div class="span-3">${kpi({ label: "Claimable this week", value: gbp((o.leaksSoon || {}).value), foot: `${(o.leaksSoon || {}).count || 0} move to Claims within 7 days`, ic: "clock", tint: "blue" })}</div>
      <div class="span-3">${kpi({ label: "Below cost, by policy", value: gbp(notPolicy.reduce((t, l) => t + (l.value || 0), 0)), foot: `${notPolicy.length} customer-order reimbursements`, ic: "alert", tint: "red" })}</div>
      <div class="span-12"><div class="cl-subtabs">${kinds.map((k) => `<button class="${k === S.leakKind ? "on" : ""}" data-cl-leak="${esc(k)}">${esc(k)} <span class="cl-n">${k === "All" ? all.length : all.filter((l) => l.kind === k).length}</span></button>`).join("")}</div>
        <div class="cell-sub" style="margin:10px 2px 0">${esc(LEAK_NOTE[S.leakKind] || LEAK_NOTE.All)}</div></div>
      <div class="card flush span-12 cl-static">
        <div class="table-wrap"><table class="cl-table cl-leaks">
          <thead><tr><th>Product</th><th>Leak</th><th>Why</th><th class="num">Value</th><th>Claimable from</th><th>Deadline</th></tr></thead>
          <tbody>${rows.map((l) => `<tr>
            <td><div class="row-flex">${thumb(l.image, "leak", "amber")}<div class="cl-prod"><div class="cell-main" title="${esc(l.title || "")}">${esc(l.title || l.sku || l.ref || "")}</div><div class="cell-sub mono">${esc(l.sku || l.ref || "")}</div></div></div></td>
            <td><span class="chip tint-${/below cost|Reversal/.test(l.kind) ? "red" : /searching|waiting/.test(l.kind) ? "blue" : "amber"}">${esc(l.kind)}</span><div class="cell-sub mono" style="margin-top:3px">${esc(l.ref || "")}</div></td>
            <td class="cl-why"><div>${esc(l.why || "")}</div><div class="cell-sub" style="margin-top:4px"><b>Do:</b> ${esc(l.todo || "")}</div></td>
            <td class="num"><b>${gbp(l.value)}</b>${l.units ? `<div class="cell-sub">${l.units} unit${l.units === 1 ? "" : "s"}</div>` : ""}</td>
            <td>${l.opens ? `<div>${dmy(l.opens)}</div><div class="cell-sub">${l.opensIn > 0 ? "in " + l.opensIn + " days" : "now"}</div>` : '<span class="cell-sub">after a step (see Do)</span>'}</td>
            <td>${l.closes ? `<div>${dmy(l.closes)}</div><div class="cell-sub">${l.daysLeft >= 0 ? l.daysLeft + " days left" : "closed"}</div>` : '<span class="cell-sub">—</span>'}</td></tr>`).join("") || `<tr><td colspan="6" class="cell-sub" style="text-align:center;padding:30px">No leaks ✓</td></tr>`}</tbody></table></div>
      </div></div>`;
  };

  const LEAK_NOTE = {
    All: "Money Amazon may owe that you can't claim yet, or that Amazon's policy values differently. Each one says what happens next.",
    "Refund waiting for a return": "Customer refunded, item not back yet. Amazon pays automatically 45 days after the refund; if it doesn't, it moves to Claims.",
    "Amazon still searching": "Units lost or damaged in the warehouse less than 30 days ago. Amazon usually finds or pays them; after 30 days they move to Claims.",
    "Paid below cost (customer order)": "Reimbursements below your cost ex VAT on customer orders. Amazon values these at the refund minus fees and VAT, not your cost.",
    "Shipment stuck receiving": "Inbound shipments still receiving 14+ days after the last unit arrived. A lost-inbound claim opens once Amazon closes them.",
    "Grading dispute possible": "Returns graded customer-damaged although the reason points at Amazon or the carrier. Needs a removal order first.",
    "Reversal with no found unit": "Amazon took a reimbursement back but no unit came back to your stock.",
  };

  // ---------- Stock + removals ----------
  const REM_FILTERS = { "To tick": (o) => o.needsTick, Arrived: (o) => !!o.arrived, "In progress": (o) => /Pending|Planned|Processing/i.test(o.status || ""),
    Disposal: (o) => o.type !== "Return", All: () => true };
  TABS_VIEW.stock = () => {
    const h = H(), rem = h.removals || [], stock = h.stock || [], o = h.overview || {};
    const disposed = (h.claims || []).filter((c) => c.type === "Disposed against your settings");
    const remRows = rem.filter(REM_FILTERS[S.remFilter] || REM_FILTERS["To tick"]);
    const q = S.stockQ.trim().toLowerCase();
    const sRows = stock.filter((r) => S.stockFilter === "All" || r.flags.length || r.disposed > 0 || r.lost > 0)
      .filter((r) => !q || [r.title, r.sku, r.asin].some((x) => x && String(x).toLowerCase().includes(q)));
    const lostUnits = stock.reduce((t, r) => t + Math.max(0, r.lost), 0);
    return `<div class="grid">
      <div class="span-3">${kpi({ label: "Disposed against your Return setting", value: gbp((o.disposed || {}).value), foot: `${disposed.reduce((t, c) => t + (c.units || 0), 0)} units · ${disposed.length} claim${disposed.length === 1 ? "" : "s"}`, ic: "alert", tint: "red" })}</div>
      <div class="span-3">${kpi({ label: "Removals to tick", value: o.removalsToTick || 0, foot: "shipped to you: count what arrived", ic: "truck", tint: "amber" })}</div>
      <div class="span-3">${kpi({ label: "Lost, net of found", value: lostUnits, foot: "units in 18 months (ledger)", ic: "box", tint: "blue" })}</div>
      <div class="span-3">${kpi({ label: "Removal orders", value: rem.length, foot: `last 12 months · ${rem.filter((x) => x.automated).length} automated`, ic: "refresh", tint: "accent" })}</div>

      ${disposed.length ? `<div class="card flush span-12 cl-static">
        <div class="card-head"><div><div class="card-title">Disposed against your Return setting</div><div class="card-sub">Your Automated unfulfillable setting is "Return", so Amazon shouldn't have disposed of these</div></div></div>
        <div class="table-wrap"><table class="cl-table"><thead><tr><th>Product</th><th>Where / when</th><th>Stage</th><th>Deadline</th><th class="num">Value</th><th></th></tr></thead>
        <tbody>${disposed.map((c) => `<tr class="cl-row" data-cl-open="${esc(c.key)}"><td><div class="row-flex">${thumb(c.image)}<div class="cl-prod"><div class="cell-main">${esc(c.title || c.sku)}</div><div class="cell-sub mono">${esc(c.sku)}</div></div></div></td>
          <td><div>${dmy(c.date)}</div><div class="cell-sub mono">ref ${esc(c.ref)} · ${c.units} units</div></td><td>${stepper(c)}</td><td>${deadlineChip(c)}</td><td class="num"><b>${gbp(c.value)}</b></td><td class="num"><button class="mini-btn">Open</button></td></tr>`).join("")}</tbody></table></div>
      </div>` : ""}

      <div class="card flush span-12 cl-static">
        <div class="card-head cl-toolbar"><div><div class="card-title">Removal orders</div><div class="card-sub">Click an order to tick what arrived · never arrived: claim within 74 days of the shipment · short or damaged: 60 days from delivery</div></div>
          <div class="seg">${Object.keys(REM_FILTERS).map((f) => `<button class="${f === S.remFilter ? "on" : ""}" data-cl-rem="${f}">${f} <span class="cl-n">${rem.filter(REM_FILTERS[f]).length}</span></button>`).join("")}</div></div>
        <div class="table-wrap"><table class="cl-table">
          <thead><tr><th>Removal order</th><th>Status</th><th class="num">Asked</th><th class="num">Shipped</th><th class="num">Disposed</th><th>Tracking</th><th>Arrived</th></tr></thead>
          <tbody>${remRows.slice(0, 150).map((r) => {
            const open = S.remOpen[r.id];
            return `<tr class="cl-row" data-cl-remopen="${esc(r.id)}"><td><div class="cell-main mono">${open ? "▾" : "▸"} ${esc(r.id)}</div><div class="cell-sub">${esc(r.type)} · ${dm(r.created)} · ${esc((r.source || "").replace(/ Removal System| Removal$/, ""))}</div></td>
              <td><span class="chip tint-${/Completed/.test(r.status) ? "green" : /Cancel/.test(r.status) ? "muted" : "blue"}">${esc(r.status || "—")}</span></td>
              <td class="num">${r.requested}</td><td class="num">${n0(r.shipped)}</td><td class="num">${r.disposed ? `<span class="warn-num">${r.disposed}</span>` : n0(0)}</td>
              <td>${r.ships.length ? r.ships.slice(0, 2).map((s) => s.url ? `<a class="link mono" href="${esc(s.url)}" target="_blank" rel="noopener">${esc((s.carrier || "").split("_")[0])} ${esc(s.tracking || "")}</a>` : `<span class="cell-sub mono">${esc(s.carrier || "")} ${esc(s.tracking || "")}</span>`).join("<br>") + (r.ships.length > 2 ? `<div class="cell-sub">+${r.ships.length - 2} more</div>` : "") : '<span class="cell-sub">—</span>'}</td>
              <td>${r.arrived ? `<span class="chip tint-green">${ic("check")} ${dm(r.arrived)}</span>` : r.needsTick ? `<span class="chip tint-${urgencyTint(r.daysLeft)}">Tick · ${r.daysLeft}d left</span>` : '<span class="cell-sub">—</span>'}</td></tr>
              ${open ? `<tr class="cl-sub"><td colspan="7">${removalLines(r)}</td></tr>` : ""}`;
          }).join("") || `<tr><td colspan="7" class="cell-sub" style="text-align:center;padding:30px">Nothing here</td></tr>`}</tbody></table></div>
      </div>

      <div class="card flush span-12 cl-static">
        <div class="card-head cl-toolbar"><div><div class="card-title">Stock by SKU · last 18 months</div><div class="card-sub">From Amazon's stock ledger and your shipments · Lost is net of units found · flagged rows first</div></div>
          <div class="row-flex" style="gap:8px"><div class="seg">${["Flagged", "All"].map((f) => `<button class="${f === S.stockFilter ? "on" : ""}" data-cl-stockf="${f}">${f}</button>`).join("")}</div>
          <label class="cl-search">${ic("search")}<input id="clStockSearch" placeholder="Product or SKU…" value="${esc(S.stockQ)}" autocomplete="off"></label></div></div>
        <div class="table-wrap"><table class="cl-table cl-stock">
          <thead><tr><th>Product</th><th class="num">Sent</th><th class="num">Received</th><th class="num">Sold</th><th class="num">Returned</th><th class="num">Lost</th><th class="num">Damaged</th><th class="num">Unsellable</th><th class="num">Disposed</th><th class="num">Removed</th><th class="num">Reimbursed</th><th class="num">Now</th></tr></thead>
          <tbody>${sRows.slice(0, S.stockN).map((r) => `<tr>
            <td><div class="row-flex">${thumb(r.image, "box")}<div class="cl-prod"><div class="cell-main" title="${esc(r.title || "")}">${esc(r.title || r.sku)}</div><div class="cell-sub mono">${esc(r.sku)}</div>${r.flags.map((f) => `<span class="chip tint-red" style="margin-top:3px">${esc(f)}</span>`).join(" ")}</div></div></td>
            <td class="num">${n0(r.sent)}</td><td class="num">${n0(r.received)}</td><td class="num">${n0(r.sold)}</td><td class="num">${n0(r.returned)}</td>
            <td class="num">${r.lost > 0 ? `<span class="warn-num">${r.lost}</span>` : n0(0)}</td><td class="num">${n0(r.damaged)}</td><td class="num">${n0(r.unsellable)}</td>
            <td class="num">${r.disposed ? `<span class="warn-num">${r.disposed}</span>` : n0(0)}</td><td class="num">${n0(r.removed)}</td><td class="num">${n0(r.reimbursed)}</td>
            <td class="num">${r.available != null ? r.available : '<span class="cell-sub">—</span>'}${r.unfulfillable ? `<div class="cell-sub">${r.unfulfillable} unfulfillable</div>` : ""}</td></tr>`).join("") || `<tr><td colspan="12" class="cell-sub" style="text-align:center;padding:30px">Nothing here</td></tr>`}</tbody></table></div>
        ${sRows.length > S.stockN ? `<div class="cl-more"><button class="btn" id="clStockMore">Show more (${sRows.length - S.stockN} left)</button></div>` : ""}
      </div>
    </div>`;
  };
  function removalLines(r) {
    const ticked = !!r.arrived;
    return `<div class="cl-rem">
      <table><thead><tr><th>SKU</th><th class="num">Asked</th><th class="num">Cancelled</th><th class="num">Shipped</th><th class="num">Disposed</th><th class="num">Arrived</th></tr></thead>
      <tbody>${r.lines.map((ln) => `<tr><td><div class="row-flex">${thumb(ln.image, "box")}<div class="cl-prod"><div class="cell-main">${esc(ln.title || ln.sku)}</div><div class="cell-sub mono">${esc(ln.sku)} · ${esc(ln.disposition || "")}</div></div></div></td>
        <td class="num">${ln.requested}</td><td class="num">${n0(ln.cancelled)}</td><td class="num">${n0(ln.shipped)}</td><td class="num">${n0(ln.disposed)}</td>
        <td class="num">${ticked ? (ln.arrived < ln.shipped ? `<span class="warn-num">${ln.arrived}</span>` : ln.arrived) : ln.shipped ? `<input class="cl-count-in" type="number" min="0" max="${ln.shipped}" value="${ln.shipped}" data-rem-sku="${esc(ln.sku)}">` : "—"}</td></tr>`).join("")}</tbody></table>
      ${r.ships.length ? `<div class="cell-sub" style="margin:8px 0">Shipments: ${r.ships.map((s) => `${dm(s.date)} · ${s.qty} unit(s) · ${s.url ? `<a class="link" href="${esc(s.url)}" target="_blank" rel="noopener">${esc(s.carrier)} ${esc(s.tracking)}</a>` : esc(`${s.carrier || ""} ${s.tracking || ""}`)}`).join(" | ")}</div>` : ""}
      <div class="cl-actions">${ticked ? `<span class="cell-sub">Ticked arrived on ${dmy(r.arrived)}${r.tickNote ? " · " + esc(r.tickNote) : ""}</span><button class="mini-btn" data-cl-untick="${esc(r.id)}">Undo</button>`
        : r.shipped ? `<input class="cl-note-in" id="clRemNote" placeholder="Note (optional): condition, box damaged…"><button class="btn primary" data-cl-tick="${esc(r.id)}">${ic("check")}Save: this is what arrived</button><span class="cell-sub">Fewer than shipped becomes a "Removal short" claim; 0 (never arrived) becomes "Removal not delivered".</span>` : '<span class="cell-sub">Nothing shipped yet.</span>'}</div>
    </div>`;
  }

  // ---------- Scorecard ----------
  TABS_VIEW.scorecard = () => {
    const s = H().scorecard || {}, ours = s.ours || {}, rhq = s.rhq || {};
    const locked = s.reclaimStatus !== "live";
    const row = (l, a, av, b, bv) => `<tr><td class="cell-main">${l}</td><td class="num">${locked ? '<span class="cell-sub">—</span>' : `${a} · <b>${gbp(av)}</b>`}</td><td class="num">${b} · <b>${gbp(bv)}</b></td></tr>`;
    const verdict = locked ? `Can't compare yet: ReclaimHQ is ${esc(s.reclaimStatus || "loading")}. Its side fills in once it's paid and the pages open again.`
      : s.onlyRhqValue > s.cost ? `So far ReclaimHQ found <b>${gbp(s.onlyRhqValue)}</b> we didn't, more than its <b>${gbp(s.cost)}</b> a month: worth keeping for now.`
      : `So far ReclaimHQ found only <b>${gbp(s.onlyRhqValue)}</b> we didn't, less than its <b>${gbp(s.cost)}</b> a month: on track to cancel.`;
    return `<div class="grid">
      ${locked ? `<div class="span-12"><div class="banner">${icon("alert")}<span>ReclaimHQ is <b>${esc(s.reclaimStatus || "loading")}</b>${s.reclaimNote ? ": " + esc(s.reclaimNote) : ""}. The Command Centre side keeps counting meanwhile.</span></div></div>` : ""}
      <div class="span-4">${kpi({ label: "Trial", value: `${Math.max(0, s.daysLeft ?? 0)} days left`, foot: `${dm(s.trialStart)} → ${dm(s.trialEnd)} · decide by ${dm(s.trialEnd)}`, ic: "calendar", tint: "accent" })}</div>
      <div class="span-4">${kpi({ label: "ReclaimHQ costs", value: gbp(s.cost) + "/mo", foot: "£24.99 ReclaimHQ + £14.99 Tarquin Pro", ic: "pound", tint: "amber" })}</div>
      <div class="span-4">${kpi({ label: "Found only by ReclaimHQ", value: locked ? "—" : gbp(s.onlyRhqValue), foot: locked ? "waiting for ReclaimHQ" : `${(s.onlyRhq || []).length} items we missed`, ic: "shield", tint: "red" })}</div>

      <div class="card span-7 cl-static">
        <div class="card-head"><div><div class="card-title">Side by side</div><div class="card-sub">During the trial · counts and values</div></div></div>
        <div class="table-wrap"><table class="cl-table"><thead><tr><th></th><th class="num">ReclaimHQ</th><th class="num">Command Centre</th></tr></thead><tbody>
          ${row("Found (claims + leaks)", rhq.found, rhq.foundValue, ours.found, ours.foundValue)}
          ${row("Filed", rhq.filed, rhq.filedValue, ours.filed, ours.filedValue)}
          ${row("Paid", rhq.paid, rhq.paidValue, ours.paid, ours.paidValue)}
        </tbody></table></div>
        ${s.reclaimDash && !locked ? `<div class="cell-sub" style="margin-top:10px">ReclaimHQ says: recovered ${gbp(s.reclaimDash.recovered30)} in 30 days · ${gbp(s.reclaimDash.atRisk14)} at risk · ${gbp(s.reclaimDash.leakShortfall)} in leaks</div>` : ""}
      </div>
      <div class="card span-5 cl-static">
        <div class="card-head"><div class="card-title">Keep or cancel?</div></div>
        <div class="cl-verdict">${verdict}</div>
        <div class="cell-sub" style="margin-top:10px">Rule of thumb: keep it only if what it finds that we don't is worth more than ${gbp(s.cost)} a month.</div>
      </div>
      <div class="card flush span-6 cl-static"><div class="card-head"><div><div class="card-title">Only ReclaimHQ found</div><div class="card-sub">${locked ? "Fills in once ReclaimHQ unlocks" : gbp(s.onlyRhqValue)}</div></div></div>
        ${scoreList((s.onlyRhq || []).map((x) => ({ t: x.product, s: `${x.kind} · ${x.status || ""}`, v: x.value })))}</div>
      <div class="card flush span-6 cl-static"><div class="card-head"><div><div class="card-title">Only the Command Centre found</div><div class="card-sub">${gbp(s.onlyUsValue)} · claims and leaks</div></div></div>
        ${scoreList((s.onlyUs || []).map((x) => ({ t: x.title, s: `${x.type} · ${x.stage === "leak" ? "Leak" : (STAGE[x.stage] || [x.stage])[0]}`, v: x.value, k: x.stage === "leak" ? null : x.key })))}</div>
      <div class="card flush span-6 cl-static"><div class="card-head"><div><div class="card-title">Both found</div><div class="card-sub">${(s.both || []).length} items</div></div></div>
        ${scoreList((s.both || []).map((x) => ({ t: x.product, s: `ReclaimHQ: ${x.kind}${x.status ? " · " + x.status : ""}`, v: x.value, k: x.ours && claimByKey(x.ours) ? x.ours : null })))}</div>
      <div class="card flush span-6 cl-static"><div class="card-head"><div><div class="card-title">ReclaimHQ history · paid before the trial</div><div class="card-sub">${gbp(s.historyValue)} · kept out of the comparison</div></div></div>
        ${scoreList((s.history || []).map((x) => ({ t: x.product, s: `${x.kind}${x.status ? " · " + x.status : ""}${x.caseId ? " · case " + x.caseId : ""}`, v: x.value })))}</div>
    </div>`;
  };
  const scoreList = (xs) => xs.length ? `<div class="list" style="padding:0 20px 14px">${xs.slice(0, 25).map((x) => `<a class="list-item ${x.k ? "cl-row" : ""}" ${x.k ? `data-cl-open="${esc(x.k)}"` : ""}><div class="list-body"><div class="list-title">${esc(x.t || "—")}</div><div class="list-meta">${esc(x.s)}</div></div><div class="list-right cell-sub">${gbp(x.v)}</div></a>`).join("")}</div>`
    : `<div class="empty">Nothing yet</div>`;

  // ---------- Loading ----------
  async function loadClaims(force) {
    let d;
    try { d = await getJSON("/api/claims" + (force ? "?refresh=1" : "")); } catch { return; }
    D.claimsHub = d;
    const todo = d.todo || [], hot = todo.some((a) => a.days != null && a.days <= 7);
    const navCount = document.querySelector('.nav-item[href="#claims"] .count');
    if (navCount) { navCount.textContent = todo.length; navCount.style.display = todo.length ? "" : "none"; navCount.classList.toggle("hot", hot); }
    const h = location.hash.slice(1) || "overview";
    const typing = document.activeElement && /^(clChatIn|clNote|clCase|clRemNote|clSearch|clStockSearch|clChatSearch|clCostIn)$/.test(document.activeElement.id);
    if ((h === "claims" && !typing) || h === "overview") render();
    if (d.loading || d.configured === null) setTimeout(loadClaims, 5000);
  }
  loadClaims();
  setInterval(() => loadClaims(), 3 * 60 * 1000);

  // ---------- Events ----------
  const go = (patch) => { Object.assign(S, patch); keep(); render(); };
  document.addEventListener("click", async (e) => {
    let b;
    if (!e.target.closest("#view")) return;
    if ((b = e.target.closest("[data-cl-tab]"))) { go({ tab: b.dataset.clTab, open: null }); if (!location.hash.startsWith("#claims")) location.hash = "#claims"; return; }
    if ((b = e.target.closest("[data-cl-copy]"))) {
      e.stopPropagation();
      try { await navigator.clipboard.writeText(b.dataset.clCopy); } catch {}
      const t = b.innerHTML; b.innerHTML = `${ic("check")} Copied`; setTimeout(() => { b.innerHTML = t; }, 1400); return;
    }
    if ((b = e.target.closest("[data-cl-copydraft]"))) {
      e.stopPropagation();
      const ta = b.closest(".cl-draft").querySelector("textarea");
      if (gaps(ta.value)) return;
      try { await navigator.clipboard.writeText(ta.value); } catch {}
      const t0 = b.innerHTML; b.innerHTML = `${ic("check")} Copied`; setTimeout(() => { b.innerHTML = t0; }, 1400); return;
    }
    if ((b = e.target.closest("[data-cl-costconfirm]"))) {
      const v = Number(($("#clCostIn") || {}).value);
      if (!(v > 0)) { alert("Enter the unit cost ex VAT"); return; }
      b.disabled = true;
      const r = await post("/api/claims/costs/confirm", { key: b.dataset.clCostconfirm, cost: v });
      if (!r.ok) alert(r.error || "Couldn't save"); loadClaims(); return;
    }
    if ((b = e.target.closest("[data-cl-costchange]"))) { await post("/api/claims/costs/unconfirm", { key: b.dataset.clCostchange }); loadClaims(); return; }
    if ((b = e.target.closest("[data-cl-costsaved]"))) {
      if (!confirm("Did you press Save on the sourcing cost in Seller Central?")) return;
      await post("/api/claims/costs/saved", { key: b.dataset.clCostsaved }); loadClaims(); return;
    }
    if ((b = e.target.closest("[data-cl-costupdate]"))) {
      if (!confirm("Open Manage your sourcing cost in your Chrome and fill in this cost (with the invoice if saved)? It stops before Save: you press Save.")) return;
      const r = await post("/api/claims/costs/update", { key: b.dataset.clCostupdate });
      if (!r.ok) { alert(r.error || "Couldn't start"); return; }
      const k = b.dataset.clCostupdate; chats[k] = { ...(chats[k] || { messages: [] }), live: { kind: "file", partial: "", steps: [], started: Date.now() / 1000 } };
      render(); loadChat(k, true); return;
    }
    if ((b = e.target.closest("[data-cl-costread]"))) {
      b.disabled = true; b.textContent = "Reading Seller Central…";
      const r = await post("/api/claims/costs/read", {});
      if (!r.ok) alert(r.error || "Couldn't start");
      const poll = async () => { await loadClaims(); if ((H().costsRun || {}).busy) setTimeout(poll, 5000); };
      setTimeout(poll, 3000); return;
    }
    if ((b = e.target.closest("[data-cl-file]"))) { e.stopPropagation(); fileClaim(b.dataset.clFile); return; }
    if ((b = e.target.closest("[data-cl-ask]"))) { e.stopPropagation(); const k = b.dataset.clAsk; if (S.tab === "claude") S.chatKey = k; send(k, b.dataset.q); return; }
    if ((b = e.target.closest("[data-cl-send]"))) { const k = b.dataset.clSend, ta = $("#clChatIn"); send(k, ta ? ta.value : ""); return; }
    if ((b = e.target.closest("[data-cl-clear]"))) { if (!confirm("Clear this conversation?")) return; await post("/api/claims/chat/clear", { key: b.dataset.clClear }); delete chats[b.dataset.clClear]; render(); return; }
    if ((b = e.target.closest("[data-cl-chat]"))) { go({ chatKey: b.dataset.clChat }); scrollChat(); return; }
    if ((b = e.target.closest("[data-cl-back]"))) { go({ open: null }); return; }
    if ((b = e.target.closest("[data-cl-todo]"))) {
      const k = b.dataset.key, kind = b.dataset.clTodo;
      if (!location.hash.startsWith("#claims")) location.hash = "#claims";
      if (kind === "removal") go({ tab: "stock", remFilter: "To tick", remOpen: { [k]: true } });
      else if (kind === "leak") go({ tab: "leaks" });
      else go({ tab: "claims", open: k });
      return;
    }
    if ((b = e.target.closest("[data-cl-open]"))) {
      if (!location.hash.startsWith("#claims")) location.hash = "#claims";
      go({ tab: "claims", open: b.dataset.clOpen }); window.scrollTo({ top: 0 }); return;
    }
    if ((b = e.target.closest("[data-cl-filter]"))) { go({ filter: b.dataset.clFilter }); return; }
    if ((b = e.target.closest("[data-cl-leak]"))) { go({ leakKind: b.dataset.clLeak }); return; }
    if ((b = e.target.closest("[data-cl-rem]"))) { go({ remFilter: b.dataset.clRem }); return; }
    if ((b = e.target.closest("[data-cl-stockf]"))) { go({ stockFilter: b.dataset.clStockf, stockN: 50 }); return; }
    if ((b = e.target.closest("#clStockMore"))) { go({ stockN: S.stockN + 100 }); return; }
    if ((b = e.target.closest("[data-cl-ev]"))) { S.evOpen[b.dataset.clEv] = !S.evOpen[b.dataset.clEv]; render(); return; }
    if ((b = e.target.closest("[data-cl-mail]"))) { S.mailOpen[b.dataset.clMail] = !S.mailOpen[b.dataset.clMail]; render(); return; }
    if ((b = e.target.closest("[data-cl-seen]"))) { const c = claimByKey(b.dataset.clSeen); await post("/api/claims/action", { key: c.key, action: "seen", value: c.unread }); loadClaims(); return; }
    if ((b = e.target.closest("[data-cl-act]"))) {
      const act = b.dataset.clAct, key = b.dataset.key;
      if (act === "unfiled" && !confirm("Mark this claim as not filed?")) return;
      if (act === "refused" && !confirm("Mark this claim as refused by Amazon? You can still ask Claude for a rebuttal.")) return;
      b.disabled = true;
      const r = await post("/api/claims/action", { key, action: act, value: act === "filed" ? ($("#clCase") || {}).value || "" : undefined });
      if (!r.ok) alert(r.error || "Couldn't save");
      loadClaims(); return;
    }
    if ((b = e.target.closest("[data-cl-dismiss]"))) {
      const reason = prompt("Why isn't this a claim? (kept with the card under Checked, not owed)", "Checked: the same item came back");
      if (reason === null) return;
      const r = await post("/api/claims/action", { key: b.dataset.clDismiss, action: "dismiss", value: reason });
      if (!r.ok) alert(r.error || "Couldn't save");
      loadClaims(); return;
    }
    if ((b = e.target.closest("[data-cl-tick]"))) {
      const counts = {};
      b.closest(".cl-rem").querySelectorAll("[data-rem-sku]").forEach((i) => { counts[i.dataset.remSku] = Number(i.value || 0); });
      b.disabled = true;
      const r = await post("/api/claims/removal", { orderId: b.dataset.clTick, arrived: true, counts, note: ($("#clRemNote") || {}).value || "" });
      if (!r.ok) alert(r.error || "Couldn't save");
      loadClaims(); return;
    }
    if ((b = e.target.closest("[data-cl-untick]"))) { await post("/api/claims/removal", { orderId: b.dataset.clUntick, arrived: false }); loadClaims(); return; }
    if ((b = e.target.closest("[data-cl-remopen]")) && !e.target.closest("a, input, button")) { S.remOpen[b.dataset.clRemopen] = !S.remOpen[b.dataset.clRemopen]; render(); return; }
    if (e.target.closest("#clRefresh")) { loadClaims(true).then(() => setTimeout(() => loadClaims(), 90000)); return; }
  });
  document.addEventListener("input", (e) => {
    const t = e.target;
    if (t.id === "clChatIn") { drafts[t.dataset.key] = t.value; return; }
    if (t.classList.contains("cl-draft-ta")) {
      const n = gaps(t.value), box = t.closest(".cl-draft"), btn = box.querySelector("[data-cl-copydraft]"), g = box.querySelector(".cl-gaps");
      btn.disabled = !!n; g.classList.toggle("ok", !n);
      g.textContent = n ? `${n} detail${n === 1 ? "" : "s"} needed before you send this: replace each [DETAIL: …]` : "Ready to send";
      return;
    }
    const searchBox = { clSearch: "q", clStockSearch: "stockQ", clChatSearch: "chatQ" }[t.id];
    if (searchBox) { S[searchBox] = t.value; if (searchBox === "stockQ") S.stockN = 50; const pos = t.selectionStart; render(); const n = $("#" + t.id); if (n) { n.focus(); n.setSelectionRange(pos, pos); } }
  });
  document.addEventListener("change", (e) => { if (e.target.id === "clType") go({ type: e.target.value }); });
  document.addEventListener("keydown", (e) => {
    if (e.target.id === "clChatIn" && e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(e.target.dataset.key, e.target.value); }
  });
  let noteT;
  document.addEventListener("focusout", (e) => {
    if (e.target.id !== "clNote") return;
    const key = e.target.dataset.key, value = e.target.value;
    const c = claimByKey(key);
    if (c && (c.userNote || "") === value) return;
    clearTimeout(noteT);
    noteT = setTimeout(async () => { await post("/api/claims/action", { key, action: "note", value }); const s = $("#clNoteSaved"); if (s) s.textContent = "Saved ✓"; if (c) c.userNote = value; }, 50);
  });
  // keep the chat box's focus and caret through a re-render
  document.addEventListener("focusin", (e) => { if (e.target.id === "clChatIn") focusChat = e.target.dataset.key; });
  window.claimsAfterRender = () => {   // app.js calls this after each render of the Claims page
    const ta = $("#clChatIn");
    if (ta && focusChat === ta.dataset.key && document.activeElement !== ta && !ta.disabled) { ta.focus(); ta.setSelectionRange(ta.value.length, ta.value.length); }
    scrollChat();
  };
};
