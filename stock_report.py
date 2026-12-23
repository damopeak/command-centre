"""Month-by-month stock report for the Money page (user, 22 Oct 2026: "Full monthly report").

For each month:
  * stock bought: spend (unit cost x qty) and units
  * sales, units sold, profit and cost of what sold
  * stock value at cost on hand at the month end:
      - this month: the real figure = stock at Amazon at cost + bought but not at Amazon yet (Cash position's figures)
      - a month-end snapshot is saved every run, so from now on past months keep their real figure
      - older months are worked back from the next month: value(end of M-1) = value(end of M) - bought(M) + cost of what sold(M)
        and marked as estimates
Sources. The user moved from Invenno to SellerFuse on 10 Nov 2026:
  * up to Oct 2026 (FROZEN_UNTIL): the figures saved from Invenno in stock_report.json. They don't change any more.
  * from Nov 2026: stock bought from the user's own Send to S2S + Send Home sheets (sheet_purchases.read_sheets), and
    sales / units sold / profit / cost of goods from SellerFuse's monthly breakdown (the FBA worker's "monthly", passed
    in by the server). A month SellerFuse hasn't got yet keeps its last saved figures.
Runs from its own worker in server.py (every 6 h).
Test:  python stock_report.py
"""
import json
from datetime import date, datetime
from pathlib import Path

import sheet_purchases as sp

ROOT = Path(__file__).parent
LAST = ROOT / "stock_report.json"
SNAPS = ROOT / "stock_report_snapshots.json"   # {"YYYY-MM": {"value": £, "at": iso}}
FROZEN_UNTIL = "2026-10"                       # the last month Invenno had (the user moved to SellerFuse on 10 Nov 2026)


def _load(p, default):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return default


def last():
    return _load(LAST, None)


def _next_month(d):
    return date(d.year + (d.month == 12), d.month % 12 + 1, 1)


def _sheet_buys():
    """Every stock buy on the two purchase sheets: date (export day), unit cost, qty."""
    data, note = sp.read_sheets()
    out = []
    for name in sp.SHEETS:
        for r in ((data["sheets"].get(name) or {}).get("rows") or []):
            day = sp._day(r.get(sp.DATE_COL))
            cost, qty = sp._num(r.get("Cost Price")), sp._num(r.get("Quantity"))
            if not day or cost is None or not qty or qty < 0:
                continue
            out.append({"date": str(day), "unit": round(cost, 2), "qty": int(qty)})
    return out, note


def _snapshot(month, at_amazon, pipeline_cost):
    snaps = _load(SNAPS, {})
    snaps[month] = {"value": round(at_amazon + pipeline_cost, 2), "atAmazon": round(at_amazon, 2),
                    "pipeline": round(pipeline_cost, 2), "at": datetime.now().isoformat(timespec="minutes")}
    SNAPS.write_text(json.dumps(snaps, indent=1), encoding="utf-8")
    return snaps


def build(fba=None, pipeline_cost=None, at_amazon=None):
    """fba: the FBA page data ("monthly" = SellerFuse's month-by-month figures; inventory.cost = stock at Amazon at cost).
    The server passes at_amazon and pipeline_cost from Cash position (cash.stock) so the two always agree (30 Oct 2026)."""
    today = date.today()
    this = today.strftime("%Y-%m")
    prev = last() or {}
    cached = {r["month"]: r for r in prev.get("months") or []}
    sf = {m["month"]: m for m in ((fba or {}).get("monthly") or []) if m.get("month")}
    buys, note = _sheet_buys()

    start = min(list(cached) + [this])
    months, m = [], date(int(start[:4]), int(start[5:7]), 1)
    while m.strftime("%Y-%m") <= this:
        months.append(m.strftime("%Y-%m"))
        m = _next_month(m)

    rows = []
    for k in months:
        c = cached.get(k) or {}
        if k <= FROZEN_UNTIL and c:
            rows.append(dict(c, source=c.get("source") or "invenno", partial=False))
            continue
        b = [p for p in buys if p["date"].startswith(k)]
        x = sf.get(k)
        if x:
            pl = {"sales": x["sales"], "unitsSold": x["unitsSold"], "orders": x["orders"], "profit": x["profit"],
                  "cogs": x["cogs"], "refunds": None, "cogsHow": "sellerfuse", "source": "sellerfuse"}
        else:   # SellerFuse not read (or hasn't got this month yet): keep what was saved
            pl = {f: c.get(f) for f in ("sales", "unitsSold", "orders", "profit", "cogs", "refunds", "cogsHow")}
            pl["source"] = c.get("source") if c else None
        rows.append(dict({f: (pl.get(f) or 0) for f in ("sales", "unitsSold", "orders", "profit", "cogs")},
                         month=k, spend=round(sum(p["unit"] * p["qty"] for p in b), 2), unitsBought=sum(p["qty"] for p in b),
                         purchases=len(b), refunds=pl.get("refunds"), cogsHow=pl.get("cogsHow") or "sellerfuse",
                         source=pl["source"], partial=k == this, plMissing=not x and not c))

    # Stock value at cost: the real figure now, saved as this month's snapshot, then worked backwards
    if at_amazon is None:
        at_amazon = ((fba or {}).get("inventory") or {}).get("cost")
    snaps = _snapshot(this, at_amazon, pipeline_cost or 0) if at_amazon is not None else _load(SNAPS, {})
    value = None
    for r in reversed(rows):
        s = snaps.get(r["month"])
        if s:
            value, r["stockValue"], r["valueHow"] = s["value"], s["value"], "actual"
        elif value is not None:
            r["stockValue"], r["valueHow"] = round(max(0.0, value), 2), "estimate"
        else:
            r["stockValue"], r["valueHow"] = None, None
        if value is not None:
            value = value - r["spend"] + r["cogs"]   # going back one month: undo this month's buys and sales

    out = {"updated": datetime.now().strftime("%Y-%m-%d %H:%M"), "months": rows, "now": snaps.get(this),
           "sellerfuse": bool(sf), "backfillPending": bool((fba or {}).get("backfillPending")), "sheetNote": note,
           "frozenUntil": FROZEN_UNTIL}
    LAST.write_text(json.dumps(out, indent=1), encoding="utf-8")
    return out


if __name__ == "__main__":
    fba = _load(ROOT / "fba_last.json", None)
    d = build(fba)
    print("SellerFuse:", d["sellerfuse"], "| back data pending:", d["backfillPending"], "|", d.get("sheetNote"))
    for r in d["months"]:
        print(r["month"], r.get("source"), "| bought", r["spend"], r["unitsBought"], "| sales", r["sales"], "sold", r["unitsSold"],
              "| cogs", r["cogs"], "| profit", r["profit"], "| stock", r["stockValue"], r["valueHow"])
