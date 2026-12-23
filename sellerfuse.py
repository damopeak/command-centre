"""SellerFuse connector: profit figures for the FBA page, the stock report and True profit (since 10 Nov 2026).

The user moved from Invenno to SellerFuse on 10 Nov 2026.
SellerFuse (app.sellerfuse.com, a Laravel app) works out profit with the cost in each SKU, Amazon's fees and VAT. The
dashboard reads the same JSON SellerFuse's own dashboard loads, through a saved browser login (sellerfuse_profile):
    getDashboardProfitChartByPeriodLegacy   totals + daily chart for today / yesterday / any custom date range
    getLastXDaysTopSellingItemsByPeriod-v2  best sellers with profit (money comes as "£1,234.56" strings)
    getAmzInvStatusTable                    FBA stock: units, cost of goods, sale value and profit
    dashboard/monthly-breakdown?range=12m   sales, profit, units and cost of goods per month
SellerFuse doesn't link to Source2Store (the prep centre), so it isn't used for parcels (see s2s_gap.py).

First-time setup (opens a browser window: log in yourself and tick "Remember me", it closes when you're in):
    double-click connect-sellerfuse.bat   (= python sellerfuse.py --login)
Test:  python sellerfuse.py
"""
import calendar
import json
import re
import sys
import threading
import time
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import urlencode

from playwright.sync_api import sync_playwright

from spapi import uk_now

ROOT = Path(__file__).parent
PROFILE_DIR = str(ROOT / "sellerfuse_profile")
BASE = "https://app.sellerfuse.com"
HOME = BASE + "/dashboard"
PROBE = "/getAmzInvStatusTable"


class _ProfileLock:
    """Only one user of the SellerFuse browser profile at a time, across threads AND processes
    (dashboard server, one-off scripts, connect-sellerfuse.bat)."""
    def __init__(self):
        self._t = threading.Lock()
        self._f = None

    def __enter__(self):
        import msvcrt
        self._t.acquire()
        self._f = open(ROOT / "sellerfuse_profile.lock", "a+")
        deadline = time.time() + 300
        while True:
            try:
                self._f.seek(0)
                msvcrt.locking(self._f.fileno(), msvcrt.LK_NBLCK, 1)
                return self
            except OSError:
                if time.time() > deadline:
                    self._f.close(); self._t.release()
                    raise RuntimeError("SellerFuse profile busy (another process is using it)")
                time.sleep(1)

    def __exit__(self, *exc):
        import msvcrt
        try:
            self._f.seek(0)
            msvcrt.locking(self._f.fileno(), msvcrt.LK_UNLCK, 1)
        finally:
            self._f.close(); self._t.release()


_pw_lock = _ProfileLock()


class NeedsLogin(Exception):
    pass


class SellerFuseDown(RuntimeError):
    """SellerFuse itself didn't answer (down or maintenance), not a lost login."""


def _ctx(pw, headless):
    return pw.chromium.launch_persistent_context(
        user_data_dir=PROFILE_DIR, headless=headless, viewport={"width": 1400, "height": 900},
    )


def _fetch_all(page, urls):
    """GET each path as SellerFuse's own page does. A login redirect or an HTML answer counts as 401."""
    return page.evaluate(
        """async (urls) => {
            const out = {};
            for (const [k, u] of Object.entries(urls)) {
                try {
                    const r = await fetch(u, { credentials: "include",
                        headers: { "X-Requested-With": "XMLHttpRequest", "Accept": "application/json" } });
                    const ct = r.headers.get("content-type") || "";
                    if (r.redirected && /\\/login/.test(r.url)) out[k] = { __status: 401 };
                    else if (!r.ok) out[k] = { __status: r.status };
                    else if (!ct.includes("json")) out[k] = { __status: /\\/login/.test(r.url) ? 401 : 415 };
                    else out[k] = await r.json();
                } catch (e) { out[k] = { __error: String(e) }; }
            }
            return out;
        }""",
        urls,
    )


def _open(page):
    try:
        page.goto(HOME, wait_until="domcontentloaded", timeout=60000)
    except Exception as e:   # the site doesn't load at all: down, not a login problem
        raise SellerFuseDown(f"SellerFuse didn't load ({str(e).splitlines()[0][:120]})") from e
    if "/login" in page.url:
        raise NeedsLogin()


def logged_in(page):
    r = _fetch_all(page, {"p": PROBE})["p"]
    return isinstance(r, dict) and "__status" not in r and "__error" not in r


def login():
    with _pw_lock, sync_playwright() as pw:
        ctx = _ctx(pw, headless=False)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(BASE + "/login")
        print('Log in to SellerFuse in the window that opened (tick "Remember me"). It closes by itself once you\'re in.')
        for _ in range(600):  # up to 10 minutes
            page.wait_for_timeout(1000)
            try:
                if "sellerfuse.com" in page.url and "/login" not in page.url and logged_in(page):
                    print("Logged in. Session saved.")
                    page.wait_for_timeout(1500)
                    break
            except Exception:
                pass
        ctx.close()


