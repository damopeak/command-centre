(() => {
  const D = window.DATA;
  const $ = (s, el = document) => el.querySelector(s);

  // Data calls retry a few times, so a request dropped over Wi-Fi or Tailscale (the Mac) doesn't leave a page on "Loading…" until its next refresh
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

  // ---------- Formatting ----------
  const gbp = (n, dp = 2) => n === null || n === undefined ? "—" : "£" + Number(n).toLocaleString("en-GB", { minimumFractionDigits: dp, maximumFractionDigits: dp });
  const pct = (n) => (n > 0 ? "+" : "") + n.toFixed(1) + "%";
  const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const css = (v) => getComputedStyle(document.documentElement).getPropertyValue(v).trim();

  // ---------- Icons ----------
  const I = {
    home: '<path d="M3 11 12 4l9 7"/><path d="M5 10v10h14V10"/>',
    box: '<path d="M21 8 12 3 3 8v8l9 5 9-5z"/><path d="m3 8 9 5 9-5M12 13v8"/>',
    bolt: '<path d="M13 2 4 14h7l-1 8 9-12h-7z"/>',
    briefcase: '<rect x="3" y="7" width="18" height="13" rx="2"/><path d="M8 7V5a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2M3 13h18"/>',
    chart: '<path d="M3 3v18h18"/><path d="m7 15 4-4 3 3 6-6"/>',
    calendar: '<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M3 10h18M8 3v4M16 3v4"/>',
    note: '<path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9z"/><path d="M14 3v6h6M8 13h8M8 17h5"/>',
    cpu: '<rect x="5" y="5" width="14" height="14" rx="2"/><path d="M9 9h6v6H9zM9 2v3M15 2v3M9 19v3M15 19v3M2 9h3M2 15h3M19 9h3M19 15h3"/>',
    pound: '<path d="M17 20H7c2-2 2-5 2-8V8a4 4 0 0 1 7-2.5M6 13h8"/>',
    alert: '<path d="M12 9v4M12 17h.01"/><path d="M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z"/>',
    clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    trend: '<path d="m3 17 6-6 4 4 8-8"/><path d="M15 7h6v6"/>',
    cart: '<circle cx="9" cy="20" r="1.5"/><circle cx="18" cy="20" r="1.5"/><path d="M2 3h3l2.7 12.4a2 2 0 0 0 2 1.6h7.6a2 2 0 0 0 2-1.6L21 7H6"/>',
    refresh: '<path d="M21 12a9 9 0 1 1-3-6.7L21 8"/><path d="M21 3v5h-5"/>',
    plus: '<path d="M12 5v14M5 12h14"/>',
    ext: '<path d="M14 4h6v6M20 4l-9 9M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5"/>',
    play: '<path d="m7 4 13 8-13 8z"/>',
    sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/>',
    shield: '<path d="M12 3 4 6v6c0 5 3.5 8 8 9 4.5-1 8-4 8-9V6z"/><path d="m9 12 2 2 4-4"/>',
    moon: '<path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z"/>',
    truck: '<path d="M3 6h11v10H3zM14 9h4l3 3v4h-7"/><circle cx="7" cy="18" r="1.8"/><circle cx="17" cy="18" r="1.8"/>',
  };
  const icon = (n) => `<svg viewBox="0 0 24 24">${I[n] || ""}</svg>`;

  // ---------- Navigation ----------
  const NAV = [
    { id: "overview", label: "Overview", icon: "home" },
    { section: "Business" },
    { id: "fba", label: "FBA Business", icon: "box" },
    { id: "purchases", label: "Purchases", icon: "cart", count: "…" },
    { id: "shipments", label: "Shipments", icon: "truck" },
    { id: "money", label: "Money", icon: "pound" },
    { id: "claims", label: "Claims", icon: "shield", count: "…" },
    { id: "deals", label: "Deal Monitors", icon: "bolt", count: D.deals.monitors.reduce((a, m) => a + m.leadsToday, 0) },
    { section: "Personal" },
    { id: "important", label: "Important", icon: "alert", count: "…" },
    { id: "jobs", label: "Job Hunt", icon: "briefcase", count: D.jobs.matches.length },
    { id: "isa", label: "Stocks & Shares ISA", icon: "chart" },
    { id: "calendar", label: "Calendar", icon: "calendar" },
  ];

  function renderNav(active) {
    if ($("#nav").children.length) {
      document.querySelectorAll(".nav-item").forEach((a) => a.classList.toggle("active", a.getAttribute("href") === "#" + active));
      return moveGlider();
    }
    $("#nav").innerHTML = '<div class="nav-glider" id="glider"></div>' + NAV.map((n) =>
      n.section
        ? `<div class="nav-label">${n.section}</div>`
        : `<a class="nav-item ${n.id === active ? "active" : ""}" href="#${n.id}">${icon(n.icon)}<span>${n.label}</span>${n.count ? `<span class="count">${n.count}</span>` : ""}</a>`
    ).join("");
    moveGlider(true);
  }
  function moveGlider(instant) {
    const a = $(".nav-item.active"), g = $("#glider");
    if (!a || !g) return;
    if (instant) g.style.transition = "none";
    g.style.transform = `translateY(${a.offsetTop}px)`;
    g.style.height = a.offsetHeight + "px";
    g.style.opacity = 1;
    if (instant) requestAnimationFrame(() => (g.style.transition = ""));
  }

  // ---------- Charts (inline SVG) ----------
  // Charts are drawn after layout so they render at the container's real pixel width
  const charts = [];
  const deferred = (draw) => `<div class="chart" data-cid="${charts.push(draw) - 1}"></div>`;
  function drawCharts() {
    document.querySelectorAll(".chart[data-cid]").forEach((el) => {
      const w = Math.max(200, el.clientWidth);
      el.innerHTML = charts[el.dataset.cid](w);
    });
  }

  function areaChart(values, opts = {}) {
    if (values.length === 1) {
      values = [values[0], values[0]];
      if (opts.labels) opts = { ...opts, labels: [opts.labels[0], opts.labels[0]] };
      if (opts.overlay) opts = { ...opts, overlay: { ...opts.overlay, values: [opts.overlay.values[0], opts.overlay.values[0]] } };
    }
    if (!values.length) values = [0, 0];
    return deferred((w) => areaSvg(values, w, opts));
  }

  function areaSvg(values, w, { h = 220, color = "--accent", labels, fmt = (v) => v, bare = false, name, overlay, fitMin = false, id = "c" + Math.random().toString(36).slice(2, 7) } = {}) {
    const labelW = String(fmt(Math.round(Math.max(...values, ...(overlay ? overlay.values : []))))).length * 7 + 12;
    const pad = bare ? { t: 16, r: 0, b: 0, l: 0 } : { t: 10, r: 8, b: 26, l: Math.max(44, labelW) };
    const all = overlay ? values.concat(overlay.values) : values;
    const lo = Math.min(...all), hi = Math.max(...all);
    const max = fitMin ? hi + (hi - lo) * 0.12 : (hi || 1) * 1.12;
    const min = fitMin ? Math.max(0, lo - (hi - lo) * 0.15) : Math.min(0, lo);
    const x = (i) => pad.l + (i * (w - pad.l - pad.r)) / (values.length - 1);
    const y = (v) => pad.t + (1 - (v - min) / (max - min)) * (h - pad.t - pad.b);
    const pts = values.map((v, i) => [x(i), y(v)]);
    const curve = (pp) => pp.map((p, i) => {
      if (!i) return `M${p[0]},${p[1]}`;
      const [px, py] = pp[i - 1], cx = (px + p[0]) / 2;
      return `C${cx},${py} ${cx},${p[1]} ${p[0]},${p[1]}`;
    }).join(" ");
    const line = curve(pts);
    const opts2 = overlay ? { pts: overlay.values.map((v, i) => [x(i), y(v)]), c: css(overlay.color || "--blue") } : null;
    const c = css(color), grid = css("--border-soft"), muted = css("--muted");
    const ticks = 4;
    let g = "";
    for (let k = 0; k <= ticks && !bare; k++) {
      const v = min + ((max - min) * k) / ticks, yy = y(v);
      g += `<line x1="${pad.l}" x2="${w - pad.r}" y1="${yy}" y2="${yy}" stroke="${grid}" stroke-width="1"/>`;
      g += `<text x="${pad.l - 8}" y="${yy + 4}" fill="${muted}" font-size="11" text-anchor="end">${fmt(Math.round(v))}</text>`;
    }
    if (labels && !bare) {
      const step = Math.ceil(labels.length / 6);
      labels.forEach((l, i) => {
        if (i % step === 0 || i === labels.length - 1)
          g += `<text x="${x(i)}" y="${h - 6}" fill="${muted}" font-size="11" text-anchor="${i === labels.length - 1 ? "end" : i === 0 ? "start" : "middle"}">${l}</text>`;
      });
    }
    const tipFor = (i) => (labels ? labels[i] + " · " : "") +
      (overlay ? `${overlay.name}: ${fmt(overlay.values[i])} · ${name}: ${fmt(values[i])}` : fmt(values[i]));
    const hits = pts.map((p, i) =>
      `<rect x="${p[0] - (w / values.length) / 2}" y="0" width="${w / values.length}" height="${h}" fill="transparent" data-tip="${esc(tipFor(i))}" data-x="${p[0]}" data-y="${p[1]}"${opts2 ? ` data-y2="${opts2.pts[i][1]}"` : ""}/>`
    ).join("");
    const over = opts2 ? `
      <defs><linearGradient id="o${id}" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stop-color="${opts2.c}" stop-opacity=".16"/><stop offset="1" stop-color="${opts2.c}" stop-opacity="0"/></linearGradient></defs>
      <path class="fill-in" d="${curve(opts2.pts)} L${opts2.pts.at(-1)[0]},${h - pad.b} L${opts2.pts[0][0]},${h - pad.b} Z" fill="url(#o${id})"/>
      <path class="draw" pathLength="1" d="${curve(opts2.pts)}" stroke="${opts2.c}" stroke-width="1.8" fill="none" opacity=".9"/>
      <circle class="hover-dot hover-dot-2" r="4" fill="${opts2.c}" stroke="${css("--panel-solid")}" stroke-width="2" opacity="0"/>` : "";
    return `<svg viewBox="0 0 ${w} ${h}" style="width:${w}px;height:${h}px">
      <defs><linearGradient id="g${id}" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stop-color="${c}" stop-opacity="${bare ? ".38" : ".28"}"/><stop offset="1" stop-color="${c}" stop-opacity="0"/></linearGradient></defs>
      ${g}
      ${over}
      <path class="fill-in" d="${line} L${pts.at(-1)[0]},${h - pad.b} L${pts[0][0]},${h - pad.b} Z" fill="url(#g${id})"/>
      <filter id="f${id}"><feGaussianBlur stdDeviation="5"/></filter>
      <path class="draw" pathLength="1" d="${line}" stroke="${c}" stroke-width="3" fill="none" opacity=".55" filter="url(#f${id})"/>
      <path class="draw" pathLength="1" d="${line}" stroke="${c}" stroke-width="2.2" fill="none"/>
      <circle class="hover-dot" r="4.5" fill="${c}" stroke="${css("--panel-solid")}" stroke-width="2" opacity="0"/>
      ${hits}
    </svg>`;
  }

  function barChart(values, labels, opts = {}) {
    return deferred((w) => barSvg(values, labels, w, opts));
  }

  function barSvg(values, labels, w, { h = 150, color = "--accent", unit = "leads", every = 1 } = {}) {
    const pad = { t: 8, b: 24 }, max = Math.max(...values) * 1.1;
    const bw = (w / values.length) * 0.56;
    const c = css(color), muted = css("--muted");
    const bars = values.map((v, i) => {
      const cx = (w / values.length) * (i + 0.5), bh = (v / max) * (h - pad.t - pad.b);
      return `<rect class="bar" style="animation-delay:${i * 60 + 150}ms" x="${cx - bw / 2}" y="${h - pad.b - bh}" width="${bw}" height="${bh}" rx="5" fill="${c}" opacity="${i === values.length - 1 ? 1 : 0.45}" data-tip="${labels[i]} · ${v} ${unit}"/>
              ${i % every === every - 1 || i === values.length - 1 ? `<text x="${cx}" y="${h - 6}" fill="${muted}" font-size="11" text-anchor="${i === values.length - 1 ? "end" : "middle"}">${labels[i]}</text>` : ""}`;
    }).join("");
    return `<svg viewBox="0 0 ${w} ${h}" style="width:${w}px;height:${h}px">${bars}</svg>`;
  }

  function sparkline(values, color = "--accent", w = 120, h = 36) {
    const max = Math.max(...values), min = Math.min(...values);
    const pts = values.map((v, i) => `${(i / (values.length - 1)) * w},${h - 3 - ((v - min) / (max - min || 1)) * (h - 6)}`).join(" ");
    return `<svg viewBox="0 0 ${w} ${h}" style="width:${w}px;height:${h}px"><polyline points="${pts}" fill="none" stroke="${css(color)}" stroke-width="2" vector-effect="non-scaling-stroke"/></svg>`;
  }

  function donut(items, size = 170) {
    const r = 64, cxy = size / 2, circ = 2 * Math.PI * r;
    let off = 0;
    const arcs = items.map((it) => {
      const len = (it.weight / 100) * circ;
      const s = `<circle cx="${cxy}" cy="${cxy}" r="${r}" fill="none" stroke="${it.color.startsWith("--") ? css(it.color) : it.color}" stroke-width="18" stroke-dasharray="${Math.max(0.6, len - 2)} ${circ - Math.max(0.6, len - 2)}" stroke-dashoffset="${-off}" transform="rotate(-90 ${cxy} ${cxy})" data-tip="${it.label} · ${it.weight}%"/>`;
      off += len;
      return s;
    }).join("");
    return `<svg viewBox="0 0 ${size} ${size}" style="width:${size}px;height:${size}px">${arcs}</svg>`;
  }

  // Tooltips + hover dot for every chart on the page
  const tip = document.createElement("div");
  tip.className = "tooltip";
  document.body.appendChild(tip);
  document.addEventListener("mousemove", (e) => {
    const t = e.target.closest("[data-tip]");
    document.querySelectorAll(".hover-dot").forEach((d) => d.setAttribute("opacity", 0));
    if (!t) { tip.style.opacity = 0; return; }
    tip.textContent = t.dataset.tip;
    tip.style.opacity = 1;
    tip.style.left = e.clientX + 12 + "px";
    tip.style.top = e.clientY - 34 + "px";
    if (t.dataset.x) {
      const dot2 = t.closest("svg").querySelector(".hover-dot-2");
      if (dot2 && t.dataset.y2) { dot2.setAttribute("cx", t.dataset.x); dot2.setAttribute("cy", t.dataset.y2); dot2.setAttribute("opacity", 1); }
      const dot = t.closest("svg").querySelector(".hover-dot:not(.hover-dot-2)");
      dot.setAttribute("cx", t.dataset.x);
      dot.setAttribute("cy", t.dataset.y);
      dot.setAttribute("opacity", 1);
    }
  });

  // ---------- Shared bits ----------
  const dayLabels = (n) => Array.from({ length: n }, (_, i) => {
    const d = new Date(); d.setDate(d.getDate() - (n - 1 - i));
    return d.toLocaleDateString("en-GB", { day: "numeric", month: "short" });
  });
  const weekdayLabels = (n) => Array.from({ length: n }, (_, i) => {
    const d = new Date(); d.setDate(d.getDate() - (n - 1 - i));
    return i === n - 1 ? "Today" : d.toLocaleDateString("en-GB", { weekday: "short" });
  });

  const kpi = ({ label, value, delta, foot, ic, tint = "accent", spark }) => `
    <div class="card kpi">
      <div class="kpi-label"><span class="kpi-icon tint-${tint}">${icon(ic)}</span>${label}</div>
      <div class="row-flex" style="justify-content:space-between;align-items:flex-end">
        <div class="kpi-value">${value}</div>${spark || ""}
      </div>
      <div class="kpi-foot">${delta !== undefined ? `<span class="delta ${delta >= 0 ? "up" : "down"}">${delta >= 0 ? "▲" : "▼"} ${Math.abs(delta).toFixed(1)}%</span>` : "<span></span>"}<span>${foot || ""}</span></div>
    </div>`;

  const statusChip = (s) => ({
    ok: '<span class="chip tint-green"><span class="dot ok" style="box-shadow:none;width:6px;height:6px"></span>Running</span>',
    warn: '<span class="chip tint-amber"><span class="dot warn" style="box-shadow:none;width:6px;height:6px"></span>Delayed</span>',
    err: '<span class="chip tint-red">Stopped</span>',
    idle: '<span class="chip" style="background:var(--panel-2);color:var(--text-2)">Idle</span>',
  }[s]);

  const sourceTint = { Argos: "red", "TK Maxx": "accent", HUKD: "amber", LeadSite: "green", Currys: "blue", Discord: "accent" };
  const kindColor = { fba: "--accent", job: "--green", life: "--amber" };
  const roiChip = (r) => r === null || r === undefined ? '<span class="cell-sub">—</span>' : `<span class="chip tint-${r >= 30 ? "green" : r >= 15 ? "blue" : "amber"}">${r}%</span>`;
  const initials = (s) => s.split(/\s+/).slice(0, 2).map((w) => w[0]).join("").toUpperCase();

  const pageHead = (title, sub, actions = "") =>
    `<div class="page-head"><div><h1>${title}</h1><p>${sub}</p></div><div class="actions">${actions}</div></div>`;

  function greeting() {
    const h = new Date().getHours();
    return h < 12 ? "Good morning" : h < 18 ? "Good afternoon" : "Good evening";
  }

  const URGENT_EV = /deadline|due\b|asap|to do|assessment|online test|interview|collect|expires?/i;
  function agenda(items) {
    if (!items.length) return `<div class="empty">Nothing scheduled</div>`;
    return `<div class="list">${items.map((e) => `
      <div class="list-item ${e.d === 0 && URGENT_EV.test(e.title) ? "urgent" : ""}">
        <span class="agenda-time">${e.t}</span>
        <span class="agenda-bar" style="background:var(${kindColor[e.kind]})"></span>
        <div class="list-body"><div class="list-title">${esc(e.title)}</div><div class="list-meta">${{ fba: "Business", job: "Job hunt", life: "Personal" }[e.kind]}${e.end ? " · until " + e.end : ""}${e.location ? " · " + esc(e.location) : ""}</div></div>
      </div>`).join("")}</div>`;
  }

  const STATUS_LABEL = { bought: "✅ Bought", declined: "✕ Declined", oos: "⌀ Out of stock" };
  function leadsTable(leads, limit, opts = {}) {
    // Discord-check leads age from when Claude found them (7 Nov 2026); say so when that's well after the post time
    const foundLate = (l) => l.postedAt && l.time && Math.abs(new Date(l.time) - new Date(l.postedAt)) > 15 * 60000;
    const when = (l) => l.time && l.time.includes("T") ? (foundLate(l) ? "Found " : "") + relTime(l.time) : l.time;
    const posted = (l) => l.postedAt ? new Date(l.postedAt).toLocaleString("en-GB", { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : "";
    const mainLabel = (u) => u.includes("amazon.co.uk") ? "Amazon" : u.includes("leadsitedeals") ? "LeadSite lead" : u.includes("hotukdeals") ? "HUKD" : "Open";
    const linkSet = (l) => [
      l.url ? `<a class="link" href="${esc(l.url)}" target="_blank" rel="noopener">${mainLabel(l.url)}</a>` : "",
      l.supplierUrl ? `<a class="link" href="${esc(l.supplierUrl)}" target="_blank" rel="noopener">Supplier${l.store ? " (" + esc(l.store) + ")" : ""}</a>` : "",
      (l.sasUrl || l.asin) ? `<a class="link" href="${esc(l.sasUrl || "https://sas.selleramp.com/sas/lookup?SasLookup%5Bsearch_term%5D=" + l.asin)}" target="_blank" rel="noopener">SAS</a>` : "",
      l.keepa ? `<a class="link" href="${esc(l.keepa)}" target="_blank" rel="noopener">Keepa</a>` : "",
      l.discordUrl ? `<a class="link" href="${esc(l.discordUrl)}" target="_blank" rel="noopener">Discord post</a>` : "",
    ].filter(Boolean).join(" · ");
    const statusTint = (s) => s === "bought" ? "green" : s === "oos" ? "amber" : "red";
    const stockLine = (r) => {   // the shop's stock count where its page shows one: latest + the count before it (hover for all changes)
      if (!r || r.stock == null) return "";
      const at = (s) => new Date(s).toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
      const h = r.stockHistory || [], prev = h.length > 1 ? h[h.length - 2] : null;
      return `<div class="cell-sub" title="${esc(h.map((x) => at(x.at) + ": " + x.count).join("\n"))}">📦 ${r.stock} in stock · ${esc(at(r.stockAt))}${prev ? ` · was ${prev.count} on ${esc(at(prev.at))}` : ""}</div>`;
    };
    const actions = (l) => {
      if (!opts.actions || !l.key) return "";
      if (l.status) {
        const r = l.restock;   // restock watcher: Bought/OOS leads re-checked every hour for 30 days
        const watch = !r || l.status === "declined" ? "" : r.passing && r.inStock   // a page we couldn't read this round isn't "back in stock"
          ? `<span class="chip tint-green" title="Checked ${esc(r.checked || "")}">🔁 Back in stock · ${gbp(r.buy)} · ~${gbp(r.profit)} profit · ${Math.round(r.roi)}%</span>`
          : `<div class="cell-sub" title="Re-checked every hour for 30 days; out-of-stock leads go back in Profit leads when they pass again">👀 Watching · ${r.inStock === false ? "out of stock" : r.inStock ? `now ${gbp(r.buy)}${r.profit != null ? " (" + gbp(r.profit) + " profit)" : ""}${r.note ? " · " + esc(r.note) : ""}` : "can't check"} · ${esc((r.checked || "").slice(11, 16))}</div>`;
        return `<div class="lead-actions">${watch}${stockLine(r)}<span class="chip tint-${statusTint(l.status)}">${STATUS_LABEL[l.status]}</span><button class="mini-btn" data-lead-status="active" data-key="${esc(l.key)}">↩ Back to leads</button></div>`;
      }
      return `<div class="lead-actions"><button class="mini-btn ok" data-lead-status="bought" data-key="${esc(l.key)}">✅ Bought</button><button class="mini-btn no" data-lead-status="declined" data-key="${esc(l.key)}">✕ Declined</button><button class="mini-btn oos" data-lead-status="oos" data-key="${esc(l.key)}">⌀ OOS</button></div>`;
    };
    return `<div class="table-wrap"><table>
      <thead><tr><th>Product</th><th>Source</th><th class="num">Buy</th><th class="num">Sell</th><th class="num">Profit</th><th class="num">ROI</th><th class="num">When</th>${opts.actions ? '<th class="num"></th>' : ""}</tr></thead>
      <tbody>${(opts.actions ? [...leads].sort((a, b) => (b.restock && b.restock.passing && b.restock.inStock ? 1 : 0) - (a.restock && a.restock.passing && a.restock.inStock ? 1 : 0)) : leads).slice(0, limit).map((l) => {
        const suspect = l.roi != null && l.roi > 300;
        const meta = [l.tag, l.spm ? l.spm + "/mo" : "", l.via && l.via !== l.tag && l.via !== "LeadSite" && l.source !== "Discord" ? l.via : ""].filter(Boolean).join(" · ");
        return `
        <tr class="lead-row">
          <td>${l.restockedAt ? `<span class="chip tint-blue" title="You marked it out of stock; the restock watcher found it back in stock and still profitable at today's prices on ${esc(l.restockedAt.replace("T", " "))}">🔁 Back in stock ${esc(relTime(l.restockedAt))}</span> ` : ""}${l.topPick ? `<span class="chip tint-green top-pick" title="${esc(l.pickWhy || "Matches what you usually buy")}">★ Top pick</span> ` : ""}${l.euPlug ? `<span class="chip tint-amber" title="Mains-powered item bought from Amazon EU: usually ships with an EU plug">🔌 EU plug likely</span> ` : ""}<div class="cell-main" style="max-width:340px;overflow:hidden;text-overflow:ellipsis">${esc(l.title)}</div>
            <div class="cell-sub">${esc(meta)}</div>
            <div class="cell-sub lead-links">${linkSet(l)}</div></td>
          <td><span class="chip tint-${sourceTint[l.source] || "blue"}">${esc(l.source)}</span></td>
          <td class="num">${l.buy != null ? gbp(l.buy) : "—"}${l.was ? `<div class="cell-sub" style="text-decoration:line-through">${gbp(l.was)}</div>` : ""}</td>
          <td class="num">${l.sell != null ? gbp(l.sell) : "—"}</td>
          <td class="num ${l.profit != null && l.profit < 0 ? "down" : "up"}" style="font-weight:600">${l.profit != null ? gbp(l.profit) : "—"}</td>
          <td class="num">${l.roi != null ? (suspect ? `<span class="chip tint-red" title="ROI this high usually means a wrong Amazon match">${l.roi}% · check match</span>` : roiChip(l.roi)) : "—"}</td>
          <td class="num cell-sub">${esc(when(l) || "")}${l.postedAt ? `<div class="cell-sub" title="Posted on Discord">Posted ${esc(posted(l))}</div>` : ""}</td>
          ${opts.actions ? `<td class="num">${actions(l)}</td>` : ""}
        </tr>`;
      }).join("")}</tbody></table></div>`;
  }

  // ---------- Views ----------
  // ---------- AI brief (overview) ----------
  function aiBrief() {
    const L = [];
    const b = (x) => `<b>${x}</b>`;
    if (D.fbaLive) L.push(["fba", `FBA today: ${b(gbp(D.fba.today.profit))} profit on ${b(D.fba.today.units ?? 0)} units, ${b(gbp(D.fba.month.profit))} so far this month.`]);
    else if (D.fbaStatus && D.fbaStatus.needsLogin) L.push(["warn", `FBA feed offline. SellerFuse needs you to log in again (connect-sellerfuse.bat).`]);
    try {
      const open = D.dealsLive ? D.deals.leads.filter((l) => isProfitLead(l) && !l.status) : [];
      if (open.length) L.push(["deals", `${b(open.length)} open profit leads waiting for a decision.`]);
    } catch {}
    try {
      if (D.important && D.important.configured) {
        const hi = impItems().filter((x) => x.priority === 1);
        L.push([hi.length ? "warn" : "ok", hi.length ? `${b(hi.length)} high-priority emails need attention: ${esc(hi[0].subject.slice(0, 60))}.` : "No high-priority emails right now."]);
      }
    } catch {}
    const codes = (D.otp.codes || []).filter((c) => c.today);
    if (codes.length) L.push(["warn", `${b(codes.length)} delivery code${codes.length > 1 ? "s" : ""} arrived today.`]);
    const now = new Date(), hm = `${String(now.getHours()).padStart(2, "0")}:${String(now.getMinutes()).padStart(2, "0")}`;
    const nextEv = (D.calendar || []).filter((e) => e.d === 0 && (!e.t || e.t >= hm))[0] || (D.calendar || []).find((e) => e.d === 1);
    if (nextEv) L.push(["cal", `Next up: ${b(esc(nextEv.title))}${nextEv.t ? " at " + nextEv.t : ""}${nextEv.d === 1 ? " tomorrow" : ""}.`]);
    const clo = D.claimsHub && D.claimsHub.overview;
    if (clo && clo.atRisk14 && clo.atRisk14.value) L.push(["warn", `${b(gbp(clo.atRisk14.value))} in claims hits its deadline within 14 days.`]);
    if (D.isaLive) L.push(["ok", `ISA at ${b(gbp(D.isa.value))}, ${D.isa.dayChangePct >= 0 ? "up" : "down"} ${Math.abs(D.isa.dayChangePct).toFixed(2)}% today.`]);
    if (!L.length) L.push(["ok", "All systems nominal. Waiting for live data…"]);
    return `
      <div class="card ai-brief span-12">
        <div class="ai-orb"><i></i><i></i><i></i></div>
        <div class="brief-body">
          <div class="brief-head"><span class="eyebrow">AI brief</span><span class="brief-status"><span class="dot ok"></span>analysing ${L.length} signals</span></div>
          ${L.slice(0, 6).map(([k, t]) => `<div class="brief-line k-${k}"><span class="brief-dot"></span><span class="brief-text">${t}</span></div>`).join("")}
        </div>
      </div>`;
  }

  const views = {};

  // Selected-range figures, falling back to month-to-date until the first range load finishes
  function rangeNow() {
    const rd = D.rangeData && D.rangeData.current ? D.rangeData : null;
    const f = D.fba;
    const rc = rd ? rd.current : D.range.label === "Today" ? f.today : { profit: f.month.profit, sales: f.month.sales, units: f.month.units, margin: f.month.margin ?? f.today.margin, roi: f.month.roi };
    return { rd, rc };
  }
  const deltaSpan = (n) => n === null || n === undefined ? "" :
    `<span class="delta ${n >= 0 ? "up" : "down"}">${n >= 0 ? "▲" : "▼"} ${Math.abs(n).toFixed(1)}% vs previous period</span>`;

  // ---------- Money at stake (top of Home) · PC only (30 Oct 2026) ----------
  // Every open item with money attached, largest first, for the Sunday 18:00 close-the-loops slot. Data: /api/stake (stake.py).
  D.stake = { loading: true };
  let stakeAll = false, stakeKind = "All", stakeAdd = false, stakeUndo = null;
  const STAKE_TINT = { "Card payment due": "red", "Refund owed": "amber", "Units missing": "amber", "VAT invoice missing": "blue",
    "Gift / refund card": "green", "Claim to file": "accent", "Reimbursement pending": "accent" };
  const STAKE_PAGE = { "#purchases": "Purchases", "#claims": "Claims", "#money": "Money", "#overview": "Home" };
  const dueText = (iso) => {
    if (!iso) return "";
    const d = Math.round((new Date(iso + "T12:00") - new Date(new Date().toDateString() + " 12:00")) / 864e5);
    return d < 0 ? `${-d} day${d === -1 ? "" : "s"} overdue` : d === 0 ? "due today" : `due in ${d} day${d === 1 ? "" : "s"}`;
  };
  const stakeAge = (r) => r.due ? dueText(r.due) : r.age == null ? "" : r.age <= 0 ? "today" : `${r.age} day${r.age === 1 ? "" : "s"} old`;
  const whenText = (iso) => iso ? new Date(iso).toLocaleString("en-GB", { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : "never";
  function stakeCard() {
    const S = D.stake || {};
    const head = (sub, extra = "") => `<div class="card-head"><div><div class="card-title">💷 Money at stake</div><div class="card-sub">${sub}</div></div>${extra}</div>`;
    if (S.webBlocked) return `<div class="card stake-card">${head("PC only")}</div>`;
    if (S.loading) return `<div class="card stake-card">${head("Working it out…")}</div>`;
    if (S.error || !S.rows) return `<div class="card stake-card">${head(esc(S.error || "Couldn't load it"))}</div>`;
    const rows = S.rows.filter((r) => stakeKind === "All" || r.kind === stakeKind);
    const shown = stakeAll ? rows : rows.slice(0, 10);
    return `<div class="card stake-card">
      ${head(`<b>${gbp(S.total, 0)}</b> across ${S.rows.length} open items · last cleared ${esc(whenText(S.lastCleared))}${S.doneCount ? ` · ${S.doneCount} ticked done` : ""} · your Sunday 18:00 slot`,
        `<div class="row-flex" style="gap:6px"><button class="btn" id="stakeAddOpen">${icon("plus")}Add</button><button class="btn primary" id="stakeCleared" title="Stamp now as the time you went through the list">✓ Week cleared</button></div>`)}
      <div class="stake-kinds"><button class="stake-kind ${stakeKind === "All" ? "on" : ""}" data-stake-kind="All">All · ${gbp(S.total, 0)}</button>${Object.entries(S.byKind || {}).map(([k, v]) =>
        `<button class="stake-kind ${stakeKind === k ? "on" : ""}" data-stake-kind="${esc(k)}">${esc(k)} · ${gbp(v, 0)}</button>`).join("")}</div>
      ${stakeAdd ? `<div class="stake-add"><input id="stakeAddTitle" placeholder="What is it? e.g. Argos gift card" maxlength="120">
        <input id="stakeAddAmount" type="number" step="0.01" min="0" placeholder="£ amount"><input id="stakeAddAction" placeholder="Next step (optional)" maxlength="200">
        <button class="mini-btn ok" id="stakeAddSave">Save</button><button class="mini-btn" id="stakeAddCancel">Cancel</button></div>` : ""}
      ${stakeUndo ? `<div class="cell-sub stake-undo">Ticked “${esc(stakeUndo.title.slice(0, 60))}” done · <a href="#" class="link" id="stakeUndo">Undo</a></div>` : ""}
      <div class="stake-list">${shown.map((r) => `
        <div class="stake-row ${r.urgent ? "urgent" : ""}">
          <div class="stake-amt" title="${r.estimate ? "Estimate: VAT worked out as order total ÷ 6 where the shop's figure isn't known" : ""}">${r.estimate ? "≈ " : ""}${gbp(r.amount)}</div>
          <div class="stake-body"><div class="list-title"><span class="chip tint-${STAKE_TINT[r.kind] || "accent"}">${esc(r.kind)}</span> ${esc(r.title)}</div>
            <div class="list-meta">${esc(r.action)}${r.changed ? ` · <b>${esc(r.changed)}</b>` : ""}</div></div>
          <div class="stake-age cell-sub">${esc(stakeAge(r))}</div>
          <div class="stake-acts">${r.link ? `<a class="mini-btn" href="${esc(r.link)}" target="_blank" rel="noopener">Open ↗</a>` : ""}<a class="mini-btn" href="${esc(r.page)}">${esc(STAKE_PAGE[r.page] || "Open")}</a><button class="mini-btn ok" data-stake-done="${esc(r.key)}">✓ Done</button></div>
        </div>`).join("") || `<div class="empty">Nothing at stake ✓</div>`}</div>
      ${rows.length > 10 ? `<button class="btn" id="stakeAll" style="margin-top:12px">${stakeAll ? "Show the top 10" : `Show all ${rows.length}`}</button>` : ""}
    </div>`;
  }
  async function loadStake(force) {
    try { D.stake = await getJSON("/api/stake" + (force ? "?refresh=1" : "")); } catch { return; }
    if ((location.hash.slice(1).split("?")[0] || "overview") === "overview") render();
  }
  const stakePost = (path, body) => fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) }).then((r) => r.json());
  document.addEventListener("click", async (e) => {
    const k = e.target.closest("[data-stake-kind]");
    if (k) { stakeKind = k.dataset.stakeKind; render(); return; }
    if (e.target.closest("#stakeAll")) { stakeAll = !stakeAll; render(); return; }
    if (e.target.closest("#stakeAddOpen")) { stakeAdd = !stakeAdd; render(); setTimeout(() => $("#stakeAddTitle")?.focus(), 30); return; }
    if (e.target.closest("#stakeAddCancel")) { stakeAdd = false; render(); return; }
    if (e.target.closest("#stakeAddSave")) {
      const r = await stakePost("/api/stake/add", { title: $("#stakeAddTitle").value, amount: $("#stakeAddAmount").value, action: $("#stakeAddAction").value });
      if (!r.ok) { alert(r.error || "Couldn't save it"); return; }
      stakeAdd = false; loadStake(true); return;
    }
    const d = e.target.closest("[data-stake-done]");
    if (d) {
      const row = (D.stake.rows || []).find((r) => r.key === d.dataset.stakeDone);
      if (!row) return;
      d.disabled = true;
      const r = await stakePost("/api/stake/done", { key: row.key, amount: row.amount, done: true });
      if (!r.ok) { d.disabled = false; alert(r.error || "Couldn't save it"); return; }
      stakeUndo = row; loadStake(true); return;
    }
    if (e.target.closest("#stakeUndo")) {
      e.preventDefault();
      if (stakeUndo) await stakePost("/api/stake/done", { key: stakeUndo.key, amount: stakeUndo.amount, done: false });
      stakeUndo = null; loadStake(true); return;
    }
    if (e.target.closest("#stakeCleared")) { await stakePost("/api/stake/cleared"); stakeUndo = null; loadStake(true); }
  });
  setTimeout(loadStake, 1500);
  setInterval(loadStake, 5 * 60 * 1000);

  views.overview = () => {
    const { rd, rc } = rangeNow();
    const f = D.fba, isaGain = D.isa.value - D.isa.invested;
    const today = D.calendar.filter((e) => e.d === 0);
    const leadsToday = D.deals.monitors.reduce((a, m) => a + m.leadsToday, 0);
    const mons = D.dealsLive ? D.deals.monitors.filter((m) => !m.manual) : [];
    const dateStr = new Date().toLocaleDateString("en-GB", { weekday: "long", day: "numeric", month: "long" });
    const mini = (ic, tint, label, value, sub, spark) => `
      <div class="card mini">
        <span class="kpi-icon tint-${tint}">${icon(ic)}</span>
        <div class="list-body"><div class="card-sub">${label}</div><div class="kpi-value">${value}</div><div class="card-sub">${sub}</div></div>
        ${spark || ""}
      </div>`;
    return `
      ${pageHead(`${greeting()}, ${D.user.name}`, `${dateStr}${mons.length ? ` · ${mons.filter((m) => m.running).length} of ${mons.length} monitors running` : ""}`,
        `<button class="btn" id="openPalette">${icon("bolt")}Quick jump <kbd style="margin-left:4px">Ctrl K</kbd></button>`)}
      ${stakeCard()}
      ${(D.otp.codes || []).some((c) => c.today) ? `
      <div class="card otp-banner" style="margin-bottom:16px">
        <div class="card-head"><div><div class="card-title">📦 Delivery codes today</div><div class="card-sub">Paste prep codes into your prep Discord ticket</div></div><a class="link" href="#important">All codes</a></div>
        ${otpCards(D.otp.codes.filter((c) => c.today), true)}
      </div>` : ""}
      ${keepaBanner()}
      <div class="grid">
        ${aiBrief()}
        ${recapCard()}
        <div class="card hero span-8 range-scope ${D.rangeLoading ? "is-loading" : ""}">
          <div class="hero-glow"></div>
          <div class="hero-top">
            <div>
              <div class="hero-label"><span class="dot ok"></span>FBA · ${esc(D.range.label)}</div>
              <div class="hero-figures">
                <div><div class="hero-cap"><i style="background:var(--accent)"></i>Profit</div><div class="hero-value">${gbp(rc.profit)}</div></div>
                <div><div class="hero-cap"><i style="background:var(--blue)"></i>Sales</div><div class="hero-value hero-value-2">${gbp(rc.sales)}</div></div>
              </div>
              <div class="hero-meta">
                ${rd && rd.change.profit != null ? `<span>Profit ${deltaSpan(rd.change.profit).replace(" vs previous period", "")}</span>` : ""}
                ${rd && rd.change.sales != null ? `<span>Sales ${deltaSpan(rd.change.sales).replace(" vs previous period", "")}</span>` : ""}
                ${rd ? `<span class="cell-sub">vs previous period</span>` : ""}
                <span>Units <b>${rc.units ?? "—"}</b></span>
                <span>Margin <b>${rc.margin != null ? Number(rc.margin).toFixed(1) + "%" : "—"}</b></span>
                <span>ROI <b>${rc.roi != null ? Number(rc.roi).toFixed(1) + "%" : "—"}</b></span>
              </div>
            </div>
            ${rangeButton()}
          </div>
          ${D.rangeError || D.fbaStatus.needsLogin ? `<div class="banner" style="margin:14px 0 0">${icon("alert")}<span>${D.fbaStatus.needsLogin ? (D.fbaStatus.stale ? `SellerFuse login expired, so these are your last saved figures (${esc(D.fbaStatus.updated || "")}), not live. ` : "SellerFuse login expired, so no figures to show. ") + "Double-click connect-sellerfuse.bat to log in again." : esc(D.rangeError)}</span></div>` : ""}
          ${areaChart(rd ? rd.profit : f.profit30, { labels: rd ? rd.labels : f.labels || dayLabels(30), fmt: (v) => "£" + v.toLocaleString("en-GB"), h: 190, bare: true,
            name: "Profit", overlay: { values: rd ? rd.sales : f.sales30, color: "--blue", name: "Sales" } })}
        </div>

        <div class="stack span-4">
          ${mini("chart", "blue", "Stocks & Shares ISA", gbp(D.isa.value), `<span class="delta ${D.isa.dayChangePct >= 0 ? "up" : "down"}">${D.isa.dayChangePct >= 0 ? "▲" : "▼"} ${Math.abs(D.isa.dayChangePct).toFixed(2)}%</span> today · ${D.isa.return != null ? gbp(D.isa.return, 0) + " return" : gbp(isaGain, 0) + " gain"}`, sparkline(D.isa.history.slice(-60), "--blue", 80, 34))}
          ${D.dealsLive
            ? mini("bolt", "amber", "Deal leads today", D.deals.profitToday, `${D.deals.totals.running}/${D.deals.totals.count} monitors running · ${D.deals.monitors.find((m) => m.id === "hukd")?.leadsToday ?? 0} HUKD posts`, sparkline(D.deals.leads7, "--amber", 80, 34))
            : mini("bolt", "amber", "Deal leads today", leadsToday, `${D.deals.monitors.filter((m) => m.status === "ok").length} monitors live`, sparkline(D.deals.leads7, "--amber", 80, 34))}
          ${D.jobsLive
            ? mini("briefcase", "green", "Job hunt", `${D.jobs.counts.goodWeek} top matches`, `${D.jobs.counts.appliedWeek} applied this week · ${D.jobs.inProcess.length} in process`)
            : mini("briefcase", "green", "Job hunt", `${D.jobs.matches.length} new matches`, `${D.jobs.appliedThisWeek} applied this week · ${D.jobs.followUps.length} follow-ups`)}
        </div>

        <div class="card flush span-8">
          <div class="card-head"><div><div class="card-title">Latest deal leads</div><div class="card-sub">LeadSite · Discord</div></div><a class="link" href="#deals">View all</a></div>
          <div style="margin-top:8px">${leadsTable(D.dealsLive ? D.deals.leads.filter((l) => isProfitLead(l) && !l.status) : D.deals.leads, 6)}</div>
        </div>

        <div class="card span-4">
          <div class="card-head"><div class="card-title">Today</div><a class="link" href="#calendar">Calendar</a></div>
          ${agenda(today)}
        </div>

        <div class="card span-6">
          <div class="card-head"><div><div class="card-title">Deadline radar</div><div class="card-sub">${window.claimsRadarSub ? window.claimsRadarSub() : "Claims & deadlines"}</div></div><a class="link" href="#claims">All claims</a></div>
          ${window.claimsRadar ? window.claimsRadar(5) : ""}
        </div>

        <div class="card span-6">
          <div class="card-head"><div><div class="card-title">Important emails</div><div class="card-sub">${D.important && D.important.configured ? `${impItems().filter((x) => x.priority === 1).length} high priority` : "Gmail"}</div></div><a class="link" href="#important">Open</a></div>
          ${D.important && D.important.configured
            ? (impItems().length ? `<div class="list">${impItems().slice(0, 5).map((x) => `
              <a class="list-item action-item ${x.priority === 1 && x.unread ? "urgent" : ""}" href="${esc(x.url)}" target="_blank" rel="noopener">
                <span class="kpi-icon tint-${prioTint[x.priority]}">${icon(catIcon[x.category] || "alert")}</span>
                <div class="list-body"><div class="list-title">${x.unread ? "● " : ""}${esc(x.subject)}${x.count > 1 ? ` <span class="cell-sub">×${x.count}</span>` : ""}</div><div class="list-meta">${esc(x.reason)} · ${esc(x.from)}</div></div>
                <div class="list-right cell-sub">${relTime(x.received)}</div></a>`).join("")}</div>` : `<div class="empty">Nothing important ✓</div>`)
            : `<div class="banner" style="margin:0">${icon("alert")}<span>Add a Gmail app password to switch this on — see the Important page.</span></div>`}
        </div>

        <div class="card span-12">
          <div class="card-head"><div class="card-title">Job pipeline</div><a class="link" href="#jobs">Open</a></div>
          ${pipeline()}
        </div>
      </div>`;
  };

  function pipeline() {
    const top = Math.max(1, ...D.jobs.pipeline.map((s) => s.n));
    return `<div class="pipeline">${D.jobs.pipeline.map((s) => `
      <div class="stage"><div class="stage-n">${s.n.toLocaleString("en-GB")}</div><div class="stage-l">${s.label}</div>
      <div class="progress"><div style="width:${Math.max(3, (s.n / top) * 100)}%"></div></div></div>`).join("")}</div>`;
  }

  function fbaBanner() {
    const st = D.fbaStatus || {};
    if (st.loading || st.configured === null) return `<div class="banner ok">${icon("refresh")}Fetching your figures from SellerFuse…</div>`;
    if (st.needsLogin) return `<div class="banner">${icon("alert")}<span>SellerFuse login expired${st.stale ? `, so these are your <b>last saved figures</b> (${esc(st.updated || "")}), not live` : ", so there are no figures to show"}. Double-click <code>connect-sellerfuse.bat</code> in <code>Documents\\command-centre</code> and log in (tick Remember me).</span></div>`;
    if (!st.configured) return `<div class="banner">${icon("alert")}<span>No SellerFuse figures yet. Connect SellerFuse once by double-clicking <code>connect-sellerfuse.bat</code> in <code>Documents\\command-centre</code> and logging in.</span></div>`;
    return (st.errors || []).map((e) => `<div class="banner">${icon("alert")}<span>${esc(e)}</span></div>`).join("")
      + (st.backfillPending ? `<div class="banner ok">${icon("clock")}<span>SellerFuse is still loading your back data (requested 10 Nov 2026), so totals that reach back before about 6 Nov 2026 are low for now. They fill in by themselves once SellerFuse finishes.</span></div>` : "");
  }

  const signed = (n) => n === null || n === undefined ? undefined : Number(n);

  views.fba = () => {
    const f = D.fba, m = f.month, y = f.yesterday || {}, inv = f.inventory || {};
    const { rd, rc } = rangeNow();
    const top = rd ? rd.topProducts : f.topProducts;
    const projPct = m.projectedProfit ? Math.min(100, (m.profit / m.projectedProfit) * 100) : null;
    const labels = f.labels || dayLabels(30);
    const alerts = [...((D.amz || {}).alerts || []), ...(f.alerts || [])];
    return `
      ${pageHead("FBA Business", `Amazon live for sales, orders and stock · SellerFuse for profit${D.fbaLive ? ` (updated ${D.fbaStatus.updated})` : ""}`,
        `${rangeButton()}<button class="btn" id="fbaRefresh">${icon("refresh")}Refresh</button><a class="btn" href="https://app.sellerfuse.com/dashboard" target="_blank" rel="noopener">${icon("ext")}Open SellerFuse</a>`)}
      ${fbaBanner()}
      <div class="grid">
        ${amzLive()}${amzOrders()}${amzStock()}
        ${(() => {
          // Every card follows the date picker (defaults to Today); pick "Yesterday" to see yesterday
          const ch = rd && rd.change ? rd.change : {}, lbl = esc(D.range.label);
          const card = (html) => `<div class="span-3 range-scope ${D.rangeLoading ? "is-loading" : ""}"><div class="range-dep">${html}</div></div>`;
          return card(kpi({ label: `Profit · ${lbl}`, value: gbp(rc.profit), delta: signed(ch.profit), foot: ch.profit != null ? "vs previous period" : "", ic: "pound", tint: "green" }))
            + card(kpi({ label: `Sales · ${lbl}`, value: gbp(rc.sales), delta: signed(ch.sales), foot: ch.sales != null ? "vs previous period" : "", ic: "chart", tint: "blue" }))
            + card(kpi({ label: `Units · ${lbl}`, value: rc.units ?? "—", delta: signed(ch.units), foot: rc.orders != null ? `${rc.orders} orders` : "", ic: "box", tint: "accent" }))
            + card(kpi({ label: `ROI · ${lbl}`, value: rc.roi != null ? Number(rc.roi).toFixed(1) + "%" : "—", foot: rc.margin != null ? `${Number(rc.margin).toFixed(1)}% margin` : "profit / cost", ic: "trend", tint: "amber" }));
        })()}

        <div class="card span-8 range-scope ${D.rangeLoading ? "is-loading" : ""}">
          ${D.rangeError && !D.fbaStatus.needsLogin ? `<div class="banner">${icon("alert")}<span>${esc(D.rangeError)}</span></div>` : ""}
          <div class="card-head">
            <div><div class="card-title">Sales vs profit</div><div class="card-sub range-dep">${esc(D.range.label)} · ${gbp(rc.sales, 0)} sales · ${gbp(rc.profit, 0)} profit ${deltaSpan(rd ? rd.change.profit : null)}</div></div>
            <div class="chart-legend"><span><i style="background:var(--accent)"></i>Sales</span><span><i style="background:var(--green)"></i>Profit</span></div>
          </div>
          ${areaChart(rd ? rd.sales : f.sales30, { labels: rd ? rd.labels : labels, fmt: (v) => "£" + v.toLocaleString("en-GB"), h: 160 })}
          <div style="height:10px"></div>
          ${areaChart(rd ? rd.profit : f.profit30, { labels: rd ? rd.labels : labels, fmt: (v) => "£" + v.toLocaleString("en-GB"), h: 120, color: "--green" })}
        </div>

        <div class="card span-4">
          <div class="card-head"><div class="card-title">Month projection</div><span class="card-sub">${new Date().toLocaleDateString("en-GB", { month: "long" })}</span></div>
          <div class="kpi-value">${gbp(m.profit, 0)} <span class="card-sub" style="font-size:14px;font-weight:500">/ ${m.projectedProfit ? gbp(m.projectedProfit, 0) : "—"} expected</span></div>
          <div class="progress" style="margin:12px 0 6px;height:8px"><div style="width:${projPct ?? 0}%"></div></div>
          <div class="card-sub">${m.projectedSales ? `On track for ${gbp(m.projectedSales, 0)} sales` : `${gbp(m.sales, 0)} sales so far`}</div>
          <div style="height:22px"></div>
          <div class="card-title" style="margin-bottom:12px">Stock on hand</div>
          <div class="monitor-stats">
            <div><b>${inv.units ?? "—"}</b><span>Units</span></div>
            <div><b>${inv.cost !== undefined ? gbp(inv.cost, 0) : "—"}</b><span>At cost</span></div>
            <div><b>${inv.profit !== undefined ? gbp(inv.profit, 0) : "—"}</b><span>Profit in stock</span></div>
          </div>
          ${alerts.length ? `<div style="height:20px"></div><div class="card-title" style="margin-bottom:12px">Needs attention</div>
          <div class="list">${alerts.map((a) => `
            <div class="list-item"><span class="dot ${{ red: "err", amber: "warn", green: "ok" }[a.type]}"></span>
            <div class="list-body"><div class="list-title" style="white-space:normal">${esc(a.title)}</div><div class="list-meta">${esc(a.meta)}</div></div></div>`).join("")}</div>` : ""}
        </div>

        ${taxCodeCard()}

        <div class="card flush span-12">
          <div class="card-head"><div><div class="card-title">Top sellers</div><div class="card-sub">${esc(D.range.label)} · by profit</div></div></div>
          <div class="table-wrap" style="margin-top:8px"><table>
            <thead><tr><th>Product</th><th class="num">Units</th><th class="num">Sales</th><th class="num">Profit</th><th class="num">ROI</th><th class="num">Margin</th></tr></thead>
            <tbody>${top.length ? "" : `<tr><td colspan="6" class="cell-sub" style="text-align:center;padding:30px">No sales in this range</td></tr>`}${top.map((p, i) => `
              <tr>
                <td><div class="row-flex">${p.image ? `<img class="thumb" src="${esc(p.image)}" alt="" style="object-fit:contain;background:#fff;padding:2px">` : `<span class="thumb tint-${["accent", "blue", "amber", "green", "red"][i % 5]}">${initials(p.title)}</span>`}
                  <div><div class="cell-main" style="max-width:520px;overflow:hidden;text-overflow:ellipsis">${esc(p.title)}</div><div class="cell-sub mono">${p.asin}</div></div></div></td>
                <td class="num">${p.units}</td><td class="num">${gbp(p.sales)}</td>
                <td class="num ${p.profit < 0 ? "down" : "up"}" style="font-weight:600">${gbp(p.profit)}</td>
                <td class="num">${roiChip(p.roi)}</td>
                <td class="num cell-sub">${p.margin !== undefined && p.margin !== null ? Number(p.margin).toFixed(1) + "%" : "—"}</td>
              </tr>`).join("")}</tbody></table></div>
        </div>
      </div>`;
  };

  // ---------- Date range picker (presets + calendar) ----------
  const ymd = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  const parseYmd = (s) => { const [y, m, d] = s.split("-").map(Number); return new Date(y, m - 1, d); };
  const dayOnly = (d) => new Date(d.getFullYear(), d.getMonth(), d.getDate());
  const addDays = (d, n) => { const x = new Date(d); x.setDate(x.getDate() + n); return x; };
  const sameDay = (a, b) => a && b && a.getTime() === b.getTime();
  const fmtShort = (d, withYear) => d.toLocaleDateString("en-GB", { day: "numeric", month: "short", ...(withYear ? { year: "numeric" } : {}) });

  const PRESETS = [
    ["today", "Today"], ["yesterday", "Yesterday"], ["7d", "Last 7 days"], ["30d", "Last 30 days"],
    ["thisMonth", "This month"], ["lastMonth", "Last month"], ["90d", "Last 3 months"], ["ytd", "Year to date"], ["12m", "Last 12 months"],
  ];
  function presetRange(key) {
    const t = dayOnly(new Date());
    switch (key) {
      case "today": return [t, t];
      case "yesterday": return [addDays(t, -1), addDays(t, -1)];
      case "7d": return [addDays(t, -6), t];
      case "30d": return [addDays(t, -29), t];
      case "thisMonth": return [new Date(t.getFullYear(), t.getMonth(), 1), t];
      case "lastMonth": return [new Date(t.getFullYear(), t.getMonth() - 1, 1), new Date(t.getFullYear(), t.getMonth(), 0)];
      case "90d": return [addDays(t, -89), t];
      case "ytd": return [new Date(t.getFullYear(), 0, 1), t];
      case "12m": return [addDays(t, -364), t];
    }
  }
  function rangeLabel(r) {
    if (r.key !== "custom") return PRESETS.find((p) => p[0] === r.key)[1];
    const a = parseYmd(r.from), b = parseYmd(r.to);
    if (r.from === r.to) return fmtShort(a, true);
    return `${fmtShort(a, a.getFullYear() !== b.getFullYear())} – ${fmtShort(b, true)}`;
  }
  function makeRange(key, from, to) {
    if (key !== "custom") [from, to] = presetRange(key);
    const r = { key, from: ymd(from), to: ymd(to) };
    r.label = rangeLabel(r);
    return r;
  }

  // Restore the last range (presets are recomputed so "Today" stays today)
  // Always open on Today; other ranges (e.g. Yesterday) only when picked
  D.range = makeRange("today");

  const chevron = '<svg class="chev" viewBox="0 0 24 24"><path d="m6 9 6 6 6-6"/></svg>';
  const rangeButton = () => `<button class="drp-btn" data-drp>${icon("calendar")}<span>${esc(D.range.label)}</span>${chevron}</button>`;

  const drp = document.createElement("div");
  drp.className = "drp";
  document.body.appendChild(drp);
  let pick = null; // { start, end, view: first-of-month Date, anchor: button }

  function openPicker(btn) {
    const r = D.range;
    const start = parseYmd(r.from), end = parseYmd(r.to);
    pick = { start, end, view: new Date(end.getFullYear(), end.getMonth(), 1), anchor: btn };
    btn.classList.add("open");
    drawPicker();
    drp.classList.add("open");
    placePicker();
  }
  function closePicker() {
    drp.classList.remove("open");
    document.querySelectorAll(".drp-btn.open").forEach((b) => b.classList.remove("open"));
    pick = null;
  }
  function placePicker() {
    if (!pick) return;
    const b = pick.anchor.getBoundingClientRect(), w = drp.offsetWidth;
    drp.style.top = Math.min(b.bottom + 8, innerHeight - drp.offsetHeight - 8) + "px";
    drp.style.left = Math.max(8, Math.min(b.right - w, innerWidth - w - 8)) + "px";
  }
  function drawPicker() {
    const today = dayOnly(new Date()), v = pick.view;
    const first = new Date(v.getFullYear(), v.getMonth(), 1);
    const gridStart = addDays(first, -((first.getDay() + 6) % 7)); // weeks start Monday
    let days = "";
    for (let i = 0; i < 42; i++) {
      const d = addDays(gridStart, i);
      if (i >= 35 && d.getMonth() !== v.getMonth()) break;
      const s = pick.start, e = pick.end;
      const isStart = sameDay(d, s), isEnd = sameDay(d, e) || (isStart && !e);
      const inside = s && e && d > s && d < e;
      const cls = ["drp-day", d.getMonth() !== v.getMonth() && "out", sameDay(d, today) && "today", inside && "in",
        (isStart || isEnd) && "sel", isStart && "start", isEnd && "end", isStart && e && !sameDay(s, e) && "has-end"].filter(Boolean).join(" ");
      days += `<button class="${cls}" data-day="${ymd(d)}" ${d > today ? "disabled" : ""}>${d.getDate()}</button>`;
    }
    const nextDisabled = new Date(v.getFullYear(), v.getMonth() + 1, 1) > today;
    const text = pick.start ? (pick.end && !sameDay(pick.start, pick.end) ? `${fmtShort(pick.start, true)} → ${fmtShort(pick.end, true)}` : fmtShort(pick.start, true)) : "Pick a start date";
    drp.innerHTML = `
      <div class="drp-presets">${PRESETS.map(([k, l]) => `<button class="drp-preset ${D.range.key === k ? "on" : ""}" data-preset="${k}">${l}</button>`).join("")}</div>
      <div class="drp-cal">
        <div class="drp-head">
          <button class="drp-nav" data-nav="-1" aria-label="Previous month"><svg viewBox="0 0 24 24"><path d="m15 18-6-6 6-6"/></svg></button>
          <b>${v.toLocaleDateString("en-GB", { month: "long", year: "numeric" })}</b>
          <button class="drp-nav" data-nav="1" aria-label="Next month" ${nextDisabled ? "disabled" : ""}><svg viewBox="0 0 24 24"><path d="m9 18 6-6-6-6"/></svg></button>
        </div>
        <div class="drp-grid">${["Mo", "Tu", "We", "Th", "Fr", "Sa", "Su"].map((d) => `<div class="drp-dow">${d}</div>`).join("")}${days}</div>
        <div class="drp-foot">
          <span class="drp-text">${text}</span>
          <button class="btn" data-drp-cancel>Cancel</button>
          <button class="btn primary" data-drp-apply ${pick.start ? "" : "disabled"}>Apply</button>
        </div>
      </div>`;
  }

  function applyRange(r) {
    D.range = r;
    try { localStorage.setItem("cc-range", JSON.stringify({ key: r.key, from: r.from, to: r.to })); } catch {}
    closePicker();
    loadRange();
  }

  document.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-drp]");
    if (btn) { e.stopPropagation(); return pick && pick.anchor === btn ? closePicker() : (closePicker(), openPicker(btn)); }
    if (!pick) return;
    if (!e.target.closest(".drp")) return closePicker();
    const preset = e.target.closest("[data-preset]");
    if (preset) return applyRange(makeRange(preset.dataset.preset));
    const nav = e.target.closest("[data-nav]");
    if (nav && !nav.disabled) { pick.view = new Date(pick.view.getFullYear(), pick.view.getMonth() + +nav.dataset.nav, 1); return drawPicker(); }
    const day = e.target.closest("[data-day]");
    if (day && !day.disabled) {
      const d = parseYmd(day.dataset.day);
      if (!pick.start || pick.end) { pick.start = d; pick.end = null; }
      else if (d < pick.start) { pick.end = pick.start; pick.start = d; }
      else pick.end = d;
      return drawPicker();
    }
    if (e.target.closest("[data-drp-cancel]")) return closePicker();
    if (e.target.closest("[data-drp-apply]") && pick.start) {
      return applyRange(makeRange("custom", pick.start, pick.end || pick.start));
    }
  });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") closePicker(); });
  window.addEventListener("resize", placePicker);
  window.addEventListener("scroll", placePicker, true);

  // ---------- Range data from SellerFuse (Invenno until 10 Nov 2026) ----------
  let rangeSeq = 0;
  async function loadRange() {
    const seq = ++rangeSeq;
    D.rangeLoading = true;
    document.querySelectorAll(".range-scope").forEach((el) => el.classList.add("is-loading"));
    document.querySelectorAll("[data-drp] span").forEach((s) => (s.textContent = D.range.label));
    let data;
    try { data = await getJSON(`/api/fba/range?from=${D.range.from}&to=${D.range.to}`); }
    catch { data = { error: "Couldn't reach the dashboard server." }; }
    if (seq !== rangeSeq) return; // a newer range was picked meanwhile
    D.rangeLoading = false;
    D.rangeData = data.error ? null : data;
    D.rangeError = data.error || null;
    const h = location.hash.slice(1) || "overview";
    if (h === "fba" || h === "overview") render();
  }

  // ---------- Claims: the dashboard is claims.js (installClaims, 23 Oct 2026) ----------
  // Its "do this next" list (D.claimsHub.todo) also feeds the overview, the ticker and the ask bar
  const actionItems = () => (D.claimsHub && D.claimsHub.todo) || [];

  views.jobs = () => {
    const J = D.jobs, live = D.jobsLive, c = J.counts || {};
    const site = J.site || "https://job-dashboard.example.com/";
    const stageTint = (s) => /offer/i.test(s) ? "green" : /interview|centre|screening/i.test(s) ? "accent" : /assessment|questions/i.test(s) ? "amber" : "blue";
    const ago = (iso) => {
      if (!iso) return "";
      const days = Math.round((new Date(new Date().toDateString()) - new Date(iso)) / 864e5);
      return days <= 0 ? "Today" : days === 1 ? "Yesterday" : days + "d ago";
    };
    const banner = J.loading ? `<div class="banner ok">${icon("refresh")}Loading your job hunt…</div>`
      : (J.errors || []).map((e) => `<div class="banner">${icon("alert")}<span>${esc(e)}</span></div>`).join("");
    if (!live) return `
      ${pageHead("Job Hunt", "Matches from the job scraper and your application tracker.", `<a class="btn" href="${site}" target="_blank" rel="noopener">${icon("ext")}Job dashboard</a>`)}
      ${banner}`;
    return `
    ${pageHead("Job Hunt", `Live from Google Sheets · updated ${J.updated} · ${c.scraped.toLocaleString("en-GB")} jobs scraped`,
      `<button class="btn" id="jobsRefresh">${icon("refresh")}Refresh</button>
       <a class="btn" href="https://docs.google.com/spreadsheets/d/YOUR_TRACKER_SHEET_ID/edit" target="_blank" rel="noopener">${icon("ext")}Tracker sheet</a>
       <a class="btn primary" href="${site}" target="_blank" rel="noopener">${icon("ext")}Job dashboard</a>`)}
    ${banner}
    <div class="grid">
      <div class="span-3">${kpi({ label: "Top matches · this week", value: c.goodWeek, foot: `${c.goodToday} today · rated 9–10`, ic: "briefcase", tint: "green" })}</div>
      <div class="span-3">${kpi({ label: "Applied · this week", value: c.appliedWeek, foot: `${c.applications} applications all time`, ic: "trend", tint: "accent" })}</div>
      <div class="span-3">${kpi({ label: "In process", value: J.inProcess.length, foot: "assessments, screens & interviews", ic: "clock", tint: "amber" })}</div>
      <div class="span-3">${kpi({ label: "Awaiting reply", value: J.pipeline.find((p) => p.label === "Awaiting reply")?.n ?? 0, foot: `${J.pipeline.find((p) => p.label === "Rejected")?.n ?? 0} rejected so far`, ic: "note", tint: "blue" })}</div>

      <div class="card span-12"><div class="card-head"><div class="card-title">Pipeline</div><span class="card-sub">Matches from Airtable · applications from the tracker sheet</span></div>${pipeline()}</div>

      <div class="card span-5">
        <div class="card-head"><div><div class="card-title">In process</div><div class="card-sub">Tracker sheet · next steps you've reached</div></div><span class="chip tint-amber">${J.inProcess.length}</span></div>
        ${J.inProcess.length ? `<div class="list">${J.inProcess.map((f) => `
          <div class="list-item" style="align-items:flex-start">
            <span class="thumb tint-${stageTint(f.status)}">${initials(f.company)}</span>
            <div class="list-body">
              <div class="row-flex" style="justify-content:space-between;gap:8px"><div class="list-title">${esc(f.company)}</div><span class="chip tint-${stageTint(f.status)}">${esc(f.status)}</span></div>
              <div class="list-meta">${esc(f.role)}</div>
              ${f.notes ? `<div class="list-meta job-note">${esc(f.notes)}</div>` : ""}
            </div>
          </div>`).join("")}</div>` : `<div class="empty">Nothing in process yet</div>`}
      </div>

      <div class="card flush span-7">
        <div class="card-head"><div><div class="card-title">Newest top matches</div><div class="card-sub">Airtable · rated 9–10 against your CV · not yet applied</div></div>
          <a class="link" href="${site}" target="_blank" rel="noopener">Apply from dashboard</a></div>
        <div class="table-wrap" style="margin-top:8px"><table>
          <thead><tr><th>Role</th><th>Location</th><th class="num">Rating</th><th class="num">Found</th></tr></thead>
          <tbody>${J.matches.map((j) => `
            <tr class="job-row" data-href="${esc(j.url || "")}">
              <td><div class="row-flex"><span class="thumb tint-accent">${initials(j.company || "?")}</span>
                <div><div class="cell-main" style="max-width:330px;overflow:hidden;text-overflow:ellipsis">${esc(j.title)}</div><div class="cell-sub">${esc(j.company)} · ${esc(j.source || "")}</div></div></div></td>
              <td class="cell-sub" style="max-width:160px;overflow:hidden;text-overflow:ellipsis">${esc(j.location)}</td>
              <td class="num"><span class="chip tint-${j.rating >= 10 ? "green" : "blue"}">${j.rating}/10</span></td>
              <td class="num cell-sub">${ago(j.found)}</td>
            </tr>`).join("")}</tbody></table></div>
      </div>

      <div class="card span-7">
        <div class="card-head"><div><div class="card-title">Applications per day</div><div class="card-sub">Last 30 days · ${J.applied30.reduce((a, b) => a + b, 0)} total</div></div></div>
        ${barChart(J.applied30, J.appliedLabels, { h: 190, color: "--accent", unit: "applications", every: 5 })}
      </div>

      <div class="card span-5">
        <div class="card-head"><div class="card-title">Latest updates</div><a class="link" href="${site}updates.html" target="_blank" rel="noopener">Timeline</a></div>
        <div class="list">${J.recent.slice(0, 8).map((u) => `
          <div class="list-item">
            <span class="dot ${/denied|reject/i.test(u.change) ? "err" : /applied|waiting/i.test(u.change) ? "idle" : "ok"}"></span>
            <div class="list-body"><div class="list-title">${esc(u.company)} · ${esc(u.change)}</div><div class="list-meta">${esc(u.role)}</div></div>
            <div class="list-right cell-sub">${ago(u.date)}</div>
          </div>`).join("")}</div>
      </div>
    </div>`;
  };

  async function loadJobs(force) {
    let d;
    try { d = await getJSON("/api/jobs" + (force ? "?refresh=1" : "")); } catch { return; }
    if (d.configured && d.matches) {
      D.jobs = { ...d, appliedThisWeek: d.counts.appliedWeek, followUps: d.inProcess };
      D.jobsLive = true;
      const nav = document.querySelector('.nav-item[href="#jobs"] .count');
      if (nav) nav.textContent = d.counts.goodToday || d.inProcess.length;
    } else {
      D.jobs = { ...D.jobs, loading: !!d.loading, errors: d.errors };
    }
    const h = location.hash.slice(1) || "overview";
    if (h === "jobs" || h === "overview") render();
    if (d.loading) setTimeout(loadJobs, 4000);
  }
  loadJobs();
  setInterval(loadJobs, 5 * 60 * 1000);
  document.addEventListener("click", (e) => {
    if (e.target.closest("#jobsRefresh")) { fetch("/api/jobs?refresh=1").then(() => setTimeout(loadJobs, 8000)); }
    const row = e.target.closest(".job-row");
    if (row && row.dataset.href) window.open(row.dataset.href, "_blank", "noopener");
  });

  views.isa = () => {
    const s = D.isa;
    if (!D.isaLive) return `
      ${pageHead("Stocks & Shares ISA", "Vanguard holdings at live prices.", "")}
      ${s.errors ? s.errors.map((e) => `<div class="banner">${icon("alert")}<span>${esc(e)}</span></div>`).join("") : `<div class="banner ok">${icon("refresh")}Fetching live prices…</div>`}`;
    const PAL = ["--accent", "--blue", "--green", "--amber", "--red", "#c084fc", "#94a3b8"];
    const colorOf = (i) => PAL[i % PAL.length];
    const varOr = (c) => c.startsWith("--") ? `var(${c})` : c;
    const signed = (n, money = true) => `${n >= 0 ? "+" : "−"}${money ? gbp(Math.abs(n)) : Math.abs(n).toFixed(2) + "%"}`;
    const labels = s.historyDates.map((d) => new Date(d).toLocaleDateString("en-GB", { day: "numeric", month: "short" }));
    const firstVal = s.history[0], periodChange = s.value - firstVal;
    const alloc = s.holdings.map((h, i) => ({ label: h.ticker, weight: h.weight, color: colorOf(i) }));
    if (s.cash) alloc.push({ label: "Cash", weight: +(s.cash / s.value * 100).toFixed(2), color: "#475569" });
    return `
      ${pageHead("Stocks & Shares ISA", `${esc(s.account)} · live prices · updated ${s.updated} · display only, not financial advice`,
        `<button class="btn" id="isaEdit">${icon("note")}Edit holdings</button>
         <button class="btn" id="isaRefresh">${icon("refresh")}Refresh</button>
         <a class="btn" href="https://secure.vanguardinvestor.co.uk/" target="_blank" rel="noopener">${icon("ext")}Vanguard</a>`)}
      ${(s.errors || []).map((e) => `<div class="banner">${icon("alert")}<span>${esc(e)}</span></div>`).join("")}
      <div class="grid">
        <div class="span-4">${kpi({ label: "Portfolio value", value: gbp(s.value), delta: s.dayPct, foot: `${signed(s.day)} today`, ic: "chart", tint: "blue" })}</div>
        <div class="span-4">${kpi({ label: "Total return", value: s.return != null ? signed(s.return) : "—", foot: s.netContributions ? `value minus ${gbp(s.netContributions, 0)} paid in` : "add net contributions", ic: "trend", tint: "green" })}</div>
        <div class="span-3 isa-hide">${kpi({ label: "6-month change", value: signed(periodChange), delta: firstVal ? (periodChange / firstVal) * 100 : 0, foot: "current holdings, at past prices", ic: "clock", tint: "accent" })}</div>
        <div class="span-4">${kpi({ label: "Fees · weighted OCF", value: s.ocf.toFixed(2) + "%", foot: `≈ ${gbp(s.annualFees)} a year · ${gbp(s.cash)} cash`, ic: "pound", tint: "amber" })}</div>
        <div class="card span-12 isa-strip"><span>6-month change <b class="${s.history.length && s.value - s.history[0] >= 0 ? "up" : "down"}">${signed(s.value - s.history[0])}</b></span><span class="cell-sub">Total return = account value minus money paid in, matching Vanguard's account card.</span></div>

        <div class="card span-8">
          <div class="card-head"><div><div class="card-title">Portfolio value</div><div class="card-sub">Last 6 months · today's units at each day's closing price</div></div></div>
          ${areaChart(s.history, { labels, fmt: (v) => "£" + Math.round(v).toLocaleString("en-GB"), h: 250, color: "--blue", fitMin: true })}
        </div>

        <div class="card span-4">
          <div class="card-head"><div class="card-title">Allocation</div></div>
          <div class="donut-wrap" style="justify-content:center">
            ${donut(alloc)}
            <div class="donut-legend">${alloc.map((a) => `<div class="row-flex"><span><i style="background:${varOr(a.color)}"></i>${a.label}</span><span class="cell-sub">${a.weight}%</span></div>`).join("")}</div>
          </div>
        </div>

        <div class="card flush span-12">
          <div class="card-head"><div><div class="card-title">Holdings</div><div class="card-sub">Units as of ${s.holdingsAsOf} · ETFs priced live, index funds at their daily price</div></div></div>
          <div class="table-wrap" style="margin-top:8px"><table>
            <thead><tr><th>Holding</th><th class="num">Units</th><th class="num">Avg cost</th><th class="num">Price</th><th class="num">Value</th><th class="num">Gain</th><th class="num">Today</th><th class="num">Weight</th></tr></thead>
            <tbody>${s.holdings.map((h, i) => `
              <tr>
                <td><div class="row-flex"><span class="thumb" style="background:color-mix(in srgb, ${varOr(colorOf(i))} 16%, transparent);color:${varOr(colorOf(i))}">${h.ticker.slice(0, 2)}</span>
                  <div><div class="cell-main">${h.ticker}</div><div class="cell-sub">${esc(h.name)}</div></div></div></td>
                <td class="num">${h.units.toLocaleString("en-GB", { maximumFractionDigits: 4 })}</td>
                <td class="num cell-sub">${gbp(h.avgCost)}</td>
                <td class="num">${gbp(h.price)}<div class="cell-sub">${h.priced === "live" ? '<span class="up">● live</span>' : esc(h.priced)}</div></td>
                <td class="num" style="font-weight:600">${gbp(h.value)}</td>
                <td class="num ${h.gain >= 0 ? "up" : "down"}">${signed(h.gain)}<div class="cell-sub">${signed(h.gainPct, false)}</div></td>
                <td class="num ${h.day >= 0 ? "up" : "down"}">${signed(h.dayPct, false)}</td>
                <td class="num cell-sub">${h.weight}%</td>
              </tr>`).join("")}
              <tr><td><div class="row-flex"><span class="thumb" style="background:var(--panel-2)">£</span><div class="cell-main">Cash</div></div></td>
                <td colspan="3"></td><td class="num" style="font-weight:600">${gbp(s.cash)}</td><td colspan="3"></td></tr>
            </tbody></table></div>
        </div>
      </div>`;
  };

  // ---------- Holdings editor ----------
  function openIsaEditor() {
    const s = D.isa;
    const wrap = document.createElement("div");
    wrap.className = "palette-bg open";
    wrap.innerHTML = `
      <div class="palette" style="width:min(640px,calc(100vw - 32px))">
        <div style="padding:18px 20px;border-bottom:1px solid var(--border-soft)"><div class="card-title">Edit holdings</div>
          <div class="card-sub">After you buy or sell, copy <b>My units</b> and <b>Total cost</b> from Vanguard → Investments → Detailed view.</div></div>
        <div style="padding:8px 20px;max-height:60vh;overflow:auto"><table>
          <thead><tr><th style="padding-left:0">Holding</th><th class="num">Units</th><th class="num">Total cost (£)</th></tr></thead>
          <tbody>${s.holdings.map((h) => `
            <tr><td style="padding-left:0"><div class="cell-main">${h.ticker}</div><div class="cell-sub">${esc(h.name)}</div></td>
              <td class="num"><input class="isa-in" data-t="${h.ticker}" data-f="units" value="${h.units}" inputmode="decimal"></td>
              <td class="num"><input class="isa-in" data-t="${h.ticker}" data-f="totalCost" value="${h.cost}" inputmode="decimal"></td></tr>`).join("")}
            <tr><td style="padding-left:0"><div class="cell-main">Cash</div></td><td></td>
              <td class="num"><input class="isa-in" data-f="cash" value="${s.cash}" inputmode="decimal"></td></tr>
            <tr><td style="padding-left:0"><div class="cell-main">Net paid in</div><div class="cell-sub">Add each new deposit (minus withdrawals)</div></td><td></td>
              <td class="num"><input class="isa-in" data-f="netContributions" value="${s.netContributions ?? ""}" inputmode="decimal"></td></tr>
          </tbody></table></div>
        <div class="palette-foot" style="justify-content:flex-end;gap:8px"><span class="isa-msg" style="margin-right:auto"></span>
          <button class="btn" data-isa-cancel>Cancel</button><button class="btn primary" data-isa-save>Save</button></div>
      </div>`;
    document.body.appendChild(wrap);
    const close = () => wrap.remove();
    wrap.addEventListener("click", async (e) => {
      if (e.target === wrap || e.target.closest("[data-isa-cancel]")) return close();
      if (!e.target.closest("[data-isa-save]")) return;
      const holdings = {}, body = { holdings: [] };
      let bad = false;
      wrap.querySelectorAll(".isa-in").forEach((i) => {
        const v = parseFloat(i.value);
        if (!isFinite(v) || v < 0) { bad = true; i.style.borderColor = "var(--red)"; }
        if (i.dataset.f === "cash") body.cash = v;
        else if (i.dataset.f === "netContributions") body.netContributions = v;
        else (holdings[i.dataset.t] ||= { ticker: i.dataset.t })[i.dataset.f] = v;
      });
      if (bad) { wrap.querySelector(".isa-msg").textContent = "Check the highlighted numbers"; return; }
      body.holdings = Object.values(holdings);
      wrap.querySelector(".isa-msg").textContent = "Saving & repricing…";
      const r = await (await fetch("/api/isa/holdings", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) })).json();
      if (!r.ok) { wrap.querySelector(".isa-msg").textContent = r.error || "Save failed"; return; }
      setIsa(r.isa); close(); render();
    });
  }

  function setIsa(d) {
    D.isa = { ...d, dayChangePct: d.dayPct, dayChange: d.day };
    D.isaLive = true;
  }
  async function loadIsa(force) {
    let d;
    try { d = await getJSON("/api/isa" + (force ? "?refresh=1" : "")); } catch { return; }
    if (d.configured && d.holdings) { setIsa(d); buildTicker(); }
    else D.isa = { ...D.isa, errors: d.errors };
    const h = location.hash.slice(1) || "overview";
    if (h === "isa" || h === "overview") render();
    if (d.loading) setTimeout(loadIsa, 4000);
  }
  loadIsa();
  setInterval(loadIsa, 5 * 60 * 1000);
  document.addEventListener("click", (e) => {
    if (e.target.closest("#isaEdit")) openIsaEditor();
    if (e.target.closest("#isaRefresh")) fetch("/api/isa?refresh=1").then(() => setTimeout(loadIsa, 6000));
  });

  // ---------- Deal monitors (oa-bot) ----------
  const relTime = (iso) => {
    if (!iso) return "—";
    const m = Math.round((Date.now() - new Date(iso)) / 60000);
    if (m < 1) return "just now";
    if (m < 60) return m + "m ago";
    if (m < 60 * 24) return Math.round(m / 60) + "h ago";
    const d = Math.round(m / 1440);
    return d === 1 ? "yesterday" : d + "d ago";
  };
  const isProfitLead = (l) => l.source !== "HUKD";
  let dealFilter = "Profit leads";

  views.deals = () => {
    const DL = D.deals, live = D.dealsLive;
    if (!live) return `${pageHead("Deal Monitors", "Status and leads from your oa-bot monitors.", "")}
      ${keepaBanner()}
      <div class="banner ok">${icon("refresh")}Reading your monitors…</div>`;
    const t = DL.totals;
    const open = DL.leads.filter((l) => !l.status);
    const counts = { bought: 0, declined: 0, oos: 0 };
    DL.leads.forEach((l) => { if (l.status) counts[l.status]++; });
    const statusOf = { "✅ Bought": "bought", "✕ Declined": "declined", "⌀ Out of stock": "oos" };
    const filters = ["Profit leads", ...DL.monitors.map((m) => m.store), ...Object.keys(statusOf)];
    const shown = statusOf[dealFilter]
      ? DL.leads.filter((l) => l.status === statusOf[dealFilter]).sort((a, b) => (b.statusAt || "").localeCompare(a.statusAt || ""))
      : (dealFilter === "Profit leads" ? open.filter(isProfitLead) : open.filter((l) => l.source === dealFilter)).sort((a, b) => (b.restockedAt ? 2 : 0) + (b.topPick ? 1 : 0) - (a.restockedAt ? 2 : 0) - (a.topPick ? 1 : 0));
    const profitPerDay = DL.days.map((_, i) => Object.entries(DL.perDay).filter(([s]) => s !== "HUKD").reduce((a, [, v]) => a + v[i], 0));
    return `
    ${pageHead("Deal Monitors", `Live from oa-bot logs · ${t.running}/${t.count} running · updated ${DL.updated}`,
      `<button class="btn" id="dealsRefresh">${icon("refresh")}Refresh</button>`)}
    ${(DL.errors || []).map((e) => `<div class="banner">${icon("alert")}<span>${esc(e)}</span></div>`).join("")}
    ${DL.monitors.filter((m) => !m.running).map((m) => `<div class="banner">${icon("alert")}<span><b>${esc(m.name)}</b> isn't running${m.lastActivity ? ` — last activity ${relTime(m.lastActivity)}` : ""}.</span>
        ${m.canStart ? `<button class="btn primary" style="margin-left:auto;height:30px" data-start="${m.id}">${icon("play")}Start it</button>` : ""}</div>`).join("")}
    ${keepaBanner()}
    <div class="grid">
      ${DL.monitors.map((m) => `
        <div class="card monitor span-6">
          <div class="monitor-top">
            <span class="kpi-icon tint-${{ argos: "red", tkmaxx: "accent", currys: "blue", hukd: "amber", leadsite: "green", discord: "blue" }[m.id] || "accent"}">${icon("bolt")}</span>
            <div class="list-body"><div class="card-title">${esc(m.name)}</div><div class="card-sub">${esc(m.desc)}</div></div>
            ${statusChip(m.status)}
          </div>
          <div class="monitor-stats">
            <div><b>${m.leadsToday}</b><span>${m.id === "hukd" ? "Posts today" : "Leads today"}</span></div>
            <div><b>${m.leadsWeek}</b><span>Last 7 days</span></div>
            <div><b>${m.medianRoi != null ? m.medianRoi + "%" : m.bestProfit != null ? gbp(m.bestProfit, 0) : "—"}</b><span>${m.medianRoi != null ? "Median ROI" : "Best profit"}</span></div>
          </div>
          <div class="card-sub monitor-last" title="${esc(m.lastEvent || "")}">Last activity ${relTime(m.lastActivity)}${m.lastEvent ? " · " + esc(m.lastEvent) : ""}${m.warnings24h ? ` · <span class="down">${m.warnings24h} warnings (24h)</span>` : ""}</div>
        </div>`).join("")}
      ${keepaCard()}

      <div class="card flush span-12">
        <div class="card-head"><div><div class="card-title">Leads</div><div class="card-sub">${statusOf[dealFilter] ? "Leads you marked " + esc(dealFilter.slice(2)) : dealFilter === "Profit leads" ? "Open profit-checked leads (LeadSite, Discord) · today and yesterday · out-of-stock leads come back here when back in stock" : esc(dealFilter) + " · open leads, newest first"} · ${shown.length}</div></div>
          <div class="seg deal-filter">${filters.map((f) => `<button class="${f === dealFilter ? "on" : ""}" data-deal-filter="${esc(f)}">${esc(f)}${statusOf[f] ? " · " + counts[statusOf[f]] : ""}</button>`).join("")}</div></div>
        <div style="margin-top:8px">${shown.length ? leadsTable(shown, 80, { actions: true }) : `<div class="empty">${statusOf[dealFilter] ? "Nothing here yet" : "No leads here yet"}</div>`}</div>
      </div>
      <div class="card span-8">
        <div class="card-head"><div><div class="card-title">Profit leads per day</div><div class="card-sub">Last 7 days · excludes HUKD posts</div></div></div>
        ${barChart(profitPerDay, DL.days, { h: 180, color: "--amber", unit: "leads" })}
      </div>
      <div class="card span-4">
        <div class="card-head"><div class="card-title">This week by source</div></div>
        <div class="list">${Object.entries(DL.perDay).map(([s, v]) => `
          <div class="list-item"><span class="chip tint-${sourceTint[s] || "blue"}">${esc(s)}</span><div class="list-body"></div><div class="list-right mono cell-sub">${v.reduce((a, b) => a + b, 0)} this week</div></div>`).join("")}</div>
      </div>
    </div>`;
  };

  async function loadDeals(force) {
    let d;
    try { d = await getJSON("/api/monitors" + (force ? "?refresh=1" : "")); } catch { return; }
    if (d.configured && d.monitors) {
      const profitToday = d.leads.filter((l) => isProfitLead(l) && new Date(l.time).toDateString() === new Date().toDateString()).length;
      const days = d.days.map((_, i) => Object.entries(d.perDay).filter(([s]) => s !== "HUKD").reduce((a, [, v]) => a + v[i], 0));
      D.deals = { ...d, leads7: days, profitToday };
      D.dealsLive = true;
      const nav = document.querySelector('.nav-item[href="#deals"] .count');
      if (nav) { nav.textContent = profitToday || d.monitors.filter((m) => !m.running).length || ""; nav.style.display = nav.textContent ? "" : "none"; nav.classList.toggle("hot", d.monitors.some((m) => !m.running)); }
      buildTicker();
    }
    const h = location.hash.slice(1) || "overview";
    if (["deals", "overview"].includes(h)) render();
    if (d.loading) setTimeout(loadDeals, 4000);
  }
  loadDeals();
  setInterval(loadDeals, 2 * 60 * 1000);
  document.addEventListener("click", async (e) => {
    const f = e.target.closest("[data-deal-filter]");
    if (f) { dealFilter = f.dataset.dealFilter; render(); }
    if (e.target.closest("#dealsRefresh")) { await fetch("/api/monitors?refresh=1"); setTimeout(loadDeals, 3000); }
    const st = e.target.closest("[data-start]");
    if (st) {
      st.disabled = true; st.textContent = "Starting…";
      const r = await (await fetch("/api/monitors/start?id=" + st.dataset.start, { method: "POST" })).json();
      st.textContent = r.ok ? "Started ✓" : (r.error || "Couldn't start");
      setTimeout(loadDeals, 4000);
    }
    const sb = e.target.closest("[data-lead-status]");
    if (sb) {
      const key = sb.dataset.key, status = sb.dataset.leadStatus;
      const lead = D.deals.leads.find((l) => l.key === key);
      const snapshot = lead ? { ...lead, status: undefined, statusAt: undefined } : null;
      if (lead) { lead.status = status === "active" ? undefined : status; lead.statusAt = new Date().toISOString(); render(); }
      await fetch("/api/leads/status", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ key, status, lead: snapshot }) });
      setTimeout(loadDeals, 1500);
    }
  });

  views.calendar = () => {
    const C = D.calStatus || {};
    const days = Array.from({ length: 7 }, (_, i) => { const d = new Date(); d.setDate(d.getDate() + i); return d; });
    const banner = C.loading ? `<div class="banner ok">${icon("refresh")}Loading your calendar…</div>`
      : C.configured === false ? `<div class="banner">${icon("alert")}<span>Showing <b>sample events</b>. Paste your Google Calendar's <b>secret iCal address</b> into <code>Documents\\command-centre\\.env</code> (line <code>CALENDAR_ICS_1</code>) — the dashboard picks it up within 10 minutes.</span></div>`
      : (C.errors || []).map((e) => `<div class="banner">${icon("alert")}<span>${esc(e)}</span></div>`).join("");
    const later = D.calendar.filter((e) => e.d >= 7 && e.d <= 14);
    const ev = (e) => `
      <div class="event" title="${esc([e.title, e.location, e.calendar].filter(Boolean).join(" · "))}" style="border-color:var(${kindColor[e.kind]});background:color-mix(in srgb, var(${kindColor[e.kind]}) 10%, transparent)">
        <div class="t">${e.t}${e.end ? "–" + e.end : ""}</div>${esc(e.title)}${e.location ? `<div class="t">${esc(e.location)}</div>` : ""}</div>`;
    return `
      ${pageHead("Calendar", D.calLive ? `Google Calendar · ${esc((C.calendars || []).join(", "))} · updated ${C.updated}` : "The next 7 days across business, job hunt and personal.",
        `<div class="chart-legend" style="align-self:center"><span><i style="background:var(--accent)"></i>Business</span><span><i style="background:var(--green)"></i>Job hunt</span><span><i style="background:var(--amber)"></i>Personal</span></div>
         ${D.calLive ? `<button class="btn" id="calRefresh">${icon("refresh")}Refresh</button><a class="btn" href="https://calendar.google.com/" target="_blank" rel="noopener">${icon("ext")}Google Calendar</a>` : ""}`)}
      ${banner}
      <div class="card"><div class="week">${days.map((d, i) => `
        <div class="day ${i === 0 ? "today" : ""}">
          <div class="day-h"><span>${i === 0 ? "Today" : i === 1 ? "Tomorrow" : d.toLocaleDateString("en-GB", { weekday: "short" })}</span><b>${d.getDate()}</b></div>
          ${D.calendar.filter((e) => e.d === i).map(ev).join("") || '<div class="cell-sub">Free</div>'}
        </div>`).join("")}</div></div>
      ${D.calLive ? `
      <div class="card" style="margin-top:16px">
        <div class="card-head"><div class="card-title">Week after</div><span class="card-sub">${later.length} events</span></div>
        ${later.length ? `<div class="list">${later.map((e) => {
          const day = new Date(); day.setDate(day.getDate() + e.d);
          return `<div class="list-item"><span class="agenda-time" style="width:86px">${day.toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short" })}</span>
            <span class="agenda-bar" style="background:var(${kindColor[e.kind]})"></span>
            <div class="list-body"><div class="list-title">${esc(e.title)}</div><div class="list-meta">${e.t}${e.location ? " · " + esc(e.location) : ""} · ${esc(e.calendar)}</div></div></div>`;
        }).join("")}</div>` : `<div class="empty">Nothing booked</div>`}
      </div>` : ""}`;
  };

  // ---------- Live calendar ----------
  async function loadCalendar(force) {
    let d;
    try { d = await getJSON("/api/calendar" + (force ? "?refresh=1" : "")); } catch { return; }
    D.calStatus = d;
    if (d.configured && d.events) {
      const today = new Date(); today.setHours(0, 0, 0, 0);
      const hm = (dt) => dt.toTimeString().slice(0, 5);
      D.calendar = d.events.map((e) => {
        const s = new Date(e.start), en = new Date(e.end);
        const day = new Date(s); day.setHours(0, 0, 0, 0);
        return { d: Math.round((day - today) / 864e5), t: e.allDay ? "All day" : hm(s), end: e.allDay ? "" : hm(en),
                 title: e.title, kind: e.kind, location: e.location, calendar: e.calendar };
      }).filter((e) => e.d >= 0);
      D.calLive = true;
    }
    const h = location.hash.slice(1) || "overview";
    if (h === "calendar" || h === "overview") render();
    if (d.loading) setTimeout(loadCalendar, 4000);
  }
  D.calStatus = { loading: true };
  loadCalendar();
  setInterval(loadCalendar, 5 * 60 * 1000);
  document.addEventListener("click", (e) => {
    if (e.target.closest("#calRefresh")) fetch("/api/calendar?refresh=1").then(() => setTimeout(loadCalendar, 4000));
  });

  // ---------- Important emails ----------
  let impFilter = "All";
  const impDoneKey = "cc-important-done";
  const impDone = () => { try { return new Set(JSON.parse(localStorage.getItem(impDoneKey) || "[]")); } catch { return new Set(); } };
  const prioTint = { 1: "red", 2: "amber", 3: "blue" };
  const prioLabel = { 1: "High", 2: "Medium", 3: "Low" };
  const catIcon = { Job: "briefcase", Money: "pound", Business: "box", Security: "shield", Life: "calendar", People: "note", Other: "alert" };

  function impItems() {
    const I = D.important || {};
    const done = impDone();   // old browser-only list, still honoured; Done now lives on the server (x.done)
    return (I.items || []).filter((x) => !x.done && !done.has(x.id));
  }

  function impCard(x) {
    const when = x.eventDate ? new Date(x.eventDate).toLocaleString("en-GB", { weekday: "short", day: "numeric", month: "short", ...(x.eventTimed ? { hour: "2-digit", minute: "2-digit" } : {}) }) : null;
    return `
      <div class="imp-item prio-${x.priority} ${x.unread ? "unread" : ""} ${x.priority === 1 && x.unread ? "urgent" : ""} ${x.pinned ? "pinned" : ""}">
        <span class="kpi-icon tint-${prioTint[x.priority]}">${icon(catIcon[x.category] || "alert")}</span>
        <div class="list-body">
          <div class="row-flex" style="gap:8px;flex-wrap:wrap">
            ${x.pinned ? '<span class="chip tint-accent" title="Stays here whatever its age until you unpin it">📌 Pinned</span>' : ""}
            <span class="chip tint-${prioTint[x.priority]}">${prioLabel[x.priority]}</span>
            <span class="chip" style="background:var(--panel-2);color:var(--text-2)">${esc(x.reason)}</span>
            ${x.unread ? '<span class="chip tint-accent">Unread</span>' : ""}
            ${x.count > 1 ? `<span class="chip" style="background:var(--panel-2);color:var(--text-2)">×${x.count} emails</span>` : ""}
            <span class="cell-sub" style="margin-left:auto">${relTime(x.received)}</span>
          </div>
          <div class="imp-subject">${esc(x.subject)}</div>
          <div class="list-meta">${esc(x.from)} · to ${esc(x.to && x.to !== x.account ? x.to : x.account)}</div>
          <div class="imp-snippet">${esc(x.snippet)}</div>
          <div class="row-flex imp-actions">
            <a class="btn" href="${esc(x.url)}" target="_blank" rel="noopener">${icon("ext")}${String(x.url).includes("icloud.com") ? "Open iCloud Mail" : String(x.url).includes("privateemail.com") ? "Open PrivateEmail" : "Open in Gmail"}</a>
            ${x.calendarUrl ? `<a class="btn primary" href="${esc(x.calendarUrl)}" target="_blank" rel="noopener">${icon("calendar")}Add to calendar · ${esc(when)}</a>` : ""}
            ${x.pinned
              ? `<button class="btn" data-imp-unpin="${esc(x.pinKey)}" title="Takes it off the top. It stays only while the normal rules still list it">📌 Unpin</button>`
              : `<button class="btn" data-imp-done="${esc(x.id)}" data-imp-group="${esc(x.groupKey || "")}" title="Hides it on all your devices plus repeats of it for 7 days">${icon("plus")}Done</button>
            <button class="btn" data-imp-pin="${esc(x.id)}" title="Keeps it at the top of this tab whatever its age">📌 Pin</button>`}
          </div>
        </div>
      </div>`;
  }

  // "Pin an older email": read-only search of every inbox by sender or subject words (pins stay whatever their age)
  let impSearch = { q: "", loading: false, res: null, err: "" };
  function impPinSearch() {
    const S = impSearch, rows = S.res ? S.res.results || [] : [];
    const day = (iso) => new Date(iso).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" });
    return `
      <div class="imp-pin-search">
        <div class="row-flex" style="gap:8px;flex-wrap:wrap">
          <span class="card-sub" style="margin-right:4px">📌 Pin an older email</span>
          <input class="pur-search" id="impPinQ" placeholder="Sender or subject words" value="${esc(S.q)}">
          <button class="btn" id="impPinGo" ${S.loading ? "disabled" : ""}>${S.loading ? "Searching…" : "Search all inboxes"}</button>
          ${S.res ? '<button class="btn" id="impPinClear">Clear</button>' : ""}
        </div>
        ${S.err ? `<div class="cell-sub down" style="margin-top:8px">⚠ ${esc(S.err)}</div>` : ""}
        ${S.res ? `
          ${(S.res.errors || []).map((e) => `<div class="cell-sub" style="margin-top:6px">⚠ ${esc(e)}</div>`).join("")}
          <div class="cell-sub" style="margin-top:8px">${rows.length ? `${S.res.matches} found${S.res.matches > rows.length ? ` · showing the newest ${S.res.perInbox} from each inbox` : ""}` : "No emails found. Try a sender name, an address or other subject words."}</div>
          ${rows.length ? `<div class="list imp-pin-results">${rows.map((r) => `
            <div class="list-item">
              <div class="list-body"><div class="list-title">${esc(r.subject)}</div><div class="list-meta">${esc(r.from)} · ${day(r.received)} · ${esc(r.account)}</div></div>
              <div class="list-right row-flex" style="gap:6px">
                <a class="btn" href="${esc(r.url)}" target="_blank" rel="noopener">${icon("ext")}Open</a>
                ${r.pinned ? '<span class="chip tint-accent">📌 Pinned</span>'
                  : `<button class="btn primary" data-imp-pin-uid="${esc(r.uid)}" data-imp-pin-acc="${esc(r.account)}" data-imp-pin-msgid="${esc(r.msgid)}">📌 Pin</button>`}
              </div>
            </div>`).join("")}</div>` : ""}` : ""}
      </div>`;
  }

  views.important = () => {
    const I = D.important || {};
    if (I.loading || I.configured === null) return `${pageHead("Important", "Emails worth your attention.", "")}<div class="banner ok">${icon("refresh")}Checking your inbox…</div>`;
    if (!I.configured) return `${pageHead("Important", "Emails worth your attention.", "")}
      <div class="banner">${icon("alert")}<span>Add a Gmail <b>app password</b> (line <code>GMAIL_1=address|app-password</code>) to <code>Documents\\command-centre\\.env</code> (line <code>GMAIL_1</code>) — create one at <a class="link" href="https://myaccount.google.com/apppasswords" target="_blank" rel="noopener">myaccount.google.com/apppasswords</a>.</span></div>`;
    const all = impItems();
    const pins = all.filter((x) => x.pinned).length;
    const cats = ["All", "High", ...(pins ? ["Pinned"] : []), ...[...new Set(all.map((x) => x.category))]];
    const shown = impFilter === "All" ? all : impFilter === "High" ? all.filter((x) => x.priority === 1)
      : impFilter === "Pinned" ? all.filter((x) => x.pinned) : all.filter((x) => x.category === impFilter);
    const hidden = (I.items || []).length - all.length;
    return `
      ${pageHead("Important", `${esc((I.accounts || []).join(", "))} · last ${I.days} days${pins ? ` · ${pins} pinned` : ""} · checked ${I.updated}`,
        `<button class="btn" id="impRefresh">${icon("refresh")}Refresh</button>${hidden ? `<button class="btn" id="impRestore">Show ${hidden} done</button>` : ""}`)}
      ${(I.errors || []).map((e) => `<div class="banner">${icon("alert")}<span>${esc(e)}</span></div>`).join("")}
      <div class="card" style="margin-bottom:16px">
        <div class="card-head"><div><div class="card-title">📦 Delivery codes</div><div class="card-sub">Amazon & DPD · last 3 days · ${D.otp.webhook ? "also posted to your Discord" : "add OTP_WEBHOOK_URL to post to Discord"}</div></div></div>
        ${otpCards(D.otp.codes || [], false)}
      </div>
      <div class="grid">
        <div class="span-4">${kpi({ label: "High priority", value: all.filter((x) => x.priority === 1).length, foot: `${all.filter((x) => x.priority === 1 && x.unread).length} unread`, ic: "alert", tint: "red" })}</div>
        <div class="span-4">${kpi({ label: "Worth a look", value: all.filter((x) => x.priority > 1).length, foot: "medium & low", ic: "note", tint: "amber" })}</div>
        <div class="span-4">${kpi({ label: "Has a date", value: all.filter((x) => x.calendarUrl).length, foot: "one click to add to calendar", ic: "calendar", tint: "green" })}</div>
        <div class="card span-12">
          <div class="card-head"><div class="seg deal-filter">${cats.map((c) => `<button class="${c === impFilter ? "on" : ""}" data-imp-filter="${esc(c)}">${esc(c)}${c !== "All" ? ` · ${c === "High" ? all.filter((x) => x.priority === 1).length : c === "Pinned" ? pins : all.filter((x) => x.category === c).length}` : ""}</button>`).join("")}</div></div>
          ${impPinSearch()}
          ${shown.length ? `<div class="imp-list">${shown.map(impCard).join("")}</div>` : `<div class="empty">Nothing here — you're on top of it ✓</div>`}
        </div>
      </div>`;
  };

  async function loadImportant(force) {
    let d;
    try { d = await getJSON("/api/important" + (force ? "?refresh=1" : "")); } catch { return; }
    D.important = d;
    const nav = document.querySelector('.nav-item[href="#important"] .count');
    const high = impItems().filter((x) => x.priority === 1).length;
    if (nav) { nav.textContent = high || ""; nav.style.display = high ? "" : "none"; nav.classList.toggle("hot", impItems().some((x) => x.priority === 1 && x.unread)); }
    buildTicker();
    const h = location.hash.slice(1) || "overview";
    // don't re-render under someone typing in the pin search box
    if ((h === "important" && !(document.activeElement && document.activeElement.id === "impPinQ")) || h === "overview") render();
    if (d.loading) setTimeout(loadImportant, 5000);
  }
  async function impPinFind() {
    const q = (($("#impPinQ") || {}).value || impSearch.q).trim();
    if (!q) return;
    impSearch = { q, loading: true, res: null, err: "" };
    render();
    let res;
    try { res = await getJSON("/api/important/search?q=" + encodeURIComponent(q)); } catch { res = null; }
    impSearch = { q, loading: false, res, err: res ? "" : "The search didn't finish. Try again." };
    if ((location.hash.slice(1) || "overview") === "important") render();
  }
  async function impPost(path, body) {
    try {
      const r = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      return await r.json();
    } catch { return { ok: false, error: "the dashboard didn't answer" }; }
  }
  document.addEventListener("input", (e) => { if (e.target.id === "impPinQ") impSearch.q = e.target.value; });
  document.addEventListener("keydown", (e) => { if (e.target.id === "impPinQ" && e.key === "Enter") { e.preventDefault(); impPinFind(); } });
  document.addEventListener("click", async (e) => {
    if (e.target.closest("#impPinGo")) return impPinFind();
    if (e.target.closest("#impPinClear")) { impSearch = { q: "", loading: false, res: null, err: "" }; return render(); }
    const pin = e.target.closest("[data-imp-pin], [data-imp-pin-uid]");
    const unpin = e.target.closest("[data-imp-unpin]");
    const b = pin || unpin;
    if (!b) return;
    b.disabled = true;
    b.textContent = pin ? "Pinning…" : "Unpinning…";
    const r = unpin ? await impPost("/api/important/unpin", { key: b.dataset.impUnpin })
      : await impPost("/api/important/pin", b.dataset.impPinUid
        ? { account: b.dataset.impPinAcc, uid: b.dataset.impPinUid, msgid: b.dataset.impPinMsgid } : { id: b.dataset.impPin });
    impSearch.err = r.ok ? "" : `Couldn't ${pin ? "pin" : "unpin"} it: ${r.error || "unknown error"}`;
    if (r.ok && impSearch.res && pin) {   // the search list shows it as pinned too
      const msgid = b.dataset.impPinMsgid || ((D.important.items || []).find((x) => x.id === b.dataset.impPin) || {}).msgid;
      (impSearch.res.results || []).forEach((x) => { if (x.msgid && x.msgid === msgid) x.pinned = true; });
    }
    if (r.ok && impSearch.res && unpin) {
      const key = b.dataset.impUnpin;
      (impSearch.res.results || []).forEach((x) => { if (key.endsWith("|" + x.msgid) || key.endsWith("|" + x.id)) x.pinned = false; });
    }
    if (!r.ok) render();
    loadImportant();
  });
  D.important = { loading: true };
  loadImportant();
  setInterval(loadImportant, 3 * 60 * 1000);
  document.addEventListener("click", (e) => {
    const f = e.target.closest("[data-imp-filter]");
    if (f) { impFilter = f.dataset.impFilter; render(); }
    const done = e.target.closest("[data-imp-done]");
    if (done) {
      const it = (D.important.items || []).find((x) => x.id === done.dataset.impDone);
      if (it) it.done = true;
      render();
      fetch("/api/important/done", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ id: done.dataset.impDone, groupKey: done.dataset.impGroup }) }).then(() => loadImportant());
    }
    if (e.target.closest("#impRestore")) {
      try { localStorage.removeItem(impDoneKey); } catch {}
      fetch("/api/important/done", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ restore: true }) }).then(() => loadImportant());
    }
    if (e.target.closest("#impRefresh")) { fetch("/api/important?refresh=1").then(() => setTimeout(loadImportant, 8000)); }
  });

  // ---------- Delivery codes (Amazon / DPD OTPs) ----------
  const destInfo = { Prep: { label: "PREP centre", tint: "amber", emoji: "🏭" }, Me: { label: "YOU · home", tint: "green", emoji: "🏠" }, Unknown: { label: "Check address", tint: "accent", emoji: "❓" } };

  function otpCards(codes, compact) {
    if (!codes.length) return `<div class="empty">No delivery codes in the last 3 days</div>`;
    return `<div class="otp-grid">${codes.map((c) => {
      const d = destInfo[c.dest] || destInfo.Unknown;
      return `
        <div class="otp-card dest-${(c.dest || "Unknown").toLowerCase()} ${c.today ? "today urgent" : ""}">
          <div class="row-flex" style="justify-content:space-between;gap:8px;flex-wrap:wrap">
            <span class="chip tint-${d.tint}">${d.emoji} ${d.label}</span>
            <span class="cell-sub">${esc(c.carrier)} · ${relTime(c.received)}</span>
          </div>
          <div class="otp-code" title="Click to copy" data-copy="${esc(c.code)}">${esc(c.code)}</div>
          <div class="list-meta">${c.window ? "🕑 " + esc(c.window) + " · " : ""}${esc(c.item || c.subject)}</div>
          ${compact ? "" : `<div class="list-meta">${c.order ? "Order " + esc(c.order) + " · " : ""}${c.parcel ? "Parcel " + esc(c.parcel) + " · " : ""}sent to ${esc(c.to || c.account)}</div>`}
          <div class="row-flex" style="gap:8px;margin-top:10px">
            <button class="btn primary" data-copy="${esc(c.code)}">${icon("note")}Copy code</button>
            ${c.posted ? '<span class="chip tint-green">Sent to Discord</span>' : ""}
          </div>
        </div>`;
    }).join("")}</div>`;
  }

  async function loadOtp(force) {
    let d;
    try { d = await getJSON("/api/otp" + (force ? "?refresh=1" : "")); } catch { return; }
    const before = (D.otp && !D.otp.loading ? (D.otp.codes || []).map((c) => c.id).join() + D.otp.webhook : null);
    D.otp = d;
    const after = (d.codes || []).map((c) => c.id).join() + d.webhook;
    const h = location.hash.slice(1) || "overview";
    if (before !== after && (h === "overview" || h === "important")) render();
    if (d.loading) setTimeout(loadOtp, 5000);
  }
  D.otp = { loading: true, codes: [] };
  loadOtp();
  setInterval(loadOtp, 60 * 1000);
  document.addEventListener("click", async (e) => {
    const c = e.target.closest("[data-copy]");
    if (!c) return;
    try { await navigator.clipboard.writeText(c.dataset.copy); } catch {}
    const btn = c.tagName === "BUTTON" ? c : c.closest(".otp-card")?.querySelector("button[data-copy]");
    if (btn) { const old = btn.innerHTML; btn.textContent = "Copied ✓"; setTimeout(() => (btn.innerHTML = old), 1500); }
  });

  // ---------- Keepa price alerts (keepa_alerts.py) ----------
  const keepaActive = () => (D.keepa.alerts || []).filter((a) => !a.dismissed);
  const keepaPrice = (a) => `${esc(a.priceText)}${a.gbp ? ` <span class="cell-sub">≈ ${gbp(a.gbp)}</span>` : ""}`;

  // Shown on Home and Deal Monitors until dismissed
  function keepaBanner() {
    const act = keepaActive();
    if (!act.length) return "";
    return `
      <div class="card keepa-banner" style="margin-bottom:16px">
        <div class="card-head"><div><div class="card-title">🔔 Keepa price alert${act.length > 1 ? "s" : ""}</div>
          <div class="card-sub">Sent as a Windows popup${D.keepa.webhook ? " plus a Discord message" : " (add KEEPA_WEBHOOK_URL to .env for Discord too)"} · stays here until you dismiss it</div></div>
          ${act.length > 1 ? `<button class="btn" data-keepa-dismiss="all">Dismiss all</button>` : ""}</div>
        <div class="keepa-grid">${act.map((a) => `
          <div class="keepa-alert urgent">
            ${a.image ? `<img class="keepa-img" src="${esc(a.image)}" alt="" loading="lazy">` : ""}
            <div class="list-body">
              <div class="row-flex" style="gap:6px;flex-wrap:wrap">${a.test ? '<span class="chip tint-accent">TEST</span>' : ""}<span class="chip tint-blue">amazon.${esc(a.tld)} · ${esc(a.site)}</span><span class="cell-sub">${relTime(a.received)}</span></div>
              <div class="card-title" style="margin-top:6px">${esc(a.name)}</div>
              <div class="keepa-price">${keepaPrice(a)}</div>
              <div class="list-meta">${esc(a.priceType)} price ${esc(a.causeText)}${a.limit ? ` · your limit ${esc(a.limit)}` : ""}</div>
              <div class="row-flex" style="gap:8px;margin-top:10px;flex-wrap:wrap">
                <a class="btn primary" href="${esc(a.url)}" target="_blank" rel="noopener">${icon("box")}Open on amazon.${esc(a.tld)}</a>
                <a class="btn" href="${esc(a.keepa)}" target="_blank" rel="noopener">${icon("chart")}Keepa</a>
                <button class="btn" data-keepa-dismiss="${esc(a.id)}">Dismiss</button>
                ${a.discord ? '<span class="chip tint-green">Sent to Discord</span>' : ""}
              </div>
            </div>
          </div>`).join("")}</div>
      </div>`;
  }

  // What's being tracked (Deal Monitors page)
  function keepaCard() {
    const K = D.keepa;
    if (K.loading) return "";
    const past = (K.alerts || []).filter((a) => a.dismissed).slice(0, 5);
    return `
      <div class="card span-12">
        <div class="card-head"><div><div class="card-title">🔔 Keepa alerts</div>
          <div class="card-sub">${(K.trackings || []).length} tracked · alerts show here as a banner, a Windows popup${K.webhook ? " plus a Discord message" : ""} · the dashboard asks Keepa every ${K.every || 10} min (0 tokens)${K.updated ? " · last asked " + relTime(K.updated) : ""}</div></div>
          <button class="btn" id="keepaRefresh">${icon("refresh")}Check now</button></div>
        ${(K.errors || []).map((e) => `<div class="banner">${icon("alert")}<span>${esc(e)}</span></div>`).join("")}
        <div class="list">${(K.trackings || []).map((t) => `
          <div class="list-item keepa-track">
            <span class="kpi-icon tint-${t.active ? "blue" : "red"}">${icon("bolt")}</span>
            <div class="list-body">
              <div class="card-title">${esc(t.name)} <span class="cell-sub mono">${esc(t.asin)}</span></div>
              ${t.rules.map((r) => `<div class="list-meta">${esc(r.types.join(" or "))} price ${r.drop ? "drops to" : "rises to"} ${esc(r.limit || "?")} or ${r.drop ? "less" : "more"} on
                ${r.sites.map((s) => `<a class="chip tint-muted" href="${esc(s.url)}" target="_blank" rel="noopener" title="Open amazon.${esc(s.tld)}">${esc(s.site)}</a>`).join(" ")}</div>`).join("")}
              <div class="list-meta">${esc(t.metaData)}${t.checkHours ? ` · Keepa checks it every ${t.checkHours}h` : ""}</div>
            </div>
            <div class="list-right">${t.active ? '<span class="chip tint-green">Tracking</span>' : '<span class="chip tint-muted">Stopped</span>'}
              <div class="cell-sub">${t.expires ? "until " + new Date(t.expires).toLocaleDateString("en-GB", { day: "numeric", month: "short" }) : "no end date"}</div></div>
          </div>`).join("") || `<div class="empty">Nothing tracked on Keepa yet</div>`}</div>
        ${past.length ? `<div class="card-sub" style="margin-top:12px">Earlier alerts</div><div class="list">${past.map((a) => `
          <a class="list-item" href="${esc(a.url)}" target="_blank" rel="noopener"><div class="list-body"><div>${a.test ? "TEST · " : ""}${esc(a.name)} · ${keepaPrice(a)} on amazon.${esc(a.tld)}</div>
            <div class="list-meta">${esc(a.priceType)} price ${esc(a.causeText)} · ${relTime(a.received)}</div></div></a>`).join("")}</div>` : ""}
      </div>`;
  }

  async function loadKeepa(force) {
    let d;
    try { d = await getJSON("/api/keepa" + (force ? "?refresh=1" : "")); } catch { return; }
    if (!d || !Array.isArray(d.alerts)) return;   // e.g. the web copy, which has no Keepa feed
    const sig = (k) => JSON.stringify([(k.alerts || []).map((a) => a.id + !!a.dismissed), (k.trackings || []).length, k.updated, (k.errors || []).length]);
    const changed = sig(D.keepa) !== sig(d);
    D.keepa = d;
    const h = location.hash.slice(1) || "overview";
    if (changed && (h === "overview" || h === "deals")) render();
    if (changed) buildTicker();
  }
  D.keepa = { loading: true, alerts: [], trackings: [] };
  loadKeepa();
  setInterval(loadKeepa, 60 * 1000);
  document.addEventListener("click", async (e) => {
    const b = e.target.closest("[data-keepa-dismiss]");
    if (b) {
      const id = b.dataset.keepaDismiss, all = id === "all";
      D.keepa.alerts.forEach((a) => { if (all || a.id === id) a.dismissed = a.dismissed || new Date().toISOString(); });
      render();
      try { await fetch("/api/keepa/dismiss", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(all ? { all: true } : { id }) }); } catch {}
      loadKeepa();
    }
    if (e.target.closest("#keepaRefresh")) { await fetch("/api/keepa?refresh=1"); setTimeout(loadKeepa, 5000); }
  });

  // ---------- Router ----------
  function countUp(root) {
    root.querySelectorAll(".kpi-value, .hero-value, .stage-n, .monitor-stats b").forEach((el) => {
      if (el.children.length) return;
      const m = el.textContent.match(/^([^\d-]*)(-?[\d,]+(?:\.\d+)?)(.*)$/s);
      if (!m) return;
      const [, pre, numStr, post] = m, target = parseFloat(numStr.replace(/,/g, "")), dp = (numStr.split(".")[1] || "").length;
      const t0 = performance.now(), dur = 900;
      const step = (t) => {
        const k = Math.min(1, (t - t0) / dur), e = 1 - Math.pow(1 - k, 3);
        el.textContent = pre + (target * e).toLocaleString("en-GB", { minimumFractionDigits: dp, maximumFractionDigits: dp }) + post;
        if (k < 1) requestAnimationFrame(step);
      };
      requestAnimationFrame(step);
    });
  }

  let lastView = null, forceAnim = false;
  function render() {
    const id = (location.hash.slice(1).split("?")[0] || "overview");
    if (id === "prep") { location.replace("#purchases"); return; }   // the Prep page moved into Purchases (18 Oct 2026)
    const view = views[id] ? id : "overview";
    // Re-rendering the page you're on (data refresh, filter click) stays still: no replayed entrances, no scroll jump
    const quiet = view === lastView && !forceAnim;
    lastView = view; forceAnim = false;
    renderNav(view);
    charts.length = 0;
    const v = $("#view");
    const y = window.scrollY;
    const before = quiet ? snapshotNumbers(v) : null;
    v.classList.toggle("quiet", quiet);
    v.innerHTML = views[view]();
    v.querySelectorAll(".card").forEach((c, i) => c.style.setProperty("--i", i));
    drawCharts();
    if (view === "claims" && window.claimsAfterRender) window.claimsAfterRender();
    if (!quiet) countUp(v); else rollNumbers(v, before);
    v.querySelectorAll(NUM_SEL).forEach((el) => el.classList.add("holo"));
    if (window.FX) FX.after(v, quiet);
    $("#sidebar").classList.remove("open");
    window.scrollTo({ top: quiet ? y : 0 });
  }

  let firstRender = true, leaveT;
  function route() {
    if (firstRender) { firstRender = false; return render(); }
    const v = $("#view");
    renderNav((location.hash.slice(1) || "overview"));
    v.classList.add("leaving");
    clearTimeout(leaveT);
    leaveT = setTimeout(() => { forceAnim = true; render(); v.classList.remove("leaving"); }, 170);
  }
  window.addEventListener("hashchange", route);
  let resizeT;
  window.addEventListener("resize", () => { clearTimeout(resizeT); resizeT = setTimeout(drawCharts, 120); });
  window.addEventListener("themechange", () => drawCharts());

  // Segmented buttons (visual only in the preview)
  document.addEventListener("click", (e) => {
    const b = e.target.closest(".seg button");
    if (b) { b.parentElement.querySelectorAll("button").forEach((x) => x.classList.remove("on")); b.classList.add("on"); }
  });

  // ---------- Ask bar: answers questions from the dashboard's own data ----------
  const ASK_RE = /\?|^(what|whats|what's|how|which|when|where|who|show|any|do i|did|is|are|tell|give|list|my|how's|hows)\b/i;
  function askAnswer(q) {
    if (!q || q.length < 3 || !ASK_RE.test(q)) return null;
    const has = (re) => re.test(q);
    const ol = (arr) => `<ol>${arr.map((x) => `<li>${x}</li>`).join("")}</ol>`;
    const f = D.fba, live = D.fbaLive;
    const period = has(/yesterday/) ? "yesterday" : has(/month|mtd/) ? "month" : has(/30|last month|thirty/) ? "d30" : "today";
    const periodName = { today: "today", yesterday: "yesterday", month: "this month", d30: "in the last 30 days" }[period];

    if (has(/best|top/) && has(/sell|product|item|asin|earner/)) {
      const top = (f.topProducts || []).slice(0, 3);
      if (!top.length) return { a: "No product data yet. SellerFuse needs to be connected (connect-sellerfuse.bat).", go: "#fba" };
      return { a: `Your top sellers by profit (last 30 days):${ol(top.map((p) => `<b>${esc(p.title.slice(0, 60))}</b>: ${gbp(p.profit)} profit, ${p.units} units`))}`, go: "#fba" };
    }
    if (has(/profit|made|make|earn|sales|revenue|sold|units|margin|fba|amazon/)) {
      if (!live) return { a: "FBA figures are offline. SellerFuse needs you to log in again (connect-sellerfuse.bat).", go: "#fba" };
      const p = f[period] || {};
      return { a: `${periodName[0].toUpperCase() + periodName.slice(1)}: <b>${gbp(p.profit)}</b> profit on <b>${gbp(p.sales)}</b> sales${p.units != null ? `, <b>${p.units}</b> units` : ""}${p.margin != null ? `, ${Number(p.margin).toFixed(1)}% margin` : ""}.`, go: "#fba" };
    }
    if (has(/isa|vanguard|portfolio|shares|invest|stocks/)) {
      const i = D.isa;
      return { a: `ISA is worth <b>${gbp(i.value)}</b>, ${i.dayChangePct >= 0 ? "up" : "down"} <b>${Math.abs(i.dayChangePct).toFixed(2)}%</b> today${i.return != null ? `, total return <b>${gbp(i.return)}</b>` : ""}.`, go: "#isa" };
    }
    if (has(/lead|deal|flip|arbitrage|buy/)) {
      const open = (D.deals.leads || []).filter((l) => isProfitLead(l) && !l.status);
      const best = [...open].sort((a, b) => (b.profit || 0) - (a.profit || 0)).slice(0, 3);
      return { a: `<b>${open.length}</b> open profit leads.${best.length ? " Best by profit:" + ol(best.map((l) => `<b>${esc(l.title.slice(0, 55))}</b>: ${gbp(l.profit)}${l.roi != null ? ` · ${l.roi}% ROI` : ""} (${esc(l.source)})`)) : ""}`, go: "#deals" };
    }
    if (has(/code|otp|pin|parcel|deliver/)) {
      const codes = (D.otp.codes || []).filter((c) => c.today);
      return { a: codes.length ? `Today's delivery codes:${ol(codes.map((c) => `<b>${esc(c.code)}</b>: ${esc(c.carrier)} → ${esc(c.dest || "check")}`))}` : "No delivery codes today.", go: "#important" };
    }
    if (has(/email|mail|inbox|urgent|important/)) {
      if (!D.important || !D.important.configured) return { a: "Email isn't connected yet.", go: "#important" };
      const hi = impItems().filter((x) => x.priority === 1);
      return { a: hi.length ? `<b>${hi.length}</b> high-priority emails:${ol(hi.slice(0, 4).map((x) => `<b>${esc(x.subject.slice(0, 60))}</b> · ${esc(x.reason)}`))}` : "No high-priority emails. You're on top of it.", go: "#important" };
    }
    if (has(/claim|reclaim|reimburs|leak/)) {
      const items = actionItems();
      const r = D.claimsHub && D.claimsHub.overview;
      return { a: r ? `<b>${gbp(r.atRisk14.value)}</b> at risk in the next 14 days, <b>${items.length}</b> actions waiting.${items.length ? ol(items.slice(0, 3).map((a) => `${esc(a.verb)}: <b>${esc(a.title.slice(0, 50))}</b>${a.days != null ? ` (${a.days}d left)` : ""}`)) : ""}` : "Claims data isn't loaded yet.", go: "#claims" };
    }
    if (has(/job|application|applied|interview|assessment|graduate/)) {
      const j = D.jobs;
      return { a: `<b>${j.matches.length}</b> top job matches, <b>${j.appliedThisWeek ?? 0}</b> applied this week, <b>${(j.followUps || []).length}</b> in process.`, go: "#jobs" };
    }
    if (has(/stock|inventory|restock|out of/)) {
      const al = (f.alerts || []).slice(0, 4);
      return { a: al.length ? `Stock alerts:${ol(al.map((x) => `<b>${esc(x.title)}</b>${x.meta ? " · " + esc(x.meta) : ""}`))}` : "No stock alerts.", go: "#fba" };
    }
    if (has(/calendar|today|tomorrow|next|schedule|event|deadline|plan|week|busy|free/)) {
      const day = has(/tomorrow/) ? 1 : 0;
      const evs = (D.calendar || []).filter((e) => has(/week/) ? e.d >= 0 && e.d < 7 : e.d === day);
      return { a: evs.length ? `${has(/week/) ? "This week" : day ? "Tomorrow" : "Today"}:${ol(evs.slice(0, 6).map((e) => `${e.t ? `<b>${e.t}</b> ` : ""}${esc(e.title)}`))}` : `Nothing in the calendar ${day ? "tomorrow" : "today"}.`, go: "#calendar" };
    }
    return { a: "I can answer about profit, sales, best sellers, stock, ISA, leads, emails, delivery codes, claims, jobs and your calendar. Try <b>\"what's my profit this month?\"</b>" };
  }

  // ---------- Voice greeting (first open each day, browser speech) ----------
  const voiceKey = "cc-voice", voiceDayKey = "cc-voice-day";
  const store = { get: (k) => { try { return localStorage.getItem(k); } catch { return null; } }, set: (k, v) => { try { localStorage.setItem(k, v); } catch {} } };
  const voiceOn = () => store.get(voiceKey) !== "off" && "speechSynthesis" in window;
  function speakBrief() {
    if (!("speechSynthesis" in window)) return;
    const tmp = document.createElement("div");
    tmp.innerHTML = aiBrief();
    // say "£478.86" naturally
    const said = [...tmp.querySelectorAll(".brief-text")].map((x) => x.textContent.replace(/£([\d,]+)\.(\d\d)/g, (_, a, b) => `${a} pounds ${b}`).replace(/£([\d,]+)/g, "$1 pounds"));
    const text = `${greeting()}, ${D.user.name}. Here's your brief. ${said.join(" ")}`;
    speechSynthesis.cancel();
    const u = new SpeechSynthesisUtterance(text);
    const vs = speechSynthesis.getVoices();
    u.voice = vs.find((v) => /Sonia|Libby|Google UK English Female/i.test(v.name)) || vs.find((v) => v.lang === "en-GB") || null;
    u.rate = 1.02; u.pitch = 1;
    speechSynthesis.speak(u);
  }
  function maybeGreet() {
    const today = new Date().toDateString();
    if (!voiceOn() || store.get(voiceDayKey) === today) return;
    // Browsers only allow speech after you interact with the page, so greet on the first click/key of the day
    const go = () => {
      document.removeEventListener("pointerdown", go, true); document.removeEventListener("keydown", go, true);
      if (store.get(voiceDayKey) === today || !voiceOn()) return;
      store.set(voiceDayKey, today);
      setTimeout(speakBrief, 300);
    };
    document.addEventListener("pointerdown", go, true); document.addEventListener("keydown", go, true);
  }
  function voiceButton() {
    const b = $("#voiceBtn");
    if (!b) return;
    b.classList.toggle("on", voiceOn());
    b.title = voiceOn() ? "Voice brief on: click to hear it, right-click to mute" : "Voice brief muted: click to turn on";
  }
  document.addEventListener("click", (e) => {
    if (!e.target.closest("#voiceBtn")) return;
    if (!voiceOn()) { store.set(voiceKey, "on"); voiceButton(); }
    if (speechSynthesis.speaking) speechSynthesis.cancel(); else speakBrief();
  });
  document.addEventListener("contextmenu", (e) => {
    if (!e.target.closest("#voiceBtn")) return;
    e.preventDefault(); speechSynthesis.cancel(); store.set(voiceKey, voiceOn() ? "off" : "on"); voiceButton();
  });
  setTimeout(() => { voiceButton(); maybeGreet(); }, 0);

  // ---------- Theme menu ----------
  function themeMenu() {
    const m = $("#themeMenu");
    if (!m || !window.FX) return;
    const cur = document.documentElement.getAttribute("data-theme") || "nebula";
    m.innerHTML = FX.themes.map((t) => `<button class="theme-opt ${t.id === cur ? "on" : ""}" data-theme="${t.id}"><span class="theme-sw" style="background:${t.sw}"></span>${t.name}</button>`).join("");
  }
  document.addEventListener("click", (e) => {
    const m = $("#themeMenu");
    if (!m) return;
    if (e.target.closest("#themeBtn")) { themeMenu(); m.classList.toggle("open"); return; }
    const opt = e.target.closest(".theme-opt");
    if (opt) { FX.setTheme(opt.dataset.theme, true); m.classList.remove("open"); return; }
    if (!e.target.closest("#themeMenu")) m.classList.remove("open");
  });

  // ---------- Live activity feed ----------
  const seenFeed = new Set();
  let feedSig = "";
  function feedEvents() {
    const ev = [];
    (D.dealsLive ? D.deals.leads : []).filter((l) => isProfitLead(l) && l.time && l.time.includes("T")).slice(0, 25).forEach((l) =>
      ev.push({ t: l.time, k: "lead", tag: `LEAD/${l.source}`, text: `${l.title.slice(0, 60)} ${l.profit != null ? "+" + gbp(l.profit) : ""}`, href: "#deals", id: "l" + l.key }));
    if (D.important && D.important.items) D.important.items.slice(0, 20).forEach((x) =>
      ev.push({ t: x.received, k: x.priority === 1 ? "hot" : "mail", tag: x.priority === 1 ? "MAIL/HIGH" : "MAIL", text: x.subject.slice(0, 52), href: "#important", id: "m" + x.id }));
    (D.otp.codes || []).forEach((c) => ev.push({ t: c.received, k: "code", tag: `OTP/${(c.dest || "check").toUpperCase()}`, text: `${c.carrier} code ${c.code}`, href: "#important", id: "o" + c.code + c.received }));
    if (D.fbaLive && D.fbaStatus.updated) ev.push({ t: new Date().toISOString().slice(0, 10) + "T" + (D.fbaStatus.updated.match(/\d\d:\d\d/) || ["00:00"])[0], k: "lead", tag: "FBA", text: `sync · ${gbp(D.fba.today.profit)} profit today`, href: "#fba", id: "fba" + D.fbaStatus.updated });
    return ev.filter((e) => e.t && !isNaN(new Date(e.t))).sort((a, b) => new Date(b.t) - new Date(a.t)).slice(0, 30);
  }
  function renderFeed() {
    let el = $("#feed");
    if (!el) {
      el = document.createElement("div");
      el.id = "feed"; el.className = "feed" + (store.get("cc-feed") === "collapsed" ? " collapsed" : "");
      el.innerHTML = `<div class="feed-head"><span class="dot"></span>Activity stream<span class="chev">▾</span></div><div class="feed-body"></div>`;
      $("#sidebar").insertBefore(el, $("#sidebar .sidebar-foot"));
      el.querySelector(".feed-head").addEventListener("click", () => { el.classList.toggle("collapsed"); store.set("cc-feed", el.classList.contains("collapsed") ? "collapsed" : "open"); });
    }
    const evs = feedEvents();
    const sig = evs.map((e) => e.id).join("|");
    if (sig === feedSig) return;
    const first = !feedSig; feedSig = sig;
    const hhmm = (t) => { const d = new Date(t); const today = d.toDateString() === new Date().toDateString(); return today ? d.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" }) : d.toLocaleDateString("en-GB", { day: "2-digit", month: "short" }); };
    el.querySelector(".feed-body").innerHTML = evs.length ? evs.map((e) => {
      const isNew = !first && !seenFeed.has(e.id);
      seenFeed.add(e.id);
      return `<div class="feed-row ${isNew ? "new" : ""}"><span class="ft">${hhmm(e.t)}</span><span class="fk ${e.k}">${esc(e.tag)}</span><a href="${e.href}">${esc(e.text)}</a></div>`;
    }).join("") : `<div class="feed-row"><span class="ft">--:--</span><span>› waiting for signals…</span></div>`;
  }
  setInterval(renderFeed, 4000);
  setTimeout(renderFeed, 1500);

  // ---------- Odometer: numbers roll to their new value on data refreshes ----------
  const NUM_SEL = ".hero-value, .kpi-value, .stage-n, .monitor-stats b";
  function snapshotNumbers(root) { return [...root.querySelectorAll(NUM_SEL)].map((el) => el.textContent); }
  function rollNumbers(root, before) {
    const els = [...root.querySelectorAll(NUM_SEL)];
    if (els.length !== before.length) return;
    const num = (t) => { const m = /-?[\d,]+(?:\.\d+)?/.exec(t); return m ? parseFloat(m[0].replace(/,/g, "")) : null; };
    els.forEach((el, i) => {
      const oldT = before[i], newT = el.textContent;
      if (oldT === newT || el.children.length) return;
      const a = num(oldT), b = num(newT);
      if (a === null || b === null) return;
      el.classList.remove("num-up", "num-down");
      void el.offsetWidth;
      el.classList.add(b >= a ? "num-up" : "num-down");
      if (oldT.length !== newT.length) return; // width changed: just flash
      // Same width: roll each changed digit like an odometer
      el.innerHTML = [...newT].map((ch, k) => {
        const o = oldT[k];
        if (o === ch || !/\d/.test(ch) || !/\d/.test(o)) return esc(ch);
        const up = b >= a;
        return `<span class="odo"><span class="odo-in ${up ? "up" : "down"}"><span>${up ? o : ch}</span><span>${up ? ch : o}</span></span></span>`;
      }).join("");
      setTimeout(() => { if (el.querySelector(".odo")) el.textContent = newT; }, 1100);
    });
  }

  // ---------- Live system HUD ----------
  const HUD_SOURCES = [
    { key: "fba", label: "FBA", every: 15, go: "#fba" },
    { key: "monitors", label: "Monitors", every: 2, go: "#deals" },
    { key: "important", label: "Gmail", every: 10, go: "#important" },
    { key: "otp", label: "OTP", every: 1.5, go: "#important" },
    { key: "keepa", label: "Keepa", every: 10, go: "#deals" },
    { key: "calendar", label: "Calendar", every: 10, go: "#calendar" },
    { key: "reclaim", label: "Reclaim", every: 30, go: "#claims" },
    { key: "jobs", label: "Jobs", every: 15, go: "#jobs" },
    { key: "isa", label: "ISA", every: 10, go: "#isa" },
    { key: "purchases", label: "Purchases", every: 20, go: "#purchases" },
    { key: "deadlines", label: "Deadlines", every: 30, go: "#calendar" },
  ];
  let health = null;
  async function loadHealth() {
    try { health = await getJSON("/api/health"); } catch { health = { down: true }; }
    renderHud();
  }
  const ago = (iso) => {
    if (!iso) return "—";
    const s = Math.max(0, (Date.now() - new Date(iso)) / 1000);
    return s < 60 ? `${Math.round(s)}s` : s < 3600 ? `${Math.round(s / 60)}m` : s < 86400 ? `${Math.round(s / 3600)}h` : `${Math.round(s / 86400)}d`;
  };
  function hudItems() {
    if (!health) return [];
    if (health.down) return [{ label: "Server", st: "err", age: "offline", go: "#overview" }];
    const items = HUD_SOURCES.map((s) => {
      const t = health.checked && health.checked[s.key];
      const mins = t ? (Date.now() - new Date(t)) / 60000 : Infinity;
      const st = health.errors && health.errors[s.key] ? "err" : !t ? "wait" : mins > s.every * 3 ? "warn" : "ok";
      return { label: s.label, st, age: ago(t), go: s.go, title: `${s.label}: last check ${t ? new Date(t).toLocaleTimeString("en-GB") : "pending"} · runs every ${s.every < 2 ? s.every * 60 + "s" : s.every + " min"}` };
    });
    (D.dealsLive ? D.deals.monitors : []).filter((m) => !m.manual).forEach((m) => items.push({
      label: m.store, st: !m.running ? "err" : m.status === "ok" ? "ok" : "warn", age: ago(m.lastActivity), go: "#deals", svc: true,
      title: `${m.name}: ${m.lastEvent || ""}`,
    }));
    return items;
  }
  function renderHud() {
    let el = $("#hud");
    if (!el) {
      el = document.createElement("div");
      el.id = "hud"; el.className = "hud";
      $(".main").insertBefore(el, $("#view"));
    }
    const items = hudItems();
    const bad = items.filter((x) => x.st === "warn" || x.st === "err").length;
    el.innerHTML = `<span class="hud-tag"><span class="dot ${bad ? "warn" : "ok"}"></span>SYS ${bad ? bad + " ALERT" + (bad > 1 ? "S" : "") : "NOMINAL"}</span>` +
      items.map((x) => `<a class="hud-item st-${x.st} ${x.svc ? "svc" : ""}" href="${x.go}" title="${esc(x.title || "")}"><i></i>${esc(x.label)}<b>${x.st === "wait" ? "…" : x.age}</b></a>`).join("") +
      (health && health.started ? `<span class="hud-up">UPTIME ${ago(health.started)}</span>` : "");
    const pill = $(".sidebar-foot .status-pill");
    if (pill) pill.innerHTML = `<span class="dot ${bad ? "warn" : "ok"}"></span>${bad ? `${bad} service${bad > 1 ? "s" : ""} need attention` : "All systems running"}`;
  }
  loadHealth();
  setInterval(loadHealth, 15000);
  setInterval(renderHud, 5000);

  // ---------- Desktop notifications ----------
  const NOTIFY_KEY = "cc-notify", SEEN_KEY = "cc-notified", RULE_KEY = "cc-notify-rule", LEAD_RULE = "lead5";
  const notifyOn = () => "Notification" in window && Notification.permission === "granted" && store.get(NOTIFY_KEY) !== "off";
  let seenN = new Set(); try { seenN = new Set(JSON.parse(store.get(SEEN_KEY) || "[]")); } catch {}
  let seeded = seenN.size > 0;
  function notifyCandidates() {
    const out = [];
    if (D.important && D.important.items) D.important.items.filter((x) => x.priority === 1 && x.unread).forEach((x) =>
      out.push({ id: "m" + x.id, title: `📧 ${x.reason}`, body: `${x.subject}\n${x.from}`, go: "#important" }));
    (D.otp.codes || []).filter((c) => c.today).forEach((c) =>
      out.push({ id: "o" + c.code + c.received, title: `📦 ${c.carrier} code ${c.code}`, body: `${(destInfo[c.dest] || destInfo.Unknown).label} · ${c.item || c.subject || ""}`, go: "#important" }));
    keepaActive().forEach((a) =>
      out.push({ id: "k" + a.id, title: `🔔 Keepa${a.test ? " TEST" : ""}: ${a.name}`, body: `${a.priceText} on amazon.${a.tld} · ${a.priceType} price ${a.causeText}`, go: "#deals" }));
    // Leads ping from £5 profit (user, 7 Nov 2026: a £7.87 / 38% / 700-a-month TK Maxx slow cooker never pinged under the
    // old £20-or-60% rule). Saved leads already pass the ROI and sales rules; gated and EU-plug ones ping only at £20+.
    if (D.dealsLive) D.deals.leads.filter((l) => isProfitLead(l) && !l.status && ((l.profit || 0) >= 20 || ((l.profit || 0) >= 5 && !l.gated && !l.euPlug))).forEach((l) =>
      out.push({ id: "l" + l.key, title: `⚡ ${l.source} lead +${gbp(l.profit)}${l.roi != null ? ` · ${l.roi}% ROI` : ""}${l.spm ? ` · ${l.spm}/mo` : ""}`, body: `${l.title}${l.store ? `\nBuy at ${l.store}${l.buy != null ? " " + gbp(l.buy) : ""}` : ""}`, go: "#deals" }));
    return out;
  }
  function checkNotifications() {
    const cands = notifyCandidates();
    if (!cands.length) return;
    // First run: remember what's already there so you aren't flooded with old items
    if (!seeded) { cands.forEach((c) => seenN.add(c.id)); seeded = true; saveSeen(); if (D.dealsLive) store.set(RULE_KEY, LEAD_RULE); return; }
    // The lead rule changed: count the leads already on the page as seen once, so only new ones ping
    if (D.dealsLive && store.get(RULE_KEY) !== LEAD_RULE) { cands.filter((c) => c.id[0] === "l").forEach((c) => seenN.add(c.id)); store.set(RULE_KEY, LEAD_RULE); saveSeen(); }
    const fresh = cands.filter((c) => !seenN.has(c.id));
    fresh.forEach((c) => seenN.add(c.id));
    if (fresh.length) saveSeen();
    if (!notifyOn()) return;
    fresh.slice(0, 4).forEach((c) => {
      try {
        const n = new Notification(c.title, { body: c.body, tag: c.id, icon: "data:image/svg+xml," + encodeURIComponent("<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'><rect width='32' height='32' rx='8' fill='#6d6af7'/><path d='M9 16h14M16 9v14' stroke='white' stroke-width='3' stroke-linecap='round'/></svg>") });
        n.onclick = () => { window.focus(); location.hash = c.go; n.close(); };
      } catch {}
    });
    if (fresh.length > 4) try { new Notification(`+${fresh.length - 4} more alerts`, { body: "Open the Command Centre to see them all." }); } catch {}
  }
  function saveSeen() { store.set(SEEN_KEY, JSON.stringify([...seenN].slice(-600))); }
  function bellState() {
    const b = $(".topbar .has-badge");
    if (!b) return;
    b.id = "bellBtn";
    const urgent = (D.important && D.important.items ? D.important.items.filter((x) => x.priority === 1 && x.unread).length : 0) + (D.otp.codes || []).filter((c) => c.today).length + keepaActive().length;
    const badge = b.querySelector(".badge");
    if (badge) { badge.textContent = urgent; badge.style.display = urgent ? "" : "none"; }
    b.classList.toggle("on", notifyOn());
    b.title = !("Notification" in window) ? "Notifications not supported" : notifyOn() ? "Desktop alerts ON: click to turn off" : Notification.permission === "denied" ? "Desktop alerts blocked in the browser's site settings" : "Click to turn on desktop alerts";
  }
  document.addEventListener("click", async (e) => {
    if (!e.target.closest("#bellBtn")) return;
    if (!("Notification" in window)) return;
    if (Notification.permission === "default") await Notification.requestPermission();
    else if (Notification.permission === "granted") store.set(NOTIFY_KEY, notifyOn() ? "off" : "on");
    if (notifyOn()) try { new Notification("Desktop alerts on ✓", { body: "You'll get urgent emails, delivery codes and big leads while the dashboard is open." }); } catch {}
    bellState();
  });
  setInterval(() => { checkNotifications(); bellState(); }, 15000);
  setTimeout(() => { checkNotifications(); bellState(); }, 9000);

  // ---------- Weekly recap (shows from Monday until dismissed) ----------
  const iso = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  function lastWeek() {
    const t = new Date(); t.setHours(0, 0, 0, 0);
    const mon = new Date(t); mon.setDate(t.getDate() - ((t.getDay() + 6) % 7) - 7);
    const sun = new Date(mon); sun.setDate(mon.getDate() + 6);
    return { mon, sun, key: iso(mon) };
  }
  D.recap = null;
  async function loadRecap() {
    const w = lastWeek();
    if (store.get("cc-recap-dismissed") === w.key) return;
    try {
      const r = await getJSON(`/api/fba/range?from=${iso(w.mon)}&to=${iso(w.sun)}`);
      D.recap = { ...w, fba: r.current ? r : null };
    } catch { D.recap = { ...w, fba: null }; }
    if ((location.hash.slice(1) || "overview") === "overview") render();
  }
  function recapCard() {
    const R = D.recap;
    if (!R) return "";
    const end = new Date(R.sun); end.setHours(23, 59, 59);
    const inWeek = (t) => { if (!t) return false; const d = new Date(t); return d >= R.mon && d <= end; };
    const f = R.fba && R.fba.current, ch = R.fba && R.fba.change;
    const best = R.fba && (R.fba.topProducts || [])[0];
    const leads = D.dealsLive ? D.deals.leads.filter((l) => isProfitLead(l) && inWeek(l.time)) : [];
    const bought = D.dealsLive ? D.deals.leads.filter((l) => l.status === "bought" && inWeek(l.statusAt)) : [];
    let apps = null;
    if (D.jobs && D.jobs.applied30) {
      const n = D.jobs.applied30.length; apps = 0;
      D.jobs.applied30.forEach((v, i) => { const d = new Date(); d.setHours(12, 0, 0, 0); d.setDate(d.getDate() - (n - 1 - i)); if (d >= R.mon && d <= end) apps += v; });
    }
    const rec = D.claimsHub && D.claimsHub.overview ? D.claimsHub.overview.recovered30 : null;
    const fmtD = (d) => d.toLocaleDateString("en-GB", { day: "numeric", month: "short" });
    const tile = (label, value, sub = "") => `<div class="recap-tile"><div class="cell-sub">${label}</div><div class="recap-v">${value}</div>${sub ? `<div class="cell-sub">${sub}</div>` : ""}</div>`;
    return `
      <div class="card recap span-12">
        <div class="card-head"><div><div class="eyebrow" style="color:var(--accent)">Weekly recap</div><div class="card-title">${fmtD(R.mon)} – ${fmtD(R.sun)}</div></div>
          <button class="icon-btn" id="recapDismiss" title="Dismiss until next Monday" aria-label="Dismiss">✕</button></div>
        <div class="recap-grid">
          ${f ? tile("Profit", gbp(f.profit), ch && ch.profit != null ? deltaSpan(ch.profit).replace(" vs previous period", " vs week before") : "") : tile("Profit", "—", "SellerFuse offline")}
          ${f ? tile("Sales", gbp(f.sales), `${f.units} units · ${f.margin != null ? f.margin.toFixed(1) + "% margin" : ""}`) : ""}
          ${best ? tile("Best seller", esc(best.title.split(/[|,–-]/)[0].trim().slice(0, 34)), `${gbp(best.profit)} profit · ${best.units} units`) : ""}
          ${tile("Leads", `${leads.length}`, `${bought.length} bought`)}
          ${apps != null ? tile("Applications", `${apps}`, "sent that week") : ""}
          ${rec != null ? tile("Claims recovered", gbp(rec), "last 30 days") : ""}
        </div>
      </div>`;
  }
  document.addEventListener("click", (e) => {
    if (!e.target.closest("#recapDismiss")) return;
    store.set("cc-recap-dismissed", D.recap.key); D.recap = null; render();
  });
  setTimeout(loadRecap, 2500);

  // ---------- Purchases tracker (order emails + purchases sheets + prep centre) ----------
  D.purchases = { loading: true };
  // Tracker layout (user, 2 Nov 2026: the board was "so messy"): one clean list like the phone tracker. A row carries the
  // journey and at most one small warning sign; everything else lives in the panel it opens.
  const PUR_PAGE = 100;
  let purScope = store.get("cc-pur-scope") || "All", purStage = store.get("cc-pur-stage") || "open", purQuery = "", purLimit = PUR_PAGE;
  let purNoteEdit = null, purNoteDraft = null, purOrphOpen = false, purPrepOpen = false, purVatOpen = null;
  const purOpened = new Set();
  const PUR_SCOPES = [["All", "All"], ["Prep", "Prep centre"], ["Home", "Home"], ["Personal", "Personal"]];
  const PUR_STAGES = [["ordered", "Ordered"], ["transit", "In transit"], ["delivered", "Delivered"], ["atprep", "At prep"],
    ["prepped", "Prepped"], ["sent", "Sent"], ["amazon", "Received by Amazon"], ["cancelled", "Cancelled"]];
  const PUR_DOTS = ["Ordered", "Dispatched", "At prep", "Prepped", "Sent", "Received by Amazon"];
  const PUR_TICK = '<svg viewBox="0 0 24 24"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg>';
  const curFmt = (n, c) => n == null ? "" : (c === "€" ? "€" + Number(n).toLocaleString("en-GB", { minimumFractionDigits: 2, maximumFractionDigits: 2 }) : gbp(n));
  // Prep check (the old Prep page, merged in 18 Oct 2026): Source2Store portal + order emails, per order
  const PREP_CATS = [
    { k: "cancelled", label: "Cancelled, still open", tint: "red", ic: "alert" },
    { k: "missing", label: "Not booked in", tint: "red", ic: "box" },
    { k: "short", label: "Short delivery", tint: "amber", ic: "alert" },
    { k: "transit", label: "Stuck in transit", tint: "amber", ic: "truck" },
    { k: "atprep", label: "At prep, not sent", tint: "blue", ic: "clock" },
  ];
  const EMAIL_CHIP = { cancelled: ["Cancelled", "red"], refunded: ["Refunded", "red"], delayed: ["Delayed", "amber"],
    dispatched: ["Shipped", "blue"], delivered: ["Delivered", "green"], ordered: ["Ordered only", "muted"] };
  const shortDate = (s) => s ? new Date(s.replace(" ", "T")).toLocaleDateString("en-GB", { day: "numeric", month: "short" }) : "";
  const emailChip = (e) => { const [t, tint] = EMAIL_CHIP[(e || {}).verdict] || ["No emails", "muted"]; return `<span class="chip prep-chip tint-${tint}" title="${esc((e || {}).subject || "")}">${t}${e && e.when && e.verdict !== "ordered" ? " · " + shortDate(e.when) : ""}</span>`; };
  // a prep tile counts the orders that carry its flag (so each one has a ✓ Done button; ticked ones drop out)
  const prepLive = (c, k) => !!c.prep && c.prep.cat === k && (c.problems || []).some((p) => p.prep === k);
  // a cancelled order only needs you when money is still out (charged, no refund seen)
  const purOpen = (c) => c.stage !== "cancelled" || (c.problems || []).some((x) => x.type === "money");
  const purProblem = (c) => (c.problems || []).length > 0 && purOpen(c);
  // ticked "Done" by you and nothing new since: greyed out, out of the Problems count (one click undoes it)
  const purDone = (c) => !!c.done && !(c.problems || []).length;
  // the SKU as Amazon and Source2Store show it (ASIN-cost-date-qty); click to copy, then search for it in either
  function purSku(c) {
    const inv = (c.inv || {}).sku, s2s = (c.portal || {}).sku || (c.inv || {}).s2sSku;
    if (!inv && !s2s) return "";
    const chip = (label, v) => `<span class="pur-sku" data-copy="${esc(v)}" title="Click to copy">${label}${esc(v)}</span>`;
    return `<div class="pur-sku-row">${inv && s2s && inv !== s2s ? chip("Amazon ", inv) + chip("S2S ", s2s) : chip("", inv || s2s)}</div>`;
  }
  // Chase the shop (user, 18 Oct 2026): preview -> Send from the order's inbox; replies are watched
  const isAmazonShop = (c) => /^Amazon/.test(c.source || "");
  function purChase(c) {
    const ch = c.chase;
    const status = ch ? `<div class="pur-chase ${ch.replyAt ? "replied" : ch.again ? "again" : ""}">✉ Chased ${esc(ch.shop || c.source)} ${shortDate(ch.at)}${ch.count > 1 ? ` (${ch.count}×)` : ""} · ${
      ch.replyAt ? `↩ replied ${shortDate(ch.replyAt)}` : ch.again ? "no reply in 3 working days" : "waiting for a reply"}</div>` : "";
    // chased and still inside the 3 working days: just the status (no button, so nobody chases twice by accident)
    if (!c.chaseable || purDone(c) || (ch && !ch.again && !isAmazonShop(c))) return status;
    const label = isAmazonShop(c) ? "Contact Amazon" : ch ? "✉ Chase again" : "✉ Chase";
    return `${status}<button class="mini-btn pur-chase-btn" data-chase="${esc(c.id)}" ${ch && !isAmazonShop(c) ? 'data-followup="1"' : ""}>${label}</button>`;
  }
  function chaseModal(html) {
    let m = document.getElementById("chaseModal");
    if (!m) { m = document.createElement("div"); m.id = "chaseModal"; m.className = "chase-modal"; document.body.appendChild(m); }
    m.innerHTML = html ? `<div class="chase-panel card">${html}</div>` : "";
    m.style.display = html ? "flex" : "none";
    return m;
  }
  async function openChase(key, followup) {
    const c = (D.purchases.cards || []).find((x) => x.id === key);
    if (!c) return;
    chaseModal(`<div class="card-title">✉ Chase ${esc(c.source)}</div><div class="cell-sub" style="margin-top:8px">Writing the email…</div>`);
    let d;
    try { d = await (await fetch("/api/purchases/chase/draft", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ key, followup }) })).json(); }
    catch { d = { ok: false, error: "couldn't reach the dashboard" }; }
    if (!d.ok) { chaseModal(`<div class="card-title">✉ Chase ${esc(c.source)}</div><div class="banner">${esc(d.error || "Something went wrong")}</div><div class="chase-actions"><button class="btn" data-chase-close>Close</button></div>`); return; }
    const head = `<div class="card-title">${isAmazonShop(c) ? "Contact Amazon" : "✉ Chase " + esc(c.source)}</div>
      <div class="cell-sub" style="margin:4px 0 12px">${c.qty ? c.qty + "× " : ""}${esc(c.title)}${c.order ? " · order " + esc(c.order) : ""}${d.why ? "<br>Flag: " + esc(d.why) : ""}</div>`;
    if (d.amazon) {
      chaseModal(`${head}<div class="cell-sub">Amazon orders can't be chased by email. Open the order, choose <b>Problem with order / Get help</b>, and paste this into the chat:</div>
        <textarea class="chase-body" id="chaseText" rows="6">${esc(d.amazon.text)}</textarea>
        <div class="chase-actions"><button class="btn" data-chase-copy>Copy text</button>${d.amazon.link ? `<a class="btn" href="${esc(d.amazon.link)}" target="_blank" rel="noopener">Open the order on Amazon ↗</a>` : ""}<button class="btn" data-chase-close>Close</button></div>`);
      return;
    }
    chaseModal(`${head}
      ${d.note ? `<div class="banner" style="margin-bottom:10px">${esc(d.note)}</div>` : ""}
      <label class="chase-field"><span>To</span><input id="chaseTo" value="${esc(d.to || "")}" placeholder="shop's support email"></label>
      <label class="chase-field"><span>From</span><select id="chaseFrom">${(d.fromOptions || []).map((a) => `<option ${a === d.from ? "selected" : ""}>${esc(a)}</option>`).join("")}</select></label>
      <label class="chase-field"><span>Subject</span><input id="chaseSubject" value="${esc(d.subject)}"></label>
      <textarea class="chase-body" id="chaseBody" rows="11">${esc(d.body)}</textarea>
      <div class="cell-sub">${d.threadId ? "Sent as a reply in the shop's own email thread. " : ""}Nothing is sent until you press Send.</div>
      <div class="chase-actions"><button class="btn primary" data-chase-send="${esc(key)}" data-thread="${esc(d.threadId || "")}">Send</button><button class="btn" data-chase-close>Cancel</button></div>`);
  }
  document.addEventListener("click", async (e) => {
    const open = e.target.closest("[data-chase]");
    if (open) { openChase(open.dataset.chase, !!open.dataset.followup); return; }
    if (e.target.closest("[data-chase-close]") || e.target.id === "chaseModal") { chaseModal(""); return; }
    if (e.target.closest("[data-chase-copy]")) { const t = document.getElementById("chaseText"); navigator.clipboard?.writeText(t.value); e.target.textContent = "Copied ✓"; return; }
    const send = e.target.closest("[data-chase-send]");
    if (!send) return;
    const key = send.dataset.chaseSend, val = (id) => (document.getElementById(id) || {}).value || "";
    send.disabled = true; send.textContent = "Sending…";
    let r;
    try {
      r = await (await fetch("/api/purchases/chase/send", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ key, to: val("chaseTo"), from: val("chaseFrom"), subject: val("chaseSubject"), body: val("chaseBody"), threadId: send.dataset.thread || null }) })).json();
    } catch { r = { ok: false, error: "couldn't reach the dashboard" }; }
    if (!r.ok) { send.disabled = false; send.textContent = "Send"; const b = document.querySelector(".chase-panel .chase-err") || document.querySelector(".chase-panel").insertAdjacentElement("afterbegin", Object.assign(document.createElement("div"), { className: "banner chase-err" })); b.textContent = r.error || "Not sent"; return; }
    const cards = D.purchases.cards || [], i = cards.findIndex((x) => x.id === key);
    if (i >= 0 && r.card) cards[i] = r.card;
    chaseModal(`<div class="card-title">✉ Sent</div><div class="cell-sub" style="margin-top:8px">Sent to ${esc(val("chaseTo"))} from ${esc(val("chaseFrom"))}. It's noted on the card, and the card will say when they reply (or offer "Chase again" after 3 working days).</div><div class="chase-actions"><button class="btn" data-chase-close>Close</button></div>`);
    render();
  });
  function purPortal(c) {
    const po = c.portal, pp = c.prep;
    // going home (your Send Home sheet / your home address): no Source2Store parcel is expected
    if (c.dest === "Me" && !po) return `<div class="pur-portal">🏠 <b>Home delivery</b>: no prep parcel needed</div>`;
    if (!po && !pp) return "";
    const st = po ? `<b>${esc(po.status)}</b>${po.qty ? ` · ${po.received ?? 0}/${po.qty}` : ""}${po.added ? ` · since ${shortDate(po.added)}` : ""}` : `<b>No parcel</b>`;
    return `<div class="pur-portal">${st}${pp && pp.email && pp.email.verdict ? " " + emailChip(pp.email) : ""}</div>${pp && pp.quiet ? `<div class="cell-sub" style="margin-top:3px">${esc(pp.quiet)}</div>` : ""}`;
  }
  function prepBanners(P) {
    const X = P.prep || {};
    return `${X.needsLogin ? `<div class="banner">${icon("alert")}<span>Source2Store login has expired: double-click <code>connect-source2store.bat</code> in Documents\\command-centre and log in. Showing the last read.</span></div>` : ""}
      ${X.error ? `<div class="banner">${icon("alert")}<span>Couldn't read Source2Store just now (${esc(X.error)}). Showing the last read.</span></div>` : ""}`;
  }
  // Send to S2S -> Source2Store watch (s2s_gap.py): sheet rows not in the portal yet. Since 10 Nov 2026 the user uses
  // SellerFuse instead of Invenno, and SellerFuse doesn't send to Source2Store, so every row is added by hand.
  let s2sGapOpen = false;
  function s2sGapBanner(P) {
    const G = P.s2sGap;
    if (!G || !G.count) return "";
    const day = (s) => new Date(s.slice(0, 10) + "T12:00").toLocaleDateString("en-GB", { day: "numeric", month: "short" });
    const at = (s) => s ? `${day(s)}${s.slice(11, 16) === "23:59" ? "" : " " + s.slice(11, 16)}` : "";
    const rows = G.missing.map((x) => `<tr>
        <td>${esc(day(x.date))}</td>
        <td><div class="cell-main">${esc(x.title)}</div><div class="cell-sub">Sheet row ${esc(String(x.row))} · ${esc(x.asin)}</div></td>
        <td class="num">${x.qty}</td><td class="num">${gbp(x.value)}</td>
        <td><span class="pur-sku" data-copy="${esc(x.sku)}" title="Click to copy">${esc(x.sku)}${x.skuSure ? "" : " *"}</span></td></tr>`).join("");
    const unsure = G.missing.some((x) => !x.skuSure);
    return `<details id="s2sGap" class="banner s2s-gap" ${s2sGapOpen ? "open" : ""}>
      <summary>${icon("alert")}<span><b>Add ${G.count} purchase${G.count === 1 ? "" : "s"} to Source2Store by hand.</b> ${G.count === 1 ? "It's" : "They're"} on your Send to S2S sheet since ${esc(at(G.since))} (${G.units} units, ${gbp(G.value)} at cost) but not in the portal. SellerFuse doesn't send purchases there, so use Add Parcel with the SKU, ASIN and quantity as on Amazon. <u>See the list</u></span></summary>
      <div class="table-wrap"><table class="prep-table"><thead><tr><th>Sheet date</th><th>Item</th><th class="num">Qty</th><th class="num">Cost</th><th>SKU (click to copy)</th></tr></thead><tbody>${rows}</tbody></table></div>
      <div class="cell-sub" style="margin-top:8px">${unsure ? "* the SKU's date can be the day after the sheet date: check the SKU on Amazon (Seller Central inventory) before adding the parcel. " : ""}Portal read ${esc(at(G.portalAt || ""))} · sheet read ${esc(at(G.sheetAt || ""))}${G.waiting ? ` · ${G.waiting} newer purchase${G.waiting === 1 ? "" : "s"} not flagged yet (flagged 6 hours after reaching the sheet)` : ""}${(G.handAdded || []).length ? ` · ${G.handAdded.length} you added by hand: ${G.handAdded.map((x) => esc(x.portalSku)).join(", ")}` : ""}</div>
    </details>`;
  }
  function prepStrip(P) {
    const X = P.prep;
    if (!X) return "";
    const cards = P.cards || [], PC = X.portalCounts || {}, orph = X.orphans || [];
    const when = (s) => s ? new Date(s).toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : "never";
    const flagged = PREP_CATS.reduce((a, c) => a + cards.filter((x) => prepLive(x, c.k)).length, 0);
    return `<details id="purPrep" class="card" style="margin-top:16px;padding:14px 16px" ${purPrepOpen || purStage.startsWith("prep:") ? "open" : ""}>
        <summary class="card-title" style="cursor:pointer">🏭 Prep check · Source2Store${flagged ? ` · ${flagged} flagged` : ""} <span class="cell-sub">click to open</span></summary>
        ${X.refreshing ? `<div class="cell-sub" style="margin-top:8px">Showing the last portal read while Source2Store is re-checked…</div>` : ""}
        <div class="row-flex" style="gap:10px;margin:10px 0 12px;flex-wrap:wrap;justify-content:space-between">
          <div class="card-sub">Portal read ${when(X.portalUpdated)} · emails checked ${when(X.emailChecked)} · open: ${["In Transit", "Needs Attention", "In Warehouse", "Prepping"].map((s) => `${esc(s)} <b>${PC[s] ?? "–"}</b>`).join(" · ")}</div>
          <div class="row-flex" style="gap:10px"><button class="btn" id="prepRecheck">${icon("refresh")}Re-check portal</button><a class="link" href="https://portal.source2store.co.uk/parcels" target="_blank" rel="noopener">Open portal ↗</a></div></div>
        <div class="prep-kpis">${PREP_CATS.map((c) => {
          const mine = cards.filter((x) => prepLive(x, c.k)), old = orph.filter((r) => r.cat === c.k).length;
          const val = mine.reduce((a, x) => a + (x.prep.value || 0), 0);
          return `<button class="card kpi prep-kpi ${purStage === "prep:" + c.k ? "on" : ""}" data-pur-stage="prep:${c.k}">
            <div class="kpi-label"><span class="kpi-icon tint-${c.tint}">${icon(c.ic)}</span>${c.label}</div>
            <div class="kpi-value">${mine.length}</div>
            <div class="kpi-foot"><span>${old ? `+${old} old parcel${old > 1 ? "s" : ""}` : ""}</span><span>${val ? gbp(val, 0) + " at cost" : "&nbsp;"}</span></div></button>`;
        }).join("")}</div>
      </details>`;
  }
  function orphanTable(rows, title) {
    if (!rows.length) return "";
    return `<div class="card flush" style="margin-top:16px"><div class="card-head" style="padding:16px 18px 0"><div><div class="card-title">${title}</div>
        <div class="card-sub">Open in Source2Store but no order on this page matches them: mostly old records to close in the portal</div></div><span class="chip">${rows.length}</span></div>
      <div class="table-wrap"><table class="prep-table"><thead><tr><th>Problem</th><th>Item</th><th class="num">Qty</th><th>Source2Store</th><th class="num">Value</th><th>What to do</th></tr></thead><tbody>
        ${rows.map((r) => `<tr><td><span class="chip tint-${(PREP_CATS.find((c) => c.k === r.cat) || {}).tint}">${esc((PREP_CATS.find((c) => c.k === r.cat) || {}).label || r.cat)}</span></td>
          <td><div class="cell-main">${esc(r.title)}</div><div class="cell-sub">${r.sku ? `<span class="pur-sku" data-copy="${esc(r.sku)}" title="Click to copy">SKU ${esc(r.sku)}</span>` : esc(r.asin || "")}${r.notes ? " · " + esc(r.notes) : ""}</div></td>
          <td class="num">${r.received != null ? `${r.received}/${r.qty}` : r.qty ?? ""}</td>
          <td>${r.portal ? `<div class="cell-main">${esc(r.portal)}</div><div class="cell-sub">since ${shortDate(r.added)}${r.age != null ? ` · ${r.age}d` : ""}</div>` : ""}</td>
          <td class="num">${r.value != null ? gbp(r.value, 0) : ""}</td><td>${esc(r.action)}</td></tr>`).join("")}
      </tbody></table></div></div>`;
  }
  // Stock = a SKU + ASIN going Home or to Prep (user, 2 Nov 2026). No sheet row after 2 days = personal (purchases.py);
  // younger than that it's the gap before the SKU is assigned, so it stays in the normal list.
  const purStock = (c) => !!(c.inv && c.inv.sku && c.inv.asin) && (c.dest === "Prep" || c.dest === "Me");
  const purWaiting = (c) => !c.personal && !purStock(c) && c.stage !== "cancelled";
  const PUR_JOURNEY = { ordered: [1, "Ordered", "ordered"], shipped: [2, "In transit", "transit"], delivered: [3, "Delivered", "delivered"], atprep: [3, "At prep centre", "atprep"],
    prepped: [4, "Prepped", "prepped"], sent: [5, "Sent to Amazon", "sent"], live: [6, "Received by Amazon", "amazon"], cancelled: [0, "Cancelled", "cancelled"] };
  // the server adds c.journey (tracker.annotate); a snapshot pushed before that falls back on the stage
  const purJourney = (c) => { if (c.journey) return c.journey; const f = PUR_JOURNEY[c.stage] || PUR_JOURNEY.ordered; return { dots: f[0], label: f[1], step: f[2], recv: false, sent: false, counts: null, shipments: [] }; };
  const purActive = (c) => {
    if (purProblem(c)) return true;
    const j = purJourney(c);
    if (c.stage === "cancelled") return false;
    if (c.personal) return j.dots < 3;   // a personal order is finished once it's delivered
    return j.dots < 6 || !!(j.counts && j.counts.atAmazon < j.counts.sent);
  };
  // a flagged "going to prep with no SKU" order shows under Prep as well as Personal until it's sorted
  const purInScope = (c, s) => s === "All" || (s === "Personal" ? !!c.personal : (!c.personal || purProblem(c)) && c.dest === (s === "Prep" ? "Prep" : "Me"));
  // ticked Done (and nothing new since) leaves every list but the Done chip
  const purInStage = (c, s) => s === "done" ? purDone(c) : purDone(c) ? false : s === "any" || (s === "open" ? purActive(c) : s === "problems" ? purProblem(c)
    : s.startsWith("prep:") ? prepLive(c, s.slice(5)) : purJourney(c).step === s);
  // an order email nobody could read shows as "Currys order CUR123": the store is on the line below anyway
  const purName = (c) => { const t = c.title || ""; return c.order && t.endsWith(" order " + c.order) ? "Order " + c.order : t; };
  const purStore = (c) => c.source === "Invenno" ? c.supplierName || "Store not known" : (c.source || "").replace(/^(mail|tr|emails?|e|news)\./, "") + (c.storeGuess ? " (guess)" : "");
  const purQty = (c) => c.qty || (c.inv || {}).qty || 0;
  const purCost = (c) => {
    const p = c.inv, q = purQty(c);
    return p && p.unit != null && q ? gbp(p.unit * q) : c.total ? curFmt(c.total, c.currency) : "";
  };
  const purTickBox = (on, what) => `<span class="pur-tick${on ? " on" : ""}" role="img" aria-label="${what}: ${on ? "yes" : "no"}" title="${what}: ${on ? "yes" : "no"}">${on ? PUR_TICK : ""}</span>`;
  // The shop's name carries the supplier link (user, 16 Nov 2026: "if there is a url, embed it in the site name"; no URL =
  // the name as plain text). supplierUrl = the shop's product page (purchases.supplier_links: the sheet row's Source URL,
  // else a bought dashboard lead). c.link stays the order-details page ("Order" in the panel).
  const purShop = (c, cls = "pur-shop") => c.supplierUrl
    ? `<a class="${cls}" href="${esc(c.supplierUrl)}" target="_blank" rel="noopener" title="${esc(c.supplierNote || "The shop's product page")}">${esc(purStore(c))}</a>`
    : esc(purStore(c));
  function purRow(c) {
    const j = purJourney(c), open = purOpened.has(c.id), out = c.stage === "cancelled", probs = c.problems || [];
    const steps = c.personal ? ["Ordered", "In transit", "Delivered"] : PUR_DOTS;
    const dots = steps.map((n, i) => `<span class="pur-dot${i < j.dots ? " on" : ""}" title="${n}"></span>`).join("");
    const q = purQty(c), name = purName(c);
    const meta = [purStore(c) ? purShop(c) : "", ...[purCost(c), relTime(c.orderedAt)].map(esc)].filter(Boolean).join(" · ");
    return `<div class="pur-item${open ? " open" : ""}">
      <div class="pur-row" data-pur-row="${esc(c.id)}" role="button" tabindex="0" aria-expanded="${open}">
        <div><div class="pur-dots">${dots}</div><div class="pur-stage${out ? " out" : ""}">${esc(j.label)}</div></div>
        <div class="pur-what">${c.image ? `<img class="pur-thumb" src="${esc(c.image)}" alt="" loading="lazy">` : `<span class="pur-thumb none"></span>`}<div class="pur-what-t">
          <div class="pur-name" title="${esc(c.title || "")}">${q && !name.startsWith("Order ") ? `${q} × ` : ""}${esc(name)}</div>
          <div class="pur-sub">${meta}</div></div></div>
        ${purProblem(c) ? `<span class="pur-warn" title="${esc(probs[0].text)}${probs.length > 1 ? ` (+${probs.length - 1} more)` : ""}">⚠</span>` : "<span></span>"}
        ${out ? "<span></span>" : purTickBox(j.recv, "Received")}
        ${out || c.personal ? "<span></span>" : purTickBox(j.sent, "Sent")}
      </div>
      ${open ? purPanel(c) : ""}
    </div>`;
  }
  function purPanel(c) {
    const p = c.inv, j = purJourney(c), n = j.counts, probs = c.problems || [], q = purQty(c);
    const dk = c.dest === "Prep" ? "prep" : c.dest === "Me" ? "home" : "unk";
    const editing = purNoteEdit === c.id;
    const note = editing
      ? `<div class="pur-note-edit"><textarea data-note-key="${esc(c.id)}" rows="3" placeholder="Card used, coupon, chased Amazon, refund pending…">${esc(purNoteDraft ?? c.userNote ?? "")}</textarea>
           <div class="row-flex" style="gap:6px;margin-top:5px"><button class="mini-btn ok" data-note-save="${esc(c.id)}">Save</button><button class="mini-btn" data-note-cancel>Cancel</button></div></div>`
      : c.userNote ? `<div class="pur-note" data-note-open="${esc(c.id)}" title="Click to edit">📝 ${esc(c.userNote)}</div>`
      : `<button class="pur-note-add" data-note-open="${esc(c.id)}">📝 Add note</button>`;
    const bar = !n ? "" : (dk === "home" ? [["Bought", p.qty], ["Sent", n.sent], ["At Amazon", n.atAmazon]]
      : [["Bought", p.qty], ["At prep", n.received], ["Prepped", n.prepped], ["Sent", n.sent], ["At Amazon", n.atAmazon]]).concat(n.live ? [["Live", n.live]] : [])
      .map(([k, v]) => `<div><b>${v ?? 0}</b><span>${k}</span></div>`).join("");
    const status = probs.some((x) => x.type === "nosku") ? ""   // its flag already says what to do
      : c.personal ? `${esc(c.note || "Not on your purchases sheet, so personal")}. Put it on Send to S2S or Send Home with a SKU and ASIN and it moves to stock by itself.`
      : purWaiting(c) ? (c.note ? esc(c.note) + ". " : "") + "No SKU yet. If it isn't on your purchase sheet after 2 days it counts as personal."
      : c.note ? esc(c.note) : "";
    const pending = c.pendingPayment && c.stage === "ordered";
    const details = [
      ["Item", `${esc(c.title || "")}${c.moreItems ? ` <span class="cell-sub">+${c.moreItems} more</span>` : ""}`],
      ["Order", c.link ? `<a class="link" href="${esc(c.link)}" target="_blank" rel="noopener">${esc(c.order)} ↗</a>` : c.order ? esc(c.order) : "Not known"],
      ["Store", c.supplierUrl ? purShop(c, "link")
        : `<span title="${c.storeFrom === "sheet" ? "Shop from your purchase sheet (Source URL)" : c.storeGuess ? "Guessed from a card payment of the same amount" : ""}">${esc(purStore(c))}</span>`],
      ["Ordered", `${shortDate(c.orderedAt)} · ${relTime(c.orderedAt)}`],
      c.eta && ["ordered", "shipped"].includes(c.stage) ? ["Expected", `${esc(c.eta)}${c.delayed ? ' <span class="down">delayed</span>' : ""}`] : c.delayed ? ["Expected", '<span class="down">delayed</span>'] : null,
      pending ? ["Payment", "Payment pending"] : null,
      ["Going to", `<span class="pur-dest d-${dk}">${{ prep: "🏭 PREP centre", home: "🏠 HOME", unk: "📍 Destination unknown" }[dk]}</span>`],
      p && p.unit != null && q ? ["Cost", `${q} × ${gbp(p.unit)} = ${gbp(p.unit * q)}`] : null,
      c.total != null ? ["Order total", curFmt(c.total, c.currency)] : null,
      purSku(c) ? ["SKU", purSku(c)] : null,
      p && p.asin ? ["ASIN", `<a class="link" href="https://www.amazon.co.uk/dp/${esc(p.asin)}" target="_blank" rel="noopener">${esc(p.asin)} ↗</a>`] : null,
      purPortal(c) ? ["Source2Store", `${purPortal(c)}${p && p.prepStatus && !c.portal ? `<div class="cell-sub" style="margin-top:3px">Last portal read: ${esc(p.prepStatus)}</div>` : ""}`] : null,
      j.shipments && j.shipments.length ? ["Shipments", j.shipments.map(esc).join(", ")] : null,
      (c.tracking || []).length ? ["Tracking", `<span class="mono" title="Carrier tracking numbers from the shop's emails">${c.tracking.map(esc).join(" · ")}</span>`] : null,
      c.payment ? ["Paid", `<span class="pur-paid">💳 ${gbp(c.payment.amount)} · ${esc(c.payment.source)} · ${esc(c.payment.date)}</span>`] : null,
      c.refund ? ["Refunded", `<span class="pur-paid">↩ ${gbp(c.refund.amount)} · ${esc(c.refund.source)} · ${esc(c.refund.date)}</span>`] : null,
    ].filter(Boolean).map(([k, v]) => `<dt>${k}</dt><dd>${v}</dd>`).join("");
    return `<div class="pur-panel">
      <div class="pur-panel-main">
        ${probs.map((x) => `<div class="pur-prob t-${x.type}">${{ cancelled: "❌", missing: "⚠️", stuck: "⏳", notinvenno: "❓", money: "💳", nosku: "🏷️" }[x.type] || "⚠️"} ${esc(x.text)}</div>`).join("")}
        ${status ? `<div class="pur-status">${status}</div>` : ""}
        ${c.done ? `${(c.doneProblems || []).map((x) => `<div class="pur-prob done">✓ ${esc(x.text)}</div>`).join("")}
          <div class="pur-done-line">✓ Done ${shortDate(c.done.at)}${probs.length ? " · new flag above" : ""} <button class="mini-btn" data-undone="${esc(c.id)}">Undo</button></div>`
          : probs.length ? `<button class="mini-btn ok pur-done-btn" data-done="${esc(c.id)}" title="You've actioned this: it leaves Problems and comes back only if something new happens">✓ Done</button>` : ""}
        ${purChase(c)}
        ${note}
      </div>
      <div class="pur-panel-side">
        ${bar ? `<div class="pur-bar">${bar}</div>` : ""}
        <dl class="pur-dl">${details}</dl>
      </div>
    </div>`;
  }
  // Where the stock list comes from: your own purchase sheets (Invenno until 10 Nov 2026). The page head says so;
  // a note only when the sheets couldn't be read and the saved copy is in use (that note is also in the errors)
  const purWhen = (s) => s ? `${shortDate(s)} ${s.replace("T", " ").slice(11, 16)}` : "";
  function purSourceNote(P) {
    const s = P.stockSource || {};
    if (s.source !== "sheets" || !s.note) return "";
    return `<div>Stock orders come from your Send to S2S and Send Home sheets (last read ${esc(purWhen(s.at))}). Prep stages come from the Source2Store portal${s.portal ? ` (read ${esc(purWhen(s.portal))})` : ""} plus Amazon shipments and FBA stock.</div>`;
  }
  views.purchases = () => {
    const P = D.purchases || {};
    const src = "your purchase sheets";
    const head = pageHead("Purchases", P.updated ? `Order emails + ${src} + prep centre · updated ${P.updated}${P.refreshing ? " · refreshing…" : ""}` : "Every order from ordered to Amazon",
      `<button class="btn" id="purRefresh">${icon("refresh")}Refresh</button>`);
    if (P.loading || P.configured === null) return head + `<div class="banner ok">${icon("refresh")}Reading your order emails and purchase sheets… (first run takes a couple of minutes)</div>`;
    if (!P.configured) return head + `<div class="banner">${icon("alert")}<span>Connect a Gmail app password to switch this on.</span></div>`;
    const S = P.summary || {}, cards = P.cards || [];
    const q = purQuery.trim().toLowerCase();
    const prepK = purStage.startsWith("prep:") ? purStage.slice(5) : null;
    const hay = (c) => [c.title, c.order, c.source, (c.inv || {}).sku, (c.inv || {}).asin, (c.portal || {}).sku].join(" ").toLowerCase();
    // a search looks through every order on the page, whatever the chips say
    const shown = cards.filter((c) => q ? hay(c).includes(q) : purInScope(c, purScope) && purInStage(c, purStage))
      .sort(prepK ? (a, b) => ((b.prep || {}).value || 0) - ((a.prep || {}).value || 0) : (a, b) => (b.orderedAt || "").localeCompare(a.orderedAt || ""));
    // personal orders never crowd the list: under All they fold into one line at the bottom
    const folded = !q && !prepK && purScope === "All" && purStage !== "done" ? shown.filter((c) => c.personal && !purProblem(c)) : [];
    const list = folded.length ? shown.filter((c) => !folded.includes(c)) : shown;
    const scopeN = (s) => cards.filter((c) => purInScope(c, s) && purInStage(c, prepK ? "open" : purStage)).length;
    const stageN = (s) => cards.filter((c) => purInScope(c, purScope) && purInStage(c, s)).length;
    const chip = (attr, id, name, n, on, cls = "") => `<button class="pur-chip${on ? " on" : ""}${cls}" data-pur-${attr}="${esc(id)}">${esc(name)}<b>${n}</b></button>`;
    const orph = ((P.prep || {}).orphans || []).filter((r) => (!prepK || r.cat === prepK) && (!q || [r.title, r.asin, r.action].join(" ").toLowerCase().includes(q)));
    const probN = stageN("problems");
    return `${head}
      ${(P.errors || []).map((e) => `<div class="banner">${icon("alert")}<span>${esc(e)}</span></div>`).join("")}
      ${prepBanners(P)}
      ${s2sGapBanner(P)}
      <div class="pur-tools${q ? " searching" : ""}">
        <input class="pur-search" id="purSearch" type="search" placeholder="Search item, store, order number, SKU or ASIN" value="${esc(purQuery)}">
        <div class="pur-chips">${PUR_SCOPES.map(([id, name]) => chip("scope", id, name, scopeN(id), id === purScope)).join("")}</div>
        <div class="pur-chips">
          ${chip("stage", "open", "Open", stageN("open"), purStage === "open")}
          ${chip("stage", "problems", "⚠ Problems", probN, purStage === "problems", probN ? " warn" : "")}
          ${PUR_STAGES.map(([id, name]) => [id, name, stageN(id)]).filter(([id, , n]) => n || id === purStage).map(([id, name, n]) => chip("stage", id, name, n, id === purStage)).join("")}
          ${chip("stage", "any", "All stages", stageN("any"), purStage === "any")}
          ${chip("stage", "done", "✓ Done", stageN("done"), purStage === "done")}
          ${prepK ? chip("stage", "open", "🏭 " + ((PREP_CATS.find((c) => c.k === prepK) || {}).label || prepK) + " ✕", shown.length, true) : ""}
        </div>
      </div>
      ${q ? `<div class="cell-sub pur-hint">${shown.length} found across every order on this page. Not here? <button class="pur-linkbtn" id="purOldFind">Search Older orders</button></div>`
        : purScope === "Personal" ? `<div class="cell-sub pur-hint">Not on your purchase sheet. Add one with a SKU and ASIN and it moves to stock by itself.</div>` : ""}
      <div class="card flush pur-table" id="purList">
        <div class="pur-thead"><div>Journey</div><div>Item</div><div></div><div class="c">Recv</div><div class="c">Sent</div></div>
        ${list.slice(0, purLimit).map(purRow).join("") || `<div class="empty">${q ? "No order on this page matches." : "Nothing here ✓"}</div>`}
        ${list.length > purLimit ? `<button class="pur-fold" id="purMore">Show ${Math.min(PUR_PAGE, list.length - purLimit)} more (${list.length - purLimit} left)</button>` : ""}
        ${folded.length ? `<button class="pur-fold" data-pur-scope="Personal">${folded.length} personal order${folded.length > 1 ? "s" : ""} not on your purchase sheet ›</button>` : ""}
      </div>
      ${prepStrip(P)}
      ${prepK ? orphanTable(orph, `Portal parcels with no matching order · ${esc((PREP_CATS.find((c) => c.k === prepK) || {}).label || "")}`)
        : orph.length ? `<details id="purOrph" class="card" style="margin-top:16px;padding:14px 16px" ${purOrphOpen ? "open" : ""}><summary class="card-title" style="cursor:pointer">🏭 ${orph.length} old Source2Store parcels with no matching order <span class="cell-sub">(click to see them)</span></summary>${orphanTable(orph, "Portal parcels with no matching order")}</details>` : ""}
      ${olderSection()}
      ${vatCard()}
      <div class="cell-sub pur-foot">
        <div>Last ${P.days || 30} days: ${gbp(S.spendGBP, 0)} spent · ${S.orders ?? "—"} orders · ${S.units ?? "—"} units · ${S.unitsReceived ?? 0} received at prep · ${S.unitsPrepped ?? 0} prepped · ${S.unitsSent ?? 0} sent to Amazon · ${S.missing ?? 0} with missing units · ${S.cancelled ?? 0} cancelled.</div>
        ${purSourceNote(P)}
        <div>Stuck limits: Amazon EU ${P.limits?.eu_delivery}d, UK ${P.limits?.uk_delivery}d to deliver · ${P.limits?.prep}d at prep · ${P.limits?.send_in}d to send in. Reading: ${(P.accounts || []).map(esc).join(", ")}.</div>
      </div>`;
  };
  // Older orders (user, 25 Oct 2026: "don't ever drop them off, keep them there"): every order that has left the 30-day
  // list, from the permanent store (purchases_history.json), loaded when the section is opened
  var purOld = { open: false, q: "", month: "", n: 100, data: null };
  const OLD_VAT = { received: ["Have it", "green"], "invoice in email": ["In the order email", "green"], "invoice link in email": ["Link in the order email", "green"],
    requested: ["Requested", "amber"], reminded: ["Reminder sent", "amber"], "no contact": ["No email address", "red"], missing: ["Missing", "red"],
    "bad address": ["Address doesn't take mail", "red"], replied: ["Shop replied", "amber"], "wrong account": ["Order's on another email", "red"],
    waiting: ["Queued", "blue"], "would send": ["Queued", "blue"], cancelled: ["Cancelled", "muted"] };
  function olderSection() {
    const d = purOld.data, q = purOld.q.toLowerCase();
    const all = (d && d.orders) || [];
    const months = [...new Set(all.map((c) => (c.orderedAt || "").slice(0, 7)).filter(Boolean))].sort().reverse();
    const rows = all.filter((c) => (!purOld.month || (c.orderedAt || "").startsWith(purOld.month))
      && (!q || [c.source, c.order, c.title, c.inbox, (c.orderedAt || "").slice(0, 10)].join(" ").toLowerCase().includes(q)));
    const total = rows.reduce((t, c) => t + (c.currency === "£" || !c.currency ? c.total || 0 : 0), 0);
    const vat = (c) => {
      if (/^amazon/i.test(c.source || "")) return '<span class="cell-sub">Amazon order page</span>';
      const v = c.vat; if (!v) return '<span class="cell-sub">—</span>';
      const [label, tint] = OLD_VAT[v.status] || [v.status, "muted"];
      const when = v.status === "requested" ? v.requestedAt : v.status === "reminded" ? v.remindedAt : null;
      return `<span class="chip tint-${tint}" title="${esc(v.contact || v.invoicePath || "")}">${esc(label)}${when ? " " + esc(new Date(when).toLocaleDateString("en-GB", { day: "numeric", month: "short" })) : ""}</span>`;
    };
    const day = (s) => s ? new Date(s.slice(0, 10) + "T12:00").toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "2-digit" }) : "—";
    return `<details class="card pur-older" id="purOlder" ${purOld.open ? "open" : ""} style="margin-top:16px;padding:14px 16px">
      <summary class="card-title" style="cursor:pointer">📚 Older orders${d ? ` · ${d.total}` : ""} <span class="cell-sub">kept for good: every order that has left the ${(D.purchases || {}).days || 30}-day list (click to open)</span></summary>
      ${!purOld.open ? "" : !d ? '<div class="cell-sub" style="padding:10px 0">Loading…</div>' : `
        <div class="row-flex" style="gap:8px;margin:12px 0;flex-wrap:wrap">
          <input class="pur-search" id="purOldSearch" placeholder="Shop, order #, product, date or inbox" value="${esc(purOld.q)}">
          <select class="pur-search pur-month" id="purOldMonth"><option value="">All months</option>${months.map((m) => `<option value="${m}" ${m === purOld.month ? "selected" : ""}>${new Date(m + "-15").toLocaleDateString("en-GB", { month: "long", year: "numeric" })} · ${all.filter((c) => (c.orderedAt || "").startsWith(m)).length}</option>`).join("")}</select>
          <span class="cell-sub">${rows.length} orders · ${gbp(total)}</span>
        </div>
        <div class="table-wrap"><table class="pur-old-table">
          <thead><tr><th>Date</th><th>Shop</th><th>Order</th><th>Item</th><th class="num">Qty</th><th class="num">Total</th><th>Stage</th><th>Inbox</th><th>VAT invoice</th></tr></thead>
          <tbody>${rows.slice(0, purOld.n).map((c) => `<tr>
            <td class="cell-sub">${day(c.orderedAt)}</td><td>${esc(c.source || "")}</td>
            <td class="mono cell-sub">${c.link ? `<a class="link" href="${esc(c.link)}" target="_blank" rel="noopener">${esc(c.order || "—")}</a>` : esc(c.order || "—")}</td>
            <td class="pur-old-item" title="${esc(c.title || "")}">${esc(c.title || "")}${c.moreItems ? ` <span class="cell-sub">+${c.moreItems} more</span>` : ""}</td>
            <td class="num">${c.qty || ""}</td><td class="num">${c.total != null ? esc(c.currency || "£") + Number(c.total).toFixed(2) : "—"}</td>
            <td><span class="chip tint-${c.stage === "cancelled" ? "muted" : ["live", "sent", "delivered", "prepped", "atprep"].includes(c.stage) ? "green" : "blue"}">${esc(c.stage || "")}</span></td>
            <td class="cell-sub">${esc((c.inbox || "").split("@")[0])}</td><td>${vat(c)}</td></tr>`).join("") || '<tr><td colspan="9" class="cell-sub" style="text-align:center;padding:20px">No orders here</td></tr>'}</tbody></table></div>
        ${rows.length > purOld.n ? `<div style="margin-top:10px"><button class="btn" id="purOldMore">Show ${Math.min(200, rows.length - purOld.n)} more (${rows.length - purOld.n} left)</button></div>` : ""}`}
    </details>`;
  }
  async function loadOlder() {
    try { purOld.data = await (await fetch("/api/purchases/older")).json(); } catch { purOld.data = { orders: [], total: 0 }; }
    if ((location.hash.slice(1) || "overview") === "purchases") render();
  }
  document.addEventListener("toggle", (e) => {
    if (e.target.id !== "purOlder") return;
    purOld.open = e.target.open;
    if (purOld.open) loadOlder();
  }, true);
  document.addEventListener("input", (e) => {
    if (e.target.id !== "purOldSearch") return;
    purOld.q = e.target.value; purOld.n = 100;
    const pos = e.target.selectionStart; render(); const s = $("#purOldSearch"); if (s) { s.focus(); s.setSelectionRange(pos, pos); }
  });
  document.addEventListener("change", (e) => { if (e.target.id === "purOldMonth") { purOld.month = e.target.value; purOld.n = 100; render(); } });
  document.addEventListener("click", (e) => { if (e.target.closest("#purOldMore")) { purOld.n += 200; render(); } });
  // VAT invoice chaser: UK supplier orders that charged VAT, and whether the VAT invoice has arrived
  D.vat = { loading: true };
  const VAT_TINT = { "needs ok": "amber", received: "green", "invoice link in email": "green", "invoice in email": "green", requested: "amber", reminded: "amber", missing: "red" };
  function vatCard() {
    const V = D.vat || {}, rows = V.orders || [];
    const fmtD = (d) => { try { return new Date(d.slice(0, 10) + "T12:00").toLocaleDateString("en-GB", { day: "numeric", month: "short" }); } catch { return esc(d); } };
    const chip = (s) => `<span class="chip ${VAT_TINT[s] ? "tint-" + VAT_TINT[s] : ""}" ${VAT_TINT[s] ? "" : 'style="background:var(--panel-2);color:var(--text-2)"'}>${s === "needs ok" ? "Personal or business?" : esc(s.charAt(0).toUpperCase() + s.slice(1))}</span>`;
    const ask = (o) => o.status === "needs ok" ? `<button class="btn" data-vat-ok="${esc(o.key)}">Business: chase it</button><button class="btn" data-vat-no="${esc(o.key)}">Personal: skip</button>` : "";
    const sub = V.loading ? "Loading…" : `${V.sending ? "Requests ON: emails sent from " + esc(V.sendFrom || "") : "Dry run: nothing is emailed yet (VAT_REQUESTS=off)"}${V.lastRun ? " · checked " + relTime(V.lastRun) : " · first check runs 8 minutes after the server starts"}`;
    return `<details id="purVat" class="card" style="margin-top:16px;padding:14px 16px" ${(purVatOpen === null ? rows.some((o) => o.status === "needs ok") : purVatOpen) ? "open" : ""}>
      <summary class="card-title" style="cursor:pointer">🧾 VAT invoices <span class="chip tint-${rows.some((o) => o.status === "missing") ? "red" : "green"}">${rows.filter((o) => !["received", "invoice link in email", "invoice in email"].includes(o.status)).length} open</span> <span class="cell-sub">${sub}</span></summary>
      ${(V.errors || []).slice(0, 3).map((e) => `<div class="cell-sub" style="color:var(--amber)">${esc(e)}</div>`).join("")}
      ${rows.length ? `<div class="list">${rows.map((o) => `<div class="list-item"><div class="list-body">
          <div class="list-title">${esc(o.supplier)} <span class="cell-sub">· order ${esc(o.order)}</span></div>
          <div class="list-meta">${fmtD(o.orderDate)} · VAT ${o.vat != null ? gbp(o.vat) : "—"} · ${esc(o.account)}${o.status === "would send" && o.wouldSend ? ` · would email ${esc(o.wouldSend.to)}` : ""}${o.status === "no contact" ? " · no contact address found" : ""}${o.businessMatch ? ` · business (on Purchases sheet: ${esc(o.businessMatch)})` : ""}${o.invoiceLink ? ` · “${esc(o.invoiceLink.text)}” in ${esc(o.invoiceLink.email)}` : ""}</div></div>
          <div class="row-flex" style="gap:8px">${chip(o.status)}${ask(o)}${o.invoicePath ? `<a class="link" href="/api/vat-invoices/file?path=${encodeURIComponent(o.invoicePath)}" target="_blank" rel="noopener">Open PDF ↗</a>` : ""}</div></div>`).join("")}</div>`
        : `<div class="cell-sub" style="padding:8px 0">${V.loading ? "" : "No UK supplier orders with VAT found in the last 45 days."}</div>`}
    </details>`;
  }
  async function loadVat() {
    try { D.vat = await getJSON("/api/vat-invoices"); } catch { return; }
    if ((location.hash.slice(1) || "overview") === "purchases" && !purNoteEdit) render();
  }
  loadVat();
  setInterval(loadVat, 10 * 60 * 1000);
  document.addEventListener("click", async (e) => {
    const b = e.target.closest("[data-vat-ok],[data-vat-no]");
    if (!b) return;
    b.disabled = true;
    try {
      D.vat = await (await fetch("/api/vat-invoices/approve", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ key: b.dataset.vatOk || b.dataset.vatNo, ok: !!b.dataset.vatOk }) })).json();
    } catch {}
    render();
  });
  async function loadPurchases(force) {
    let d;
    try { d = await getJSON("/api/purchases" + (force ? "?refresh=1" : "")); } catch { return; }
    D.purchases = d;
    const n = (d.cards || []).filter(purProblem).length;
    const nav = document.querySelector('.nav-item[href="#purchases"] .count');
    if (nav) { nav.textContent = n || ""; nav.style.display = n ? "" : "none"; nav.classList.toggle("hot", n > 0); }
    if ((location.hash.slice(1) || "overview") === "purchases" && !purNoteEdit) render();
    if (d.loading || d.refreshing || d.configured === null || (d.prep || {}).refreshing) setTimeout(loadPurchases, 15000);
  }
  document.addEventListener("toggle", (e) => {
    if (e.target.id === "purOrph") purOrphOpen = e.target.open;
    if (e.target.id === "purPrep") purPrepOpen = e.target.open;
    if (e.target.id === "purVat") purVatOpen = e.target.open;
    if (e.target.id === "s2sGap") s2sGapOpen = e.target.open;
  }, true);
  document.addEventListener("click", (e) => {
    const sc = e.target.closest("[data-pur-scope]");
    if (sc) { purScope = sc.dataset.purScope; store.set("cc-pur-scope", purScope); purQuery = ""; purLimit = PUR_PAGE; render(); return; }
    const st = e.target.closest("[data-pur-stage]");
    if (st) {
      const v = st.dataset.purStage;
      purStage = v === purStage && v.startsWith("prep:") ? "open" : v;
      if (!v.startsWith("prep:")) store.set("cc-pur-stage", purStage);
      purQuery = ""; purLimit = PUR_PAGE; render();
      if (v.startsWith("prep:")) { const l = $("#purList"); if (l) l.scrollIntoView({ block: "start", behavior: "smooth" }); }
      return;
    }
    const row = e.target.closest("[data-pur-row]");
    if (row) {
      if (e.target.closest("a")) return;   // the linked shop name opens the product page without opening the row
      const t = document.querySelector("[data-note-key]");   // an unsaved note survives opening another row
      if (t) purNoteDraft = t.value;
      const id = row.dataset.purRow;
      if (purOpened.has(id)) purOpened.delete(id); else purOpened.add(id);
      render();
      return;
    }
    if (e.target.closest("#purMore")) { purLimit += PUR_PAGE; render(); return; }
    if (e.target.closest("#purOldFind")) { purOld.q = purQuery.trim(); purOld.n = 100; purOld.open = true; render(); loadOlder(); const o = $("#purOlder"); if (o) o.scrollIntoView({ block: "start", behavior: "smooth" }); return; }
    const cp = e.target.closest("[data-copy]");
    if (cp) {
      navigator.clipboard?.writeText(cp.dataset.copy).then(() => { const t = cp.textContent; cp.textContent = "Copied ✓"; setTimeout(() => { cp.textContent = t; }, 1200); }).catch(() => {});
      return;
    }
    const dn = e.target.closest("[data-done],[data-undone]");
    if (dn) {
      const key = dn.dataset.done || dn.dataset.undone;
      dn.disabled = true;
      fetch("/api/purchases/done", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ key, done: !!dn.dataset.done }) })
        .then((r) => r.json()).then((res) => {
          if (res.ok && res.card) {
            const cards = D.purchases.cards || [], i = cards.findIndex((x) => x.id === key);
            if (i >= 0) cards[i] = res.card;
            const n = cards.filter(purProblem).length, nav = document.querySelector('.nav-item[href="#purchases"] .count');
            if (nav) { nav.textContent = n || ""; nav.style.display = n ? "" : "none"; nav.classList.toggle("hot", n > 0); }
          }
          render();
        }).catch(() => { dn.disabled = false; });
      return;
    }
    const rc = e.target.closest("#prepRecheck");
    if (rc) { rc.textContent = "Checking… (about a minute)"; rc.disabled = true; fetch("/api/purchases?prep=1"); setTimeout(() => loadPurchases(), 90000); return; }
    const no = e.target.closest("[data-note-open]");
    if (no) { purNoteEdit = no.dataset.noteOpen; purNoteDraft = null; render(); setTimeout(() => { const t = document.querySelector(`[data-note-key="${CSS.escape(purNoteEdit)}"]`); if (t) { t.focus(); t.setSelectionRange(t.value.length, t.value.length); } }, 30); return; }
    if (e.target.closest("[data-note-cancel]")) { purNoteEdit = purNoteDraft = null; render(); return; }
    const ns = e.target.closest("[data-note-save]");
    if (ns) {
      const key = ns.dataset.noteSave, text = document.querySelector(`[data-note-key="${CSS.escape(key)}"]`).value;
      const c = (D.purchases.cards || []).find((x) => x.id === key); if (c) c.userNote = text.trim();
      purNoteEdit = purNoteDraft = null; render();
      fetch("/api/purchases/note", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ key, text }) });
      return;
    }
    if (e.target.closest("#purRefresh")) { fetch("/api/purchases?refresh=1"); setTimeout(() => loadPurchases(), 60000); const b = e.target.closest("#purRefresh"); b.textContent = "Refreshing… (~1 min)"; }
  });
  document.addEventListener("keydown", (e) => {   // a row opens with the keyboard too
    if ((e.key === "Enter" || e.key === " ") && e.target.matches && e.target.matches("[data-pur-row]")) { e.preventDefault(); e.target.click(); }
  });
  document.addEventListener("input", (e) => {
    if (e.target.id === "purSearch") { purQuery = e.target.value; purLimit = PUR_PAGE; const pos = e.target.selectionStart; render(); const s = $("#purSearch"); if (s) { s.focus(); s.setSelectionRange(pos, pos); } }
  });
  loadPurchases();
  setInterval(loadPurchases, 5 * 60 * 1000);

  // ---------- Money: business spending (CSV exports + bank feeds), questions, matching ----------
  D.money = { loading: true };
  let bankMsg = null, bankQuery = "", moneyCat = "All", moneyMonth = "90", moneyQOpen = false;
  try { moneyQOpen = localStorage.getItem("cc-money-q") === "1"; } catch {}
  const gbp2 = (n) => (n < 0 ? "−" : "") + "£" + Math.abs(n).toLocaleString("en-GB", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const monthName = (m, long) => new Date(m + "-01T12:00").toLocaleDateString("en-GB", long ? { month: "long", year: "numeric" } : { month: "short" });
  const sumAbs = (L) => L.reduce((a, t) => a + Math.abs(t.amount), 0);
  // Fixed series order; colours checked with the dataviz palette validator against the dark panel (#11131c)
  const MONEY_SERIES = [
    { key: "Stock", color: "#3987e5" },
    { key: "Overheads", color: "#d95926" },
    { key: "Unsorted", color: "#199e70" },
  ];
  const moneySeries = (t) => (t.cat === "Stock" ? "Stock" : t.cat ? "Overheads" : "Unsorted");

  // Stacked monthly spend: one column per month, Stock at the base; click a column to filter the page to that month
  function moneyMonthSvg(months, w) {
    const h = 200, pad = { t: 24, b: 26 };
    const max = Math.max(1, ...months.map((x) => x.total)) * 1.06;
    const slot = w / months.length, bw = Math.min(64, slot * 0.46);
    const muted = css("--muted"), text2 = css("--text-2");
    const px = (v) => (v / max) * (h - pad.t - pad.b);
    const topRound = (x, y, wd, ht, r) => (ht <= r ? `M${x},${y + ht}V${y}H${x + wd}V${y + ht}Z`
      : `M${x},${y + ht}V${y + r}Q${x},${y} ${x + r},${y}H${x + wd - r}Q${x + wd},${y} ${x + wd},${y + r}V${y + ht}Z`);
    let g = "";
    months.forEach((x, i) => {
      const cx = slot * (i + 0.5), left = cx - bw / 2, dim = moneyMonth !== "90" && moneyMonth !== x.m;
      const label = monthName(x.m) + (x.partial ? "*" : "");
      g += `<rect x="${slot * i}" y="0" width="${slot}" height="${h}" fill="transparent" style="cursor:pointer" data-money-month="${x.m}" data-tip="${esc(`${monthName(x.m, true)}${x.partial ? ` (${x.partial})` : ""} · ${gbp(x.total, 0)} spent · click to show this month`)}"/>`;
      let base = h - pad.b;
      const shown = MONEY_SERIES.filter((s) => x[s.key] > 0);
      shown.forEach((s, si) => {
        const full = px(x[s.key]), gap = si ? 2 : 0, ht = Math.max(1, full - gap), y = base - full;
        const d = si === shown.length - 1 ? topRound(left, y, bw, ht, 4) : `M${left},${y + ht}V${y}H${left + bw}V${y + ht}Z`;
        g += `<path d="${d}" fill="${s.color}" opacity="${dim ? 0.3 : 1}" style="cursor:pointer" data-money-month="${x.m}" data-tip="${esc(`${monthName(x.m, true)} · ${s.key} ${gbp(x[s.key], 0)}`)}"/>`;
        base = y;
      });
      g += `<text x="${cx}" y="${h - pad.b - px(x.total) - 7}" fill="${dim ? muted : text2}" font-size="11.5" font-family="var(--mono)" text-anchor="middle">${gbp(x.total / 1000, 1).replace(/\.0$/, "")}k</text>`;
      g += `<text x="${cx}" y="${h - 7}" fill="${moneyMonth === x.m ? text2 : muted}" font-size="11.5" text-anchor="middle">${label}</text>`;
    });
    return `<svg viewBox="0 0 ${w} ${h}" style="width:${w}px;height:${h}px">${g}</svg>`;
  }

  // ---------- Cash position (top of Money) · PC only (30 Oct 2026). Data: /api/cash (cash.py) ----------
  D.cash = { loading: true };
  let cashAllProducts = false, cashEdit = "";
  const money2 = (n) => n == null ? "—" : (n < 0 ? "−" : "") + gbp(Math.abs(n));
  const dShort = (iso) => iso ? new Date(iso.slice(0, 10) + "T12:00").toLocaleDateString("en-GB", { day: "numeric", month: "short" }) : "";
  function cashSection() {
    const C = D.cash || {};
    const head = `<div class="eyebrow" style="color:var(--accent);margin:4px 0 10px">Cash position</div>`;
    if (C.webBlocked) return "";
    if (C.loading) return `${head}<div class="banner ok" style="margin-bottom:16px">${icon("refresh")}Working out your cash position…</div>`;
    if (C.error) return `${head}<div class="banner" style="margin-bottom:16px">${icon("alert")}<span>Cash position: ${esc(C.error)}</span></div>`;
    const st = C.stock || { totals: {}, products: [], noCost: {} }, t = st.totals, A = C.amazon || {};
    const cardRow = (c) => c.connected ? `<tr>
        <td><div class="cell-main">${esc(c.name)}</div>${c.limit ? `<div class="cell-sub">limit ${gbp(c.limit, 0)}${c.overLimit ? ` · <span class="down">${gbp(c.overLimit)} over</span>` : ""}</div>` : ""}</td>
        <td class="num"><b>${gbp(c.balance)}</b><div class="cell-sub">${c.balanceHow === "estimate" ? "estimate" : "live"}</div></td>
        <td class="num">${c.statement != null ? gbp(c.statement) + `<div class="cell-sub">${c.editable ? `typed ${esc(dShort(c.typedAt))}` : `to ${esc(dShort(c.statementTo))}`}</div>` : `<span class="cell-sub">not in the feed</span>`}${c.editable ? `<div><button class="mini-btn" data-cash-edit="amex">${c.statement != null ? "Change" : "Type in"}</button></div>` : ""}</td>
        <td class="num">${c.due ? esc(dShort(c.due)) + `<div class="cell-sub">${esc(dueText(c.due))}</div>` : `<span class="cell-sub">not in the feed</span>`}</td>
        <td class="num">${c.stillDue != null ? `<b>${gbp(c.stillDue)}</b><div class="cell-sub">${gbp(c.repaidSince)} paid since</div>` : "—"}</td>
        <td class="num">${c.dd != null ? gbp(c.dd) + `<div class="cell-sub">${esc(dShort(c.ddDate))}</div>` : `<span class="cell-sub">none</span>`}</td>
        <td>${esc(c.ddFrom || "—")}${c.lastPaid ? `<div class="cell-sub">last paid ${gbp(c.lastPaid.amount, 0)} on ${esc(dShort(c.lastPaid.date))}</div>` : ""}</td>
      </tr>${c.editable && cashEdit === "amex" ? `<tr><td colspan="7"><div class="stake-add">Amex statement <input id="cashAmexSt" type="number" step="0.01" min="0" placeholder="£ statement balance" value="${c.statement ?? ""}">
        due <input id="cashAmexDue" type="date" value="${esc(c.due || "")}"><button class="mini-btn ok" id="cashAmexSave">Save</button><button class="mini-btn" data-cash-edit="">Cancel</button></div></td></tr>` : ""}` : `<tr><td><div class="cell-main">${esc(c.name)}</div></td><td colspan="6" class="cell-sub">${esc(c.note || "not connected")}</td></tr>`;
    const P = C.profit || [];
    const pl = (label, k, sign, note) => `<tr><td>${label}${note ? `<div class="cell-sub">${note}</div>` : ""}</td>${P.map((p) => `<td class="num">${p.missing ? "—" : (sign && p[k] ? "−" : "") + gbp(p[k], Math.abs(p[k] || 0) < 10 ? 2 : 0)}</td>`).join("")}</tr>`;
    const prods = cashAllProducts ? st.products : st.products.slice(0, 25);
    const feeTypes = [...new Set(P.flatMap((p) => p.otherFeeTypes || []))].map((x) => x.replace(/^FBA/, "").replace(/([a-z])([A-Z])/g, "$1 $2").toLowerCase());
    return `${head}
      <div class="grid cash-grid">
        <div class="span-3">${kpi({ label: "Net position", value: money2(C.net), foot: "cash + stock + Amazon + refunds − cards", ic: "pound", tint: C.net < 0 ? "red" : "green" })}</div>
        <div class="span-3">${kpi({ label: "Owed on cards", value: gbp(C.oweCards, 0), foot: "Amex (live) + Capital on Tap (estimate)", ic: "cart", tint: "red" })}</div>
        <div class="span-3">${kpi({ label: "Stock at cost", value: gbp(t.total, 0), foot: `${gbp(t.amazon, 0)} at Amazon · ${gbp((t.inbound || 0) + (t.prep || 0) + (t.transit || 0), 0)} on the way`, ic: "box", tint: "accent" })}</div>
        <div class="span-3">${kpi({ label: "Amazon owes + refunds", value: gbp((A.owes || 0) + (C.refundsTotal || 0), 0), foot: `${gbp(A.owes, 0)} next payout · ${gbp(C.refundsTotal, 0)} refunds due`, ic: "refresh", tint: "blue" })}</div>
        <div class="span-12 cell-sub" style="margin-top:-6px">${esc(C.netNote || "")} Updated ${esc(C.updated || "")}.${(C.leftOut || []).map((x) => ` Left out of stock: ${esc(x.note)}`).join("")}${(C.errors || []).length ? ` <span class="down">Problems: ${C.errors.map(esc).join(" · ")}</span>` : ""}</div>

        <div class="card span-12 flush">
          <div class="card-head" style="padding:16px 18px 0"><div><div class="card-title">What you owe, per card</div><div class="card-sub">Amex from the bank feed · Capital on Tap from its statement and Direct Debit emails plus your Capital on Tap export</div></div></div>
          <div class="table-wrap"><table><thead><tr><th>Card</th><th class="num">Balance</th><th class="num">Statement</th><th class="num">Due</th><th class="num">Still due</th><th class="num">Direct Debit</th><th>Paid from</th></tr></thead>
            <tbody>${(C.cards || []).map(cardRow).join("")}</tbody></table></div>
          <div class="card-sub" style="padding:0 18px 14px">${(C.cards || []).map((c) => c.note ? `<div>${esc(c.name)}: ${esc(c.note)}</div>` : "").join("")}</div>
        </div>

        <div class="card span-4">
          <div class="card-head"><div><div class="card-title">Bank cash</div><div class="card-sub">${gbp(C.cashTotal)} counted</div></div></div>
          <div class="list">${(C.cash || []).map((b) => `<div class="list-item"><span class="kpi-icon tint-${b.notConnected ? "amber" : "green"}">${icon("pound")}</span>
            <div class="list-body"><div class="list-title">${esc(b.name)}</div><div class="list-meta">${b.notConnected ? esc(b.note) : esc(b.currency || "")}</div></div>
            <div class="list-right"><b>${b.notConnected ? "not counted" : b.currency === "GBP" ? gbp(b.balance) : `${esc(b.currency)} ${Number(b.balance || 0).toFixed(2)}`}</b>${b.typed ? `<div><button class="mini-btn" data-cash-edit="metro">${b.balance != null ? "Update" : "Type in"}</button></div>` : ""}</div></div>
            ${b.typed && cashEdit === "metro" ? `<div class="stake-add">Metro balance today <input id="cashMetro" type="number" step="0.01" placeholder="£" value="${b.balance ?? ""}"><button class="mini-btn ok" id="cashMetroSave">Save</button><button class="mini-btn" data-cash-edit="">Cancel</button></div>` : ""}`).join("")}</div>
        </div>

        <div class="card span-4">
          <div class="card-head"><div><div class="card-title">Stock at cost</div><div class="card-sub">at what you paid · ${gbp(t.total, 0)}</div></div></div>
          <div class="list">
            ${[["Live at Amazon", t.amazon, "FBA stock (SP-API) × your unit cost"], ["Inbound to Amazon", t.inbound, "on shipments to Amazon"], ["At prep or with you", t.prep, "delivered, not sent to Amazon yet (Purchases)"], ["Ordered or on the way", t.transit, "ordered or shipped, not delivered yet (Purchases)"]].map(([l, v, n]) =>
              `<div class="list-item"><div class="list-body"><div class="list-title">${l}</div><div class="list-meta">${n}</div></div><div class="list-right"><b>${gbp(v, 0)}</b></div></div>`).join("")}
          </div>
          ${st.noCost && st.noCost.units ? `<div class="cell-sub" style="margin-top:8px">${st.noCost.units} units on ${st.noCost.skus} SKUs have no cost on file, so they aren't counted.</div>` : ""}
        </div>

        <div class="card span-4">
          <div class="card-head"><div><div class="card-title">What Amazon owes</div><div class="card-sub">settlements from Amazon's finance feed${A.at ? " · checked " + esc(A.at.slice(11)) : ""}</div></div></div>
          <div class="list">
            ${(A.open || []).map((g) => `<div class="list-item"><span class="kpi-icon tint-blue">${icon("clock")}</span><div class="list-body"><div class="list-title">Next payout (building up)</div><div class="list-meta">since ${esc(dShort(g.start))} · paid to the account ending ${esc(g.account || "749")}</div></div><div class="list-right"><b>${gbp(g.amount)}</b></div></div>`).join("") || `<div class="empty">No open settlement</div>`}
            ${(A.recent || []).map((g) => `<div class="list-item"><span class="kpi-icon tint-green">${icon("pound")}</span><div class="list-body"><div class="list-title">Paid ${esc(dShort(g.paid))}</div><div class="list-meta">${esc(dShort(g.start))} to ${esc(dShort(g.end))} · to the account ending ${esc(g.account || "")} (Metro)</div></div><div class="list-right">${gbp(g.amount)}</div></div>`).join("")}
          </div>
        </div>

        <div class="card span-12 flush">
          <div class="card-head" style="padding:16px 18px 0"><div><div class="card-title">True profit</div><div class="card-sub">Profit from SellerFuse (Invenno up to Oct 2026) minus the costs it doesn't see · figures saved ${esc((P[0] || {}).invennoAt || "—")}${P.some((p) => p.backfillPending && p.profitSource === "sellerfuse") ? " · SellerFuse is still loading your back data, so this month may be low for now" : ""}</div></div></div>
          <div class="table-wrap"><table><thead><tr><th></th>${P.map((p) => `<th class="num">${esc(p.label)}<div class="cell-sub">${esc(monthName(p.month, true))}</div></th>`).join("")}</tr></thead><tbody>
            ${pl("Sales", "sales")}
            ${pl("Amazon fees, VAT and returns", "amazonFeesVat", true, "estimate: sales − cost of goods − the profit below")}
            ${pl("Cost of goods", "cogs", true, "the cost in each SKU")}
            ${pl("<b>Profit</b>", "invennoProfit", false, P.map((p) => `${monthName(p.month, true)}: ${p.profitSource === "sellerfuse" ? "SellerFuse" : "Invenno"}`).join(" · "))}
            ${pl("Prep", "prep", true, "prep invoices paid that month (bank feed and exports)")}
            ${pl("Capital on Tap interest", "interest", true, "from the statement that closed that month")}
            ${pl("Storage fees", "storage", true, "Amazon's finance feed, in the month Amazon charged it")}
            ${pl("Other Amazon fees", "otherFees", true, esc(feeTypes.join(", ") || "inbound transport, removals, subscription"))}
            <tr class="tot"><td><b>True profit</b></td>${P.map((p) => `<td class="num ${p.trueProfit < 0 ? "down" : "up"}"><b>${p.missing ? "—" : gbp(p.trueProfit, 0)}</b></td>`).join("")}</tr>
          </tbody></table></div>
          <div class="card-sub" style="padding:0 18px 14px">Estimated parts: the fee line is worked out, not read; storage and other fees count in the month Amazon charges them (a month's storage arrives the next month), and SellerFuse may already count some of them, so check before relying on the bottom line. Amex has no interest line (it's a charge card).${P.some((p) => p.missing) ? " " + esc(P.find((p) => p.missing).missing) : ""}</div>
        </div>

        <div class="card span-12 flush">
          <div class="card-head" style="padding:16px 18px 0"><div><div class="card-title">Cash tied up per product</div><div class="card-sub">${st.products.length} products · at Amazon, inbound, at prep and on the way · at what you paid</div></div></div>
          <div class="table-wrap"><table><thead><tr><th>Product</th><th class="num">At Amazon</th><th class="num">Inbound</th><th class="num">Prep / you</th><th class="num">On the way</th><th class="num">Total</th></tr></thead><tbody>
            ${prods.map((p) => `<tr><td><div class="cell-main" style="max-width:420px;overflow:hidden;text-overflow:ellipsis">${esc(p.title || p.asin || "")}</div><div class="cell-sub">${esc(p.asin || "")}</div></td>
              <td class="num">${p.amazon ? gbp(p.amazon, 0) + `<div class="cell-sub">${p.unitsAmazon} units</div>` : "—"}</td><td class="num">${p.inbound ? gbp(p.inbound, 0) : "—"}</td>
              <td class="num">${p.prep ? gbp(p.prep, 0) : "—"}</td><td class="num">${p.transit ? gbp(p.transit, 0) : "—"}</td><td class="num"><b>${gbp(p.total, 0)}</b></td></tr>`).join("")}
          </tbody></table></div>
          ${st.products.length > 25 ? `<div style="padding:0 18px 14px"><button class="btn" id="cashAllProducts">${cashAllProducts ? "Show the top 25" : `Show all ${st.products.length}`}</button></div>` : ""}
        </div>
      </div>
      <div class="eyebrow" style="color:var(--accent);margin:22px 0 10px">Spending</div>`;
  }
  async function loadCash(force) {
    try { D.cash = await getJSON("/api/cash" + (force ? "?refresh=1" : "")); } catch { return; }
    if ((location.hash.slice(1).split("?")[0] || "overview") === "money") render();
  }
  const saveTyped = async (body) => {
    const r = await fetch("/api/cash/typed", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }).then((x) => x.json());
    if (!r.ok) { alert(r.error || "Couldn't save it"); return; }
    cashEdit = ""; loadCash(true); loadStake(true);
  };
  document.addEventListener("click", (e) => {
    const ed = e.target.closest("[data-cash-edit]");
    if (ed) { cashEdit = ed.dataset.cashEdit; render(); return; }
    if (e.target.closest("#cashMetroSave")) { saveTyped({ metro: $("#cashMetro").value }); return; }
    if (e.target.closest("#cashAmexSave")) { saveTyped({ amex: { statement: $("#cashAmexSt").value, due: $("#cashAmexDue").value } }); return; }
    if (e.target.closest("#cashAllProducts")) { cashAllProducts = !cashAllProducts; render(); }
    if (e.target.closest("#moneyRefresh")) loadCash(true);
  });
  setTimeout(loadCash, 2500);
  setInterval(loadCash, 10 * 60 * 1000);

  views.money = () => {
    const M = D.money || {};
    const T = M.transactions || [], Q = M.questions || [], cats = M.categories || [];
    const months = [...new Set(T.map((t) => t.date.slice(0, 7)))].sort();
    if (moneyMonth !== "90" && !months.includes(moneyMonth)) moneyMonth = "90";
    const period = moneyMonth === "90" ? "Last 90 days" : monthName(moneyMonth, true);
    const accounts = [...new Set(T.map((t) => (t.card || t.source || "").split(" ··")[0].split(" · ")[0]))].filter(Boolean).sort();
    const head = pageHead("Money", `Business spending · ${period}${accounts.length ? " · " + accounts.join(", ") : ""}`,
      `<a class="btn" href="/api/bank/connect">${icon("plus")}Connect bank</a><button class="btn" id="moneyRefresh">${icon("refresh")}Refresh</button>`);
    if (M.loading) return head + cashSection() + `<div class="banner ok">${icon("refresh")}Loading…</div>`;

    const TP = T.filter((t) => moneyMonth === "90" || t.date.startsWith(moneyMonth));
    // Transfers (card repayments, moving money between your own accounts, bounced direct debits) aren't spending or income
    const out = TP.filter((t) => t.amount < 0 && !["Transfers", "Director's loan", "Tax (VAT / HMRC)"].includes(t.cat));
    const stockOut = out.filter((t) => t.cat === "Stock");
    const payouts = TP.filter((t) => t.amount > 0 && t.cat === "Amazon payouts");
    const refunds = TP.filter((t) => t.amount > 0 && t.cat === "Refunds");
    const otherIn = TP.filter((t) => t.amount > 0 && !["Transfers", "Director's loan", "Tax (VAT / HMRC)", "Amazon payouts", "Refunds"].includes(t.cat));
    const spend = {};
    out.forEach((t) => { const k = t.cat || "Unsorted"; spend[k] = (spend[k] || 0) + Math.abs(t.amount); });
    const spendRows = Object.entries(spend).sort((a, b) => b[1] - a[1]), maxSpend = Math.max(1, ...Object.values(spend));
    const firstDay = T.reduce((a, t) => (t.date < a ? t.date : a), "9999");
    const thisMonth = new Date().toISOString().slice(0, 7);
    const monthRows = months.map((m) => {
      const row = { m, total: 0, Stock: 0, Overheads: 0, Unsorted: 0 };
      T.filter((t) => t.date.startsWith(m) && t.amount < 0 && !["Transfers", "Director's loan", "Tax (VAT / HMRC)"].includes(t.cat)).forEach((t) => { row[moneySeries(t)] += Math.abs(t.amount); row.total += Math.abs(t.amount); });
      row.partial = m === firstDay.slice(0, 7) && firstDay.slice(8) !== "01" ? `from ${+firstDay.slice(8)} ${monthName(m)}` : m === thisMonth ? "so far" : "";
      return row;
    });
    const unsorted = T.filter((t) => !t.cat);
    const q = bankQuery.toLowerCase();
    const shown = TP.filter((t) => (moneyCat === "All" || (moneyCat === "Unsorted" ? !t.cat : t.cat === moneyCat)) &&
      (!q || [t.name, t.description, t.merchant, t.card, t.source, t.order].join(" ").toLowerCase().includes(q)));
    const catOpts = (sel) => `<option value="">Choose…</option>` + cats.map((c) => `<option ${c === sel ? "selected" : ""}>${esc(c)}</option>`).join("");

    return `${head}
      ${bankMsg ? `<div class="banner ${/fail|cancel/i.test(bankMsg) ? "" : "ok"}">${icon("shield")}<span>${esc(bankMsg)}</span></div>` : ""}
      ${!(M.files || []).length && !(M.connections || []).length ? `<div class="banner">${icon("alert")}<span>Drop your card/bank CSV exports into <code>Documents\\command-centre\\bank_exports</code>.</span></div>` : ""}
      ${cashSection()}
      <div class="grid">
        <div class="span-12 money-filters"><div class="seg">${["90", ...months.slice().reverse()].map((m) => `<button class="${m === moneyMonth ? "on" : ""}" data-money-month="${m}">${m === "90" ? "Last 90 days" : monthName(m, true).replace(/ 20\d\d$/, "")}</button>`).join("")}</div></div>

        <div class="span-3">${kpi({ label: "Spent", value: gbp(sumAbs(out), 0), foot: `${out.length} payments · card repayments & transfers left out`, ic: "cart", tint: "accent" })}</div>
        <div class="span-3">${kpi({ label: "Stock", value: gbp(sumAbs(stockOut), 0), foot: `${stockOut.filter((t) => t.order).length} of ${stockOut.length} matched to orders`, ic: "box", tint: "green" })}</div>
        <div class="span-3">${kpi({ label: "Amazon payouts", value: gbp(sumAbs(payouts), 0), foot: `${payouts.length} payout${payouts.length === 1 ? "" : "s"} from Amazon`, ic: "pound", tint: "blue" })}</div>
        <div class="span-3">${kpi({ label: "Refunds", value: gbp(sumAbs(refunds), 0), foot: `${refunds.length} refund${refunds.length === 1 ? "" : "s"}${otherIn.length ? ` · ${gbp(sumAbs(otherIn), 0)} other money in` : ""}`, ic: "refresh", tint: "amber" })}</div>

        <div class="card span-7">
          <div class="card-head"><div><div class="card-title">Spend by month</div><div class="card-sub">Card repayments & transfers left out${monthRows.some((r) => r.partial) ? " · * part month" : ""}</div></div>
            <div class="money-legend">${MONEY_SERIES.map((s) => `<span><i style="background:${s.color}"></i>${s.key}</span>`).join("")}</div></div>
          ${monthRows.length ? deferred((w) => moneyMonthSvg(monthRows, w)) : `<div class="empty">No payments yet</div>`}
        </div>
        <div class="card span-5">
          <div class="card-head"><div><div class="card-title">Where the money went</div><div class="card-sub">${esc(period)}, by category · click to filter</div></div></div>
          <div class="money-bars">${spendRows.map(([k, v]) => `<button class="money-bar ${moneyCat === k ? "on" : ""}" data-money-cat="${esc(k)}">
            <span class="mb-label">${esc(k)}</span><span class="mb-track"><i style="width:${Math.max(2, v / maxSpend * 100)}%"></i></span><b>${gbp(v, 0)}</b></button>`).join("") || `<div class="empty">Nothing spent</div>`}</div>
        </div>

        ${Q.length ? `<div class="card span-12">
          <div class="card-head money-q-head">
            <button class="money-q-toggle" id="moneyQToggle" aria-expanded="${moneyQOpen}"><span class="kpi-icon tint-amber">${icon("alert")}</span>
              <div><div class="card-title">${Q.length} to sort · best guesses ready</div><div class="card-sub">${unsorted.length} payments, ${gbp(sumAbs(unsorted), 0)} · check each guess, change it if it's wrong, then ✓. I remember each merchant.</div></div>
              <span class="money-chev">${moneyQOpen ? "▴" : "▾"}</span></button>
            <button class="btn" id="moneyConfirmAll">✓ Confirm all ${Q.length}</button>
          </div>
          ${moneyQOpen ? `<div class="list">${Q.map((x) => `<div class="list-item money-q">
            <div class="list-body"><div class="list-title" title="${esc(x.merchant || x.description)}">${esc(x.name || x.merchant || x.description)} <span class="cell-sub">· ${esc(x.date)} · ${esc(x.card || x.source)}${x.count > 1 ? ` · ${x.count} payments` : ""}</span></div>
              <div class="list-meta">My guess: <b>${esc(x.guess || "?")}</b>${x.guessWhy ? ` · ${esc(x.guessWhy)}` : ""}</div></div>
            <div class="list-right money-q-right"><b class="${x.amount < 0 ? "down" : "up"}">${gbp2(x.amount)}</b>
              <div class="money-q-act"><select class="money-sel" data-q-id="${esc(x.id)}" data-q-mk="${esc(x.merchantKey)}" data-q-guess="1">${catOpts(x.guess || "")}</select>
              <button class="btn money-ok" data-q-ok="${esc(x.id)}" title="Confirm">✓</button></div></div>
          </div>`).join("")}</div>` : ""}
        </div>` : ""}

        ${stockReportCard(M.stockReport)}

        <div class="card span-12">
          <div class="card-head"><div><div class="card-title">Purchases ↔ payments</div><div class="card-sub">From the Purchases tracker</div></div><a class="link" href="#purchases">Open Purchases</a></div>
          ${(() => {
            const C = (D.purchases && D.purchases.cards) || [];
            const flags = C.filter((c) => (c.problems || []).some((p) => p.type === "money"));
            return flags.length ? `<div class="list">${flags.slice(0, 8).map((c) => `<div class="list-item"><span class="kpi-icon tint-red">${icon("pound")}</span>
              <div class="list-body"><div class="list-title">${esc(purStore(c))} · ${c.qty}× ${esc((c.title || "").slice(0, 60))}</div><div class="list-meta">${c.problems.filter((p) => p.type === "money").map((p) => esc(p.text)).join(" · ")}</div></div>
              <div class="list-right cell-sub">${c.total != null ? (c.currency === "€" ? "€" + c.total : gbp(c.total)) : ""}</div></div>`).join("")}</div>` : `<div class="empty">No payment problems spotted ✓</div>`;
          })()}
        </div>

        <div class="card span-12 flush">
          <div class="card-head" style="padding:16px 18px 0;flex-wrap:wrap;gap:10px"><div><div class="card-title">Transactions</div><div class="card-sub">${shown.length} of ${TP.length} · ${esc(period)}${moneyCat !== "All" ? ` · ${esc(moneyCat)} <a class="link" href="#" data-money-cat="All">show all</a>` : ""}</div></div>
            <input class="pur-search" id="bankSearch" placeholder="Search merchant, card or order" value="${esc(bankQuery)}"></div>
          <div class="table-wrap"><table><thead><tr><th>Date</th><th>Merchant</th><th>Card</th><th>Category</th><th>Matched order</th><th class="num">Amount</th></tr></thead><tbody>
            ${shown.slice(0, 400).map((t) => `<tr><td class="mono">${esc(t.date)}</td>
              <td><div class="cell-main" title="${esc(t.merchant || t.description)}">${esc(t.name || t.merchant || t.description)}</div>${t.origCurrency && t.origCurrency !== "GBP" ? `<div class="cell-sub">${esc(Math.abs(t.origAmount).toFixed(2))} ${esc(t.origCurrency)}</div>` : ""}</td>
              <td class="cell-sub">${esc(t.card || t.source)}</td>
              <td><select class="money-sel sm" data-q-id="${esc(t.id)}" data-q-mk="${esc(t.merchantKey)}">${catOpts(t.cat || "")}</select>${t.catHow === "rule" ? `<div class="cell-sub">auto</div>` : t.catHow ? `<div class="cell-sub">${t.catHow === "you" ? "your answer" : t.catHow === "learned" ? "learned" : "matched"}</div>` : t.guess ? `<div class="cell-sub">guess: ${esc(t.guess)}</div>` : ""}</td>
              <td class="cell-sub" style="max-width:280px">${esc(t.order || t.note || "")}</td>
              <td class="num ${t.amount < 0 ? "down" : "up"}">${gbp2(t.amount)}</td></tr>`).join("") || `<tr><td colspan="6" class="empty">Nothing here</td></tr>`}
          </tbody></table></div>
        </div>
        ${M.sandbox ? `<div class="card span-12"><div class="card-sub">🧪 Bank feeds are in <b>test mode</b> (TrueLayer sandbox, Mock Bank: ${M.testSources} test accounts). Test data is kept out of these figures. Real Amex / Capital on Tap / Revolut feeds connect the same way once TrueLayer is switched to live.</div></div>` : ""}
      </div>`;
  };
  // Month-by-month stock report (22 Oct 2026): Invenno up to Oct 2026, then the purchase sheets + SellerFuse (10 Nov 2026)
  function stockReportCard(R) {
    const rows = ((R && R.months) || []).slice().reverse();
    if (!rows.length) return `<div class="card span-12"><div class="card-head"><div><div class="card-title">Stock by month</div>
      <div class="card-sub">Builds from your purchase sheets and SellerFuse with the stock check (every 6 hours). Nothing yet.</div></div></div></div>`;
    const est = rows.some((r) => r.valueHow === "estimate"), skuCost = rows.some((r) => r.cogsHow === "sku");
    const sum = (k) => rows.reduce((a, r) => a + (r[k] || 0), 0);
    const now = R.now;
    return `<div class="card span-12 flush">
      <div class="card-head" style="padding:16px 18px 0"><div><div class="card-title">Stock by month</div>
        <div class="card-sub">What you bought, what sold and stock value at cost at each month end · up to ${esc(monthName(R.frozenUntil || "2026-10", true))} from Invenno, after that your purchase sheets and SellerFuse · updated ${esc(R.updated || "")}${now ? ` · now ${gbp(now.value, 0)} (${gbp(now.atAmazon, 0)} at Amazon + ${gbp(now.pipeline, 0)} inbound, at prep or on the way: the same figures as Cash position)` : ""}${R.backfillPending ? " · SellerFuse is still loading your back data, so this month's sales may be low for now" : ""}${R.sellerfuse === false ? " · SellerFuse wasn't read this time, so newer months are the last saved ones" : ""}</div></div></div>
      <div class="table-wrap"><table><thead><tr><th>Month</th><th class="num">Stock bought</th><th class="num">Units bought</th><th class="num">Sales</th><th class="num">Units sold</th><th class="num">Cost of what sold</th><th class="num">Profit</th><th class="num">Stock value (cost)</th></tr></thead><tbody>
        ${rows.map((r) => `<tr><td>${esc(monthName(r.month, true))}${r.partial ? ` <span class="cell-sub">so far</span>` : ""}</td>
          <td class="num">${gbp(r.spend, 0)}</td><td class="num">${(r.unitsBought || 0).toLocaleString("en-GB")}</td>
          <td class="num">${gbp(r.sales, 0)}</td><td class="num">${(r.unitsSold || 0).toLocaleString("en-GB")}</td>
          <td class="num">${gbp(r.cogs, 0)}${r.cogsHow === "sku" ? "*" : ""}</td>
          <td class="num ${r.profit < 0 ? "down" : "up"}">${gbp(r.profit, 0)}</td>
          <td class="num">${r.stockValue == null ? "–" : (r.valueHow === "estimate" ? "≈ " : "") + gbp(r.stockValue, 0)}</td></tr>`).join("")}
        <tr class="tot"><td><b>Total</b></td><td class="num"><b>${gbp(sum("spend"), 0)}</b></td><td class="num"><b>${sum("unitsBought").toLocaleString("en-GB")}</b></td>
          <td class="num"><b>${gbp(sum("sales"), 0)}</b></td><td class="num"><b>${sum("unitsSold").toLocaleString("en-GB")}</b></td>
          <td class="num"><b>${gbp(sum("cogs"), 0)}</b></td><td class="num"><b>${gbp(sum("profit"), 0)}</b></td><td></td></tr>
      </tbody></table></div>
      ${est || skuCost ? `<div class="card-sub" style="padding:0 18px 14px">${est ? "≈ = worked back from today's real stock value (each month end is saved from now on). " : ""}${skuCost ? "* = units sold × the cost in each SKU (Invenno's P&L didn't give a cost)." : ""}</div>` : ""}
    </div>`;
  }
  async function loadMoney() {
    try { D.money = await getJSON("/api/money"); } catch { return; }
    if ((location.hash.slice(1).split("?")[0] || "overview") === "money") render();
  }
  const saveMoney = (answers) => fetch("/api/money/answer", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ answers, remember: true }) });
  {
    const m = /[?&]msg=([^&]+)/.exec(location.hash);
    if (m) { bankMsg = decodeURIComponent(m[1]); history.replaceState(null, "", "#money"); }
  }
  document.addEventListener("click", async (e) => {
    if (e.target.closest("#moneyRefresh")) { fetch("/api/bank?refresh=1"); loadMoney(); }
    const mm = e.target.closest("[data-money-month]");
    if (mm) { const m = mm.dataset.moneyMonth; moneyMonth = moneyMonth === m && m !== "90" ? "90" : m; render(); return; }
    const mc = e.target.closest("[data-money-cat]");
    if (mc) { e.preventDefault(); moneyCat = moneyCat === mc.dataset.moneyCat ? "All" : mc.dataset.moneyCat; render(); return; }
    if (e.target.closest("#moneyQToggle")) {
      moneyQOpen = !moneyQOpen;
      try { localStorage.setItem("cc-money-q", moneyQOpen ? "1" : "0"); } catch {}
      render(); return;
    }
    const ok = e.target.closest("[data-q-ok]");
    if (ok) {
      const s = document.querySelector(`.money-sel[data-q-guess][data-q-id="${CSS.escape(ok.dataset.qOk)}"]`);
      if (!s || !s.value) return;
      ok.disabled = s.disabled = true;
      await saveMoney([{ id: s.dataset.qId, category: s.value, merchantKey: s.dataset.qMk }]);
      loadMoney(); return;
    }
    const all = e.target.closest("#moneyConfirmAll");
    if (all) {
      const Q = (D.money && D.money.questions) || [];
      const pick = (x) => { const s = document.querySelector(`.money-sel[data-q-guess][data-q-id="${CSS.escape(x.id)}"]`); return (s && s.value) || x.guess; };
      const answers = Q.map((x) => ({ id: x.id, category: pick(x), merchantKey: x.merchantKey })).filter((a) => a.category);
      if (!answers.length || !window.confirm(`Save my guess for all ${answers.length} merchants? You can still change any of them later in the Transactions table.`)) return;
      all.disabled = true; all.textContent = "Saving…";
      await saveMoney(answers);
      loadMoney();
    }
  });
  document.addEventListener("change", async (e) => {
    const s = e.target.closest(".money-sel");
    if (!s || !s.value) return;
    s.disabled = true;
    await saveMoney([{ id: s.dataset.qId, category: s.value, merchantKey: s.dataset.qMk }]);
    loadMoney();
  });
  document.addEventListener("input", (e) => {
    if (e.target.id === "bankSearch") { bankQuery = e.target.value; const pos = e.target.selectionStart; render(); const x = $("#bankSearch"); if (x) { x.focus(); x.setSelectionRange(pos, pos); } }
  });
  loadMoney();
  setInterval(loadMoney, 10 * 60 * 1000);

  // ---------- Command palette (Ctrl+K) ----------
  function paletteItems() {
    const pages = NAV.filter((n) => n.id).map((n) => ({ group: "Pages", label: n.label, ic: n.icon, go: "#" + n.id }));
    const products = D.fba.topProducts.map((p) => ({ group: "Products", label: p.title, ic: "box", sub: p.asin, go: "#fba" }));
    const leads = D.deals.leads.map((l) => ({ group: "Deal leads", label: l.title, ic: "bolt", sub: `${l.source} · ${gbp(l.profit)}`, go: "#deals" }));
    const jobs = D.jobs.matches.map((j) => ({ group: "Jobs", label: `${j.title} — ${j.company}`, ic: "briefcase", sub: j.rating + (D.jobsLive ? "/10" : "%"), go: "#jobs" }));
    return [...pages, ...products, ...leads, ...jobs];
  }
  let palSel = 0, palResults = [];
  function renderPalette() {
    const q = $("#paletteInput").value.trim().toLowerCase();
    palResults = paletteItems().filter((it) => !q || (it.label + " " + (it.sub || "")).toLowerCase().includes(q)).slice(0, 40);
    palSel = Math.min(palSel, Math.max(0, palResults.length - 1));
    let last = "";
    const ans = askAnswer($("#paletteInput").value.trim());
    const askHtml = ans ? `<div class="ask-answer"><div class="ask-q"><span class="mini-orb"></span>Answer</div><div class="ask-a">${ans.a}</div>${ans.go ? `<a class="ask-go" href="${ans.go}">Open page ›</a>` : ""}</div>` : "";
    $("#paletteList").innerHTML = askHtml + (palResults.length ? palResults.map((it, i) => {
      const head = it.group !== last ? `<div class="palette-group">${it.group}</div>` : "";
      last = it.group;
      return `${head}<div class="palette-item ${i === palSel ? "sel" : ""}" data-pi="${i}">${icon(it.ic)}<span>${esc(it.label)}</span>${it.sub ? `<span class="cell-sub">${esc(it.sub)}</span>` : ""}</div>`;
    }).join("") : ans ? "" : `<div class="empty">No results</div>`);
    $("#paletteList .sel")?.scrollIntoView({ block: "nearest" });
  }
  function openPalette() {
    $("#palette").classList.add("open");
    $("#paletteInput").value = "";
    palSel = 0;
    renderPalette();
    setTimeout(() => $("#paletteInput").focus(), 0);
  }
  const closePalette = () => $("#palette").classList.remove("open");
  document.addEventListener("click", (e) => { if (e.target.closest(".ask-go")) closePalette(); });
  function choose(it) {
    if (!it) return;
    closePalette();
    if (location.hash === it.go) route(); else location.hash = it.go;
  }
  $("#paletteInput").addEventListener("input", () => { palSel = 0; renderPalette(); });
  $("#paletteInput").addEventListener("keydown", (e) => {
    if (e.key === "ArrowDown") { e.preventDefault(); palSel = Math.min(palSel + 1, palResults.length - 1); renderPalette(); }
    if (e.key === "ArrowUp") { e.preventDefault(); palSel = Math.max(palSel - 1, 0); renderPalette(); }
    if (e.key === "Enter") choose(palResults[palSel]);
  });
  $("#paletteList").addEventListener("click", (e) => { const el = e.target.closest("[data-pi]"); if (el) choose(palResults[+el.dataset.pi]); });
  $("#palette").addEventListener("click", (e) => { if (e.target.id === "palette") closePalette(); });
  $("#search").addEventListener("focus", (e) => { e.target.blur(); openPalette(); });
  document.addEventListener("click", (e) => { if (e.target.closest("#openPalette")) openPalette(); });

  // ---------- Misc ----------
  $("#menuBtn").addEventListener("click", () => $("#sidebar").classList.toggle("open"));
  document.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); openPalette(); }
    if (e.key === "Escape") closePalette();
  });
  const tick = () => {
    $("#clock").textContent = new Date().toLocaleString("en-GB", { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
  };
  tick(); setInterval(tick, 15000);

  // ---------- Live ticker ----------
  function buildTicker() {
    const items = [
      ...D.deals.monitors.map((m) => `<span>${m.name.toUpperCase()} <b class="${m.status === "err" ? "down" : ""}">${{ ok: "ONLINE", warn: "DELAYED", idle: "IDLE", err: "STOPPED" }[m.status]}</b> · ${m.leadsToday} today</span>`),
      ...D.deals.leads.filter((l) => l.source !== "HUKD" && l.profit != null).slice(0, 4).map((l) => `<span>${l.source.toUpperCase()} › ${esc(l.title.slice(0, 45))} <span class="up">+${gbp(l.profit)}</span></span>`),
      `<span>ISA <b>${gbp(D.isa.value)}</b> <span class="${D.isa.dayChangePct >= 0 ? "up" : "down"}">${D.isa.dayChangePct >= 0 ? "▲" : "▼"}${Math.abs(D.isa.dayChangePct).toFixed(2)}%</span></span>`,
      `<span>FBA TODAY <b>${gbp(D.fba.today.profit)}</b> profit · ${D.fba.today.units ?? "—"} units</span>`,
      ...((D.otp && D.otp.codes) || []).filter((c) => c.today).map((c) => `<span>${c.dest === "Prep" ? "PREP" : c.dest === "Me" ? "HOME" : "CHECK"} CODE › <b>${esc(c.code)}</b> ${esc(c.carrier)}${c.window ? " " + esc(c.window) : ""}</span>`),
      ...(D.keepa ? keepaActive().map((a) => `<span>KEEPA › ${esc(a.name.slice(0, 40))} <b class="up">${esc(a.priceText)}</b> amazon.${esc(a.tld)}</span>`) : []),
      ...(D.important && D.important.items ? impItems().filter((x) => x.priority === 1).slice(0, 3).map((x) => `<span>EMAIL › ${esc(x.subject.slice(0, 50))} <b class="down">${esc(x.reason.toUpperCase())}</b></span>`) : []),
      ...(actionItems().slice(0, 3).map((a) => `<span>CLAIMS › ${esc(a.title.slice(0, 40))} <b class="${a.days <= 7 ? "down" : ""}">${a.days != null ? a.days + "D LEFT" : ""}</b></span>`)),
    ].join("");
    $("#tickerTrack").innerHTML = items + items; // doubled for a seamless loop
  }
  buildTicker();

  // ---------- Boot sequence (once per browser session) ----------
  function boot() {
    let seen = false;
    try { seen = sessionStorage.getItem("cc-booted") === "1"; sessionStorage.setItem("cc-booted", "1"); } catch {}
    const el = $("#boot");
    if (seen) { el.remove(); return; }
    const lines = ["Connecting to FBA data", "Syncing deal monitors", "Loading job pipeline", "Reading portfolio", "Indexing memory"];
    $("#bootLines").innerHTML = lines.map((l, i) => `<div class="boot-line" style="animation-delay:${i * 170}ms">› ${l} <span class="ok">[ OK ]</span></div>`).join("")
      + `<div class="boot-line cursor" style="animation-delay:${lines.length * 170}ms">› Command Centre online</div>`;
    setTimeout(() => { el.classList.add("done"); setTimeout(() => el.remove(), 600); }, lines.length * 170 + 450);
  }
  boot();

  // ---------- Live FBA data (SellerFuse since 10 Nov 2026) ----------
  async function loadFba(force) {
    let d;
    try { d = await getJSON("/api/fba" + (force ? "?refresh=1" : "")); } catch { return; }
    D.fbaStatus = d;
    if (d.sales30) {
      D.fba = {
        today: { sales: d.today.sales, profit: d.today.profit, units: d.today.units, margin: d.today.margin != null ? +d.today.margin.toFixed(1) : "—" },
        yesterday: d.yesterday,
        month: { ...d.month, target: D.fba.month.target },
        d30: d.d30,
        deltas: { profit: d.month.profitChange ?? 0, sales: d.month.salesChange ?? 0, units: 0, margin: 0 },
        profit30: d.profit30, sales30: d.sales30, labels: d.labels,
        topProducts: d.topProducts,
        alerts: d.alerts,
        inventory: d.inventory,
      };
      D.fbaLive = true;
      $("#sampleTag").textContent = "Memory page: sample data";
      buildTicker();
    }
    const h = location.hash.slice(1) || "overview";
    if (h === "fba" || h === "overview") render();
    if (d.loading) setTimeout(loadFba, 5000);
  }
  D.fbaStatus = { loading: true };
  loadFba();
  loadRange();
  setInterval(loadFba, 5 * 60 * 1000);
  document.addEventListener("click", (e) => {
    if (e.target.closest("#fbaRefresh")) {
      D.fbaStatus = { loading: true }; render(); loadFba(true).then(() => setTimeout(loadFba, 8000));
      loadAmz(true).then(() => { setTimeout(loadAmz, 15000); setTimeout(loadAmz, 90000); });
    }
  });

  // ---------- VAT tax codes (22 Oct 2026, non-food added 26 Oct): listings on the wrong VAT code, Fix = switch to the flagged target code ----------
  var taxBusy = {};
  function taxCodeCard() {
    const T = D.taxcodes;
    if (!T || !(T.flagged || []).length) return "";
    return `<div class="card span-12">
      <div class="card-head"><div><div class="card-title">VAT: ${T.flagged.length} listing${T.flagged.length === 1 ? "" : "s"} on the wrong rate</div>
        <div class="card-sub">Checked ${T.skus} SKUs · ${esc(T.updated || "")} · most food is 0% (sweets, crisps, drinks and supplements are 20%); books, sanitary products and young children's clothes are 0%; condoms, child car seats and nicotine patches are 5%. Fix switches the SKU to the code shown.</div></div></div>
      <div class="list">${T.flagged.map((f) => `<div class="list-item">
        <span class="kpi-icon tint-${(f.verdict || "").startsWith("likely") ? "amber" : "blue"}">${icon("pound")}</span>
        <div class="list-body"><div class="list-title" style="white-space:normal">${esc(f.title)}</div>
          <div class="list-meta"><b>${esc(f.verdict)}</b> · ${esc(f.reason)} · <span class="mono">${esc(f.sku)}</span> · <span class="mono">${esc(f.taxCode || "no code")} → ${esc(f.target || "A_FOOD_GEN")}</span>${taxBusy[f.sku] && taxBusy[f.sku] !== "…" ? ` · <span class="down">${esc(taxBusy[f.sku])}</span>` : ""}</div></div>
        <div class="list-right"><button class="btn" data-tax-fix="${esc(f.sku)}" ${taxBusy[f.sku] === "…" ? "disabled" : ""}>${taxBusy[f.sku] === "…" ? "Fixing…" : `Fix → ${esc(f.rate || "0%")}`}</button></div>
      </div>`).join("")}</div>
      ${Object.keys(T.fixed || {}).length ? `<div class="card-sub" style="margin-top:10px">Fixed: ${Object.entries(T.fixed).map(([s, x]) => esc((x.title || s).slice(0, 40))).join(" · ")}</div>` : ""}
    </div>`;
  }
  async function loadTax() {
    try { D.taxcodes = await getJSON("/api/taxcodes"); } catch { return; }
    if ((location.hash.slice(1).split("?")[0] || "overview") === "fba") render();
  }
  loadTax();
  setInterval(loadTax, 30 * 60 * 1000);
  document.addEventListener("click", async (e) => {
    const b = e.target.closest("[data-tax-fix]");
    if (!b) return;
    const sku = b.dataset.taxFix;
    const f = ((D.taxcodes || {}).flagged || []).find((x) => x.sku === sku) || {};
    if (!window.confirm(`Switch ${sku} to the ${f.rate || "0%"} tax code (${f.target || "A_FOOD_GEN"})?`)) return;
    taxBusy[sku] = "…"; render();
    let r;
    try { r = await (await fetch("/api/taxcodes/fix", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ sku }) })).json(); }
    catch (err) { r = { ok: false, error: String(err) }; }
    taxBusy[sku] = r.ok ? "" : r.error || "Failed";
    loadTax();
  });

  // ---------- Live Amazon UK (SP-API): sales, today's orders and FBA stock ----------
  var stockFilter = "All", stockQuery = "";  // var: the FBA view can render before this line runs
  var ORDER_TINT = { Pending: "amber", Unshipped: "blue", PartiallyShipped: "blue", Shipped: "green", Canceled: "red", Unfulfillable: "red" };
  var STOCK_FILTERS = {
    All: () => true,
    "In stock": (r) => r.available > 0,
    Inbound: (r) => r.inbound > 0,
    "Sold out": (r) => !r.available && r.sold30 > 0,
    Problems: (r) => r.unfulfillable > 0 || r.researching > 0,
  };
  function amzLive() {
    const a = D.amz || {};
    if (a.configured === false) return `<div class="card span-12"><div class="card-sub">Amazon isn't connected: the three SP_API keys are missing from .env.</div></div>`;
    if (!a.today) return `<div class="card span-12"><div class="card-sub">Connecting to Amazon…</div></div>`;
    const t = a.today, y = a.sameTimeYesterday || {}, m = a.month || {};
    const pend = (a.orders || []).filter((o) => o.status === "Pending").length;
    const vs = y.sales ? ((t.sales - y.sales) / y.sales) * 100 : null;
    return `<div class="card span-12">
      <div class="card-head"><div><div class="card-title"><span class="dot ok"></span> Amazon UK · live</div>
        <div class="card-sub">Straight from Amazon (includes pending orders) · updated ${esc(a.updated || "—")}${a.errors && a.errors.length ? ` · <span class="down">${esc(a.errors[0])}</span>` : ""}</div></div></div>
      <div class="monitor-stats amz-stats">
        <div><b>${gbp(t.sales)}</b><span>Sales today${vs != null ? ` <em class="delta ${vs >= 0 ? "up" : "down"}">${vs >= 0 ? "▲" : "▼"} ${Math.abs(vs).toFixed(0)}% vs yesterday</em>` : ""}</span></div>
        <div><b>${gbp(y.sales)}</b><span>Yesterday by this time</span></div>
        <div><b>${t.units}</b><span>Units today</span></div>
        <div><b>${t.orders}</b><span>Orders today${pend ? ` · ${pend} pending` : ""}</span></div>
        <div><b>${gbp((a.yesterday || {}).sales)}</b><span>All of yesterday · ${(a.yesterday || {}).units ?? "—"} units</span></div>
        <div><b>${gbp(m.sales, 0)}</b><span>${new Date().toLocaleDateString("en-GB", { month: "long" })} so far · ${m.units ?? "—"} units</span></div>
      </div></div>`;
  }
  function amzOrders() {
    const a = D.amz || {}, list = a.orders || [];
    if (!a.today) return "";
    return `<div class="card span-4">
      <div class="card-head"><div><div class="card-title">Today's orders</div>
        <div class="card-sub">${list.length} orders · newest first${list.some((o) => o.est) ? " · ~ is an estimate from your listing price (Amazon hides prices while an order is pending)" : ""}</div></div></div>
      <div class="list amz-scroll">${list.length ? list.map((o) => {
        const it = o.items[0] || {}, qty = o.items.reduce((s, i) => s + (i.qty || 0), 0), gone = o.status === "Canceled";
        return `<div class="list-item">
          <div class="mono cell-sub" style="min-width:42px">${esc(o.time)}</div>
          <div class="list-body"><div class="list-title" title="${esc(it.title || "")}">${esc((it.title || o.id).slice(0, 80))}${o.items.length > 1 ? ` +${o.items.length - 1} more` : ""}</div>
            <div class="list-meta">${qty > 1 ? qty + " units · " : ""}<span class="chip tint-${ORDER_TINT[o.status] || "muted"}">${gone ? "Cancelled" : esc(o.status)}</span>${o.business ? ' <span class="chip tint-blue">Business</span>' : ""}${o.fbm ? ' <span class="chip tint-muted">Merchant</span>' : ""}</div></div>
          <div class="list-right mono${gone ? " cell-sub" : ""}"${gone ? ' style="text-decoration:line-through"' : ""}>${o.total != null ? (o.est ? "~" : "") + gbp(o.total) : "—"}</div>
        </div>`;
      }).join("") : `<div class="cell-sub" style="padding:24px;text-align:center">No orders yet today</div>`}</div></div>`;
  }
  function amzStock() {
    const s = (D.amz || {}).stock;
    if (!s || !s.rows) return "";
    const tot = s.totals || {}, q = stockQuery.trim().toLowerCase();
    const rows = s.rows.filter(STOCK_FILTERS[stockFilter] || STOCK_FILTERS.All).filter((r) => !q || `${r.title} ${r.sku} ${r.asin}`.toLowerCase().includes(q));
    const num = (v, warn) => v ? `<span${warn ? ' class="warn-num"' : ""}>${v}</span>` : '<span class="cell-sub">0</span>';
    const cover = (r) => !r.sold30 ? '<span class="cell-sub">—</span>' : !r.available ? '<span class="chip tint-red">Sold out</span>'
      : `<span class="chip tint-${r.cover < 7 ? "amber" : r.cover < 30 ? "blue" : "muted"}">${r.cover > 365 ? "1y+" : r.cover + "d"}</span>`;
    return `<div class="card flush span-8">
      <div class="card-head amz-stock-head">
        <div><div class="card-title">FBA stock</div>
          <div class="card-sub">Amazon UK · ${s.skus} SKUs · ${tot.available} available · ${tot.inbound} inbound · ${tot.reserved} reserved${tot.unfulfillable ? ` · ${tot.unfulfillable} unfulfillable` : ""} · updated ${esc(s.updated || "—")}</div></div>
        <div class="row-flex" style="gap:8px;flex-wrap:wrap">
          <div class="seg">${Object.keys(STOCK_FILTERS).map((f) => `<button class="${f === stockFilter ? "on" : ""}" data-stock-filter="${f}">${f}${f === "All" ? "" : " · " + s.rows.filter(STOCK_FILTERS[f]).length}</button>`).join("")}</div>
          <input class="pur-search" id="stockSearch" placeholder="Search product, SKU or ASIN" value="${esc(stockQuery)}">
        </div>
      </div>
      <div class="table-wrap amz-scroll"><table class="amz-table">
        <thead><tr><th>Product</th><th class="num">Avail.</th><th class="num">Inbound</th><th class="num" title="Customer orders being picked or stock moving between warehouses">Reserved</th><th class="num" title="Damaged or defective (and units Amazon is researching)">Unfulf.</th><th class="num">Sold 30d</th><th class="num">Cover</th></tr></thead>
        <tbody>${rows.length ? rows.map((r) => `<tr>
          <td class="amz-prod"><div class="cell-main" title="${esc(r.title || "")}">${esc(r.title || r.sku)}</div>
            <div class="cell-sub"><span class="pur-sku" data-copy="${esc(r.sku)}" title="Click to copy">${esc(r.sku)}</span> · <a class="mono" href="https://www.amazon.co.uk/dp/${esc(r.asin)}" target="_blank" rel="noopener">${esc(r.asin)}</a></div></td>
          <td class="num" style="font-weight:600">${num(r.available)}</td><td class="num">${num(r.inbound)}</td><td class="num">${num(r.reserved)}</td>
          <td class="num">${num(r.unfulfillable, true)}${r.researching ? `<div class="cell-sub">${r.researching} researching</div>` : ""}</td>
          <td class="num">${num(r.sold30)}</td><td class="num">${cover(r)}</td></tr>`).join("")
          : `<tr><td colspan="7" class="cell-sub" style="text-align:center;padding:30px">Nothing matches</td></tr>`}</tbody></table></div>
      <div class="card-sub" style="padding:10px 16px">Sold 30d comes from Amazon's orders report (every 3 hours${s.soldUpdated ? `, last at ${esc(s.soldUpdated)}` : ""}). Cover is how many days the available stock lasts at that rate.</div>
    </div>`;
  }
  async function loadAmz(force) {
    let d;
    try { d = await getJSON("/api/amz" + (force ? "?refresh=1" : "")); } catch { return; }
    D.amz = d;
    const h = location.hash.slice(1) || "overview";
    if (h === "fba" && document.activeElement?.id !== "stockSearch") render();
    if (d.loading || d.configured === null) setTimeout(loadAmz, 10000);
  }
  document.addEventListener("click", (e) => {
    const b = e.target.closest("[data-stock-filter]");
    if (b) { stockFilter = b.dataset.stockFilter; render(); }
  });
  document.addEventListener("input", (e) => {
    if (e.target.id === "stockSearch") { stockQuery = e.target.value; const pos = e.target.selectionStart; render(); const s = $("#stockSearch"); if (s) { s.focus(); s.setSelectionRange(pos, pos); } }
  });
  D.amz = { loading: true };
  loadAmz();
  setInterval(loadAmz, 5 * 60 * 1000);

  // ---------- Amazon inbound shipments + claim finder (SP-API) ----------
  var shipFilter = "Open", shipOpen = {};  // var: views can render before this runs
  var SHIP_DONE = ["CLOSED", "CANCELLED", "DELETED"];
  var SHIP_STATUS = { WORKING: ["Draft", "muted"], READY_TO_SHIP: ["Ready to ship", "blue"], SHIPPED: ["Shipped", "blue"], IN_TRANSIT: ["In transit", "blue"],
    DELIVERED: ["Delivered", "amber"], CHECKED_IN: ["Checked in", "amber"], RECEIVING: ["Receiving", "amber"], CLOSED: ["Closed", "green"],
    CANCELLED: ["Cancelled", "muted"], DELETED: ["Deleted", "muted"], ERROR: ["Error", "red"] };
  var SHIP_FILTERS = {
    Open: (s) => !SHIP_DONE.includes(s.status),
    Short: (s) => s.status === "CLOSED" && s.short > 0,
    Closed: (s) => s.status === "CLOSED",
    All: () => true,
  };
  var dmy = (s) => s ? new Date(s + "T12:00:00").toLocaleDateString("en-GB", { day: "numeric", month: "short" }) : "—";

  views.shipments = () => {
    const a = D.amzops || {}, st = a.shipStats || {}, list = a.shipments;
    const head = pageHead("Shipments", a.configured ? `Amazon inbound shipments updated in the last 90 days · live from Amazon · updated ${esc(a.updated || "—")}` : "Amazon inbound shipments: sent vs received per SKU.",
      `<button class="btn" id="amzopsRefresh">${icon("refresh")}Refresh</button><a class="btn" href="https://sellercentral.amazon.co.uk/fba/inbound-queue" target="_blank" rel="noopener">${icon("ext")}Shipping queue</a>`);
    if (!list) return head + `<div class="card"><div class="card-sub">${a.configured === false ? "Amazon isn't connected." : "Loading shipments from Amazon… (the first load takes a few minutes)"}</div></div>`;
    const rows = list.filter(SHIP_FILTERS[shipFilter] || SHIP_FILTERS.Open);
    const hub = Object.fromEntries(((D.claimsHub || {}).claims || []).map((c) => [c.key, c.stage]));
    const lostIn = (a.claims || []).filter((c) => c.type === "Lost inbound" && (hub[c.key] || "found") === "found");
    const zero = '<span class="cell-sub">0</span>';
    return head + `
      <div class="grid">
        <div class="span-3">${kpi({ label: "On the way or receiving", value: st.open ?? "—", foot: `${st.openUnits ?? 0} units · ${st.receiving ?? 0} receiving`, ic: "truck", tint: "blue" })}</div>
        <div class="span-3">${kpi({ label: "Closed short", value: st.short ?? 0, foot: `${st.shortUnits ?? 0} units never received`, ic: "alert", tint: st.short ? "red" : "green" })}</div>
        <div class="span-3">${kpi({ label: "Shortfalls to claim", value: gbp(lostIn.reduce((t, c) => t + (c.value || 0), 0)), foot: `${lostIn.length} not reimbursed yet · see Claims`, ic: "pound", tint: "amber" })}</div>
        <div class="span-3">${kpi({ label: "Shipments", value: list.length, foot: "updated in the last 90 days", ic: "box", tint: "accent" })}</div>
        <div class="card flush span-12">
          <div class="card-head" style="flex-wrap:wrap;gap:10px"><div><div class="card-title">Shipments</div><div class="card-sub">Click a shipment to see each SKU · Short = never received on a closed shipment · To come = still on its way or being received</div></div>
            <div class="seg">${Object.keys(SHIP_FILTERS).map((f) => `<button class="${f === shipFilter ? "on" : ""}" data-ship-filter="${f}">${f} · ${list.filter(SHIP_FILTERS[f]).length}</button>`).join("")}</div></div>
          <div class="table-wrap"><table class="amz-table">
            <thead><tr><th>Shipment</th><th>Status</th><th>Warehouse</th><th class="num">Sent</th><th class="num">Received</th><th class="num">To come</th><th class="num">Short</th><th>Received on</th></tr></thead>
            <tbody>${rows.map((s) => {
              const [lab, tint] = SHIP_STATUS[s.status] || [s.status, "muted"], open = shipOpen[s.id];
              return `<tr data-ship="${esc(s.id)}" style="cursor:pointer">
                <td><div class="cell-main">${open ? "▾" : "▸"} ${esc(s.name || s.id)}</div><div class="cell-sub mono">${esc(s.id)} · ${s.items.length} SKUs</div></td>
                <td><span class="chip tint-${tint}">${lab}</span></td><td class="mono cell-sub">${esc(s.fc || "")}</td>
                <td class="num">${s.sent}</td><td class="num">${s.got}</td><td class="num">${s.toCome || zero}</td>
                <td class="num">${s.short ? `<span class="warn-num">${s.short}</span>` : zero}</td>
                <td class="cell-sub">${s.firstReceived ? dmy(s.firstReceived) + (s.lastReceived && s.lastReceived !== s.firstReceived ? " – " + dmy(s.lastReceived) : "") : "—"}</td></tr>
                ${open ? s.items.map((i) => `<tr class="ship-item"><td colspan="3" class="amz-prod" style="padding-left:34px"><div class="cell-main" title="${esc(i.title || "")}">${esc(i.title || i.sku)}</div>
                  <div class="cell-sub"><span class="pur-sku" data-copy="${esc(i.sku)}" title="Click to copy">${esc(i.sku)}</span></div></td>
                  <td class="num">${i.sent}</td><td class="num">${i.got}</td><td class="num">${i.toCome || zero}</td><td class="num">${i.short ? `<span class="warn-num">${i.short}</span>` : zero}</td><td></td></tr>`).join("") : ""}`;
            }).join("") || `<tr><td colspan="8" class="cell-sub" style="text-align:center;padding:30px">No shipments here</td></tr>`}</tbody></table></div>
        </div>
      </div>`;
  };

  async function loadAmzOps(force) {
    let d;
    try { d = await getJSON("/api/amzops" + (force ? "?refresh=1" : "")); } catch { return; }
    D.amzops = d;
    const h = location.hash.slice(1) || "overview";
    if (h === "shipments") render();
    if (!d.shipments && d.configured !== false) setTimeout(loadAmzOps, 20000);
  }
  document.addEventListener("click", async (e) => {
    let b;
    if ((b = e.target.closest("[data-ship-filter]"))) { shipFilter = b.dataset.shipFilter; render(); return; }
    if (e.target.closest("#amzopsRefresh")) { loadAmzOps(true).then(() => setTimeout(loadAmzOps, 60000)); return; }
    if ((b = e.target.closest("tr[data-ship]")) && !e.target.closest("[data-copy]")) { shipOpen[b.dataset.ship] = !shipOpen[b.dataset.ship]; render(); }
  });
  D.amzops = { loading: true };
  loadAmzOps();
  setInterval(loadAmzOps, 10 * 60 * 1000);

  if (window.installClaims) window.installClaims({ views, render, icon, gbp, esc, kpi, pageHead, deferred, D, I });
  route();
})();