def browser_get(paths):
    """Fetch several SellerFuse JSON paths through the saved browser profile."""
    with _pw_lock, sync_playwright() as pw:
        ctx = _ctx(pw, headless=True)
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            _open(page)
            raw = _fetch_all(page, paths)
        finally:
            ctx.close()
    for k, v in raw.items():
        if isinstance(v, dict) and v.get("__status") in (401, 403, 419):
            raise NeedsLogin()
        if isinstance(v, dict) and (v.get("__status") in (500, 502, 503, 504) or "__error" in v):
            raise SellerFuseDown(f"SellerFuse {k} returned {v.get('__status') or v.get('__error')}")
        if isinstance(v, dict) and "__status" in v:
            raise RuntimeError(f"SellerFuse {k} returned {v['__status']}")
    return raw


# ---------- Turning SellerFuse's answers into the FBA page's shape (the same one invenno.py used) ----------
def _pct(cur, prev):
    if cur is None or not prev:
        return None
    return round((cur - prev) / abs(prev) * 100, 1)


def _money(v):
    """£1,234.56 / -£3.20 / £-3.20 / 29.42% / 12.5 -> float (None when empty)."""
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v or "").strip()
    if not s:
        return None
    neg = "-" in s
    s = re.sub(r"[^\d.]", "", s)
    try:
        return -float(s) if neg else float(s)
    except ValueError:
        return None


def _pl_path(frm, to):
    return "/getDashboardProfitChartByPeriodLegacy?" + urlencode({"period": "custom", "startDate": str(frm), "endDate": str(to)})


def _top_path(frm, to, n=50):
    return "/getLastXDaysTopSellingItemsByPeriod-v2?" + urlencode({"period": "custom", "startDate": str(frm), "endDate": str(to), "per_page": n})


def _totals(j):
    j = j or {}
    b = j.get("profitLossBreakdown") or {}
    sales, profit = round(j.get("lastXDaysSale") or 0, 2), round(j.get("lastXDaysProfit") or 0, 2)
    return {"sales": sales, "profit": profit, "units": j.get("lastXDaysQty") or 0, "orders": j.get("lastXDaysOrderTotal") or 0,
            "margin": b.get("profit_loss_margin") if b.get("profit_loss_margin") is not None else (round(profit / sales * 100, 2) if sales else None),
            "roi": j.get("lastXDaysRoi") if j.get("lastXDaysRoi") is not None else b.get("profit_loss_roi"),
            "refunds": j.get("lastXDaysQtyRefund") or 0, "cogs": round(b.get("profit_loss_CoG") or 0, 2),
            "fees": round(((j.get("amzFeesBreakdown") or {}).get("total_fees_paid")) or 0, 2), "vat": round(b.get("profit_loss_vat") or 0, 2)}


def _daily(j, frm, to):
    """SellerFuse sends several chart rows per day (one per marketplace / fulfilment): add them up, one point per day."""
    c = (j or {}).get("dashboardChartData") or {}
    sales, profit = {}, {}
    for i, d in enumerate(c.get("date") or []):
        sales[d] = sales.get(d, 0) + ((c.get("sale") or [0])[i] if i < len(c.get("sale") or []) else 0)
        profit[d] = profit.get(d, 0) + ((c.get("profit") or [0])[i] if i < len(c.get("profit") or []) else 0)
    days, d = [], frm
    while d <= to:
        days.append(d)
        d += timedelta(days=1)
    return {"labels": [f"{x.day} {x.strftime('%b')}" for x in days], "dates": [str(x) for x in days],
            "sales": [round(sales.get(str(x), 0), 2) for x in days], "profit": [round(profit.get(str(x), 0), 2) for x in days]}


def _top(items, n=10):
    out = []
    for it in items if isinstance(items, list) else (items or {}).get("data") or []:
        sales, profit = _money(it.get("total_sales")) or 0, _money(it.get("profitTotal")) or 0
        roi = _money(it.get("roi"))
        out.append({"asin": it.get("asin"), "sku": it.get("seller_sku"), "title": it.get("item_name") or it.get("asin") or "",
                    "image": it.get("image"), "units": it.get("unit_sold") or 0, "sales": round(sales, 2), "profit": round(profit, 2),
                    "roi": round(roi) if roi is not None else None, "margin": round(profit / sales * 100, 2) if sales else None,
                    "stock": None})
    out.sort(key=lambda x: x["profit"], reverse=True)
    return out[:n]


def _months(j):
    """Per month: sales, profit, units, orders and cost of goods (oldest first)."""
    out = []
    for m in (j or {}).get("months") or []:
        b = m.get("breakdown") or {}
        out.append({"month": m.get("month_key"), "sales": round(m.get("sales") or 0, 2), "profit": round(m.get("profit") or 0, 2),
                    "unitsSold": m.get("units") or 0, "orders": m.get("orders") or 0, "cogs": round(b.get("cog") or 0, 2),
                    "roi": m.get("roi"), "margin": m.get("margin")})
    return sorted(out, key=lambda x: x["month"] or "")


def backfill_pending(months):
    """True while SellerFuse is still loading the back data the user requested on 10 Nov 2026: a month with no sales
    between months with sales (June to October 2026 were empty that day)."""
    have = [i for i, m in enumerate(months) if m["sales"]]
    return bool(have) and any(not months[i]["sales"] for i in range(have[0], have[-1]))


def _prev_month_span(today):
    first = today.replace(day=1)
    pm_end = first - timedelta(days=1)
    pm_first = pm_end.replace(day=1)
    return pm_first, pm_first.replace(day=min(today.day, pm_end.day))


def build_fba():
    """The FBA page data (every 15 minutes), plus "monthly" for the stock report and True profit."""
    if not Path(PROFILE_DIR).exists():
        return {"configured": False, "needsLogin": True}
    now = uk_now()
    today = now.date()
    first = today.replace(day=1)
    pm_from, pm_to = _prev_month_span(today)
    d30 = today - timedelta(days=29)
    paths = {
        "today": "/getDashboardProfitChartByPeriodLegacy?period=today&startDate=null&endDate=null",
        "yesterday": "/getDashboardProfitChartByPeriodLegacy?period=yesterday",
        "month": _pl_path(first, today),
        "prevMonth": _pl_path(pm_from, pm_to),
        "d30": _pl_path(d30, today),
        "top": _top_path(d30, today),
        "inventory": "/getAmzInvStatusTable",
        "months": "/dashboard/monthly-breakdown?range=12m",
    }
    try:
        raw = browser_get(paths)
    except NeedsLogin:
        return {"configured": False, "needsLogin": True}
    except SellerFuseDown as e:
        return {"configured": True, "down": True, "errors": [str(e)]}

    t, y, m, pm, d = (_totals(raw[k]) for k in ("today", "yesterday", "month", "prevMonth", "d30"))
    daily = _daily(raw["d30"], d30, today)
    inv = raw.get("inventory") or {}
    cost, resale, prof = inv.get("totalCoG"), inv.get("totalSalePrice"), inv.get("totalProfit")
    days_in = calendar.monthrange(today.year, today.month)[1]
    elapsed = (today.day - 1) + (now.hour * 60 + now.minute) / 1440
    proj = (lambda v: round(v / elapsed * days_in, 2)) if elapsed >= 1 else (lambda v: None)
    months = _months(raw.get("months"))
    return {
        "configured": True,
        "source": "sellerfuse",
        "updated": now.strftime("%H:%M"),
        "errors": [],
        "hasCosts": True,
        "today": t,
        "yesterday": y,
        "month": dict(m, profitChange=_pct(m["profit"], pm["profit"]), salesChange=_pct(m["sales"], pm["sales"]),
                      projectedProfit=proj(m["profit"]), projectedSales=proj(m["sales"])),
        "d30": d,
        "labels": daily["labels"], "dates": daily["dates"], "sales30": daily["sales"], "profit30": daily["profit"], "units30": [],
        "topProducts": _top(raw.get("top")),
        "alerts": [],
        "inventory": {"units": inv.get("totalUnit"), "cost": round(cost, 2) if cost is not None else None,
                      "resale": round(resale, 2) if resale is not None else None, "profit": round(prof, 2) if prof is not None else None,
                      "roi": round(prof / cost * 100, 2) if cost and prof is not None else None},
        "monthly": months,
        "backfillPending": backfill_pending(months),
    }


_range_cache = {}


def range_data(frm, to):
    """Totals, previous-period comparison, daily series and top sellers for UK dates frm..to inclusive."""
    today = uk_now().date()
    key, ttl = (str(frm), str(to)), (180 if to >= today else 1800)
    hit = _range_cache.get(key)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    span = (to - frm).days + 1
    p_to = frm - timedelta(days=1)
    p_from = p_to - timedelta(days=span - 1)
    raw = browser_get({"pl": _pl_path(frm, to), "prev": _pl_path(p_from, p_to), "top": _top_path(frm, to)})
    c, p = _totals(raw["pl"]), _totals(raw["prev"])
    daily = _daily(raw["pl"], frm, to)
    out = {
        "from": str(frm), "to": str(to), "current": c, "previous": p,
        "change": {"profit": _pct(c["profit"], p["profit"]), "sales": _pct(c["sales"], p["sales"]), "units": _pct(c["units"], p["units"])},
        "labels": daily["labels"], "dates": daily["dates"], "sales": daily["sales"], "profit": daily["profit"], "units": [],
        "topProducts": _top(raw.get("top")),
    }
    _range_cache[key] = (time.time(), out)
    return out


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    if "--login" in sys.argv:
        login()
    else:
        d = build_fba()
        print(json.dumps({k: d.get(k) for k in ("configured", "needsLogin", "updated", "today", "yesterday", "month", "d30",
                                                "inventory", "backfillPending", "errors")}, indent=1))
        for p in d.get("topProducts") or []:
            print("TOP", p["profit"], p["units"], p["sku"], p["title"][:50])
        for m in d.get("monthly") or []:
            print("MONTH", m)
