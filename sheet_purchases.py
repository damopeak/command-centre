"""Second source for stock buys when Invenno is logged out or down (user, 22 Oct 2026: "do I need to login to
Invenno anymore?").

Every stock buy is logged on one of two Google Sheets that export into Invenno: "Send to S2S" (to the prep centre)
and "Send Home". The Purchases Tracker sheet's Apps Script (purchases_sheet_script.gs v8, action "purchases") reads
both, read only, and fetch() turns the rows into the same purchase dicts purchases.fetch_invenno() makes:
  * the SKU is rebuilt the way Invenno writes it (ASIN-COST-DD/MM/YY-QTY), so the Source2Store portal, Amazon
    shipments and FBA stock all find the purchase by it
  * prep status from the last Source2Store portal read (s2s_last.json). A parcel the portal showed open before
    (s2s_seen.json) or that Invenno had (invenno_purchases_last.json) and that isn't open any more is Complete
  * units sent to Amazon from SP-API shipments (amzops_last.json), live units from FBA stock (amz_last.json)
  * the purchase id from the last Invenno read where the same purchase is found, so notes and Done ticks stay put
The last good sheet read is kept in sheet_purchases_last.json for when the script can't be reached either.
Test:  python sheet_purchases.py
"""
import json
import re
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from spapi import load_env, uk_offset

ROOT = Path(__file__).parent
LAST = ROOT / "sheet_purchases_last.json"
INV_LAST = ROOT / "invenno_purchases_last.json"   # purchases.fetch_invenno() from the last time Invenno answered
SEEN = ROOT / "s2s_seen.json"                     # every SKU the portal has shown open: {sku: {first, last, status, qty}}
SHEETS = {"Send to S2S": "Prep", "Send Home": "Me"}
DATE_COL = "Export Date (UTC yyyy-mm-dd)"
PORTAL_STATUS = {"Prepping": "In Progress"}       # portal word -> the Invenno parcel status purchases.stage_of knows
EU_AMAZON = re.compile(r"amazon\.(de|fr|it|es|nl|pl|se|com\.be)\b", re.I)


def _load(p, default):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return default


def _num(v):
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(re.sub(r"[^\d.\-]", "", str(v).replace(",", "")))
    except ValueError:
        return None


def _day(v):
    s = str(v or "").strip()[:10]
    for f in ("%Y-%m-%d", "%d/%m/%Y", "%d/%m/%y"):
        try:
            return datetime.strptime(s, f).date()
        except ValueError:
            pass
    return None


TAGS = {"Prep": "prep", "Me": "home"}   # the Command Centre's own SKUs say where the stock went (user, 10 Nov 2026)
TAGGED_FROM = date(2026, 11, 10)        # autolist.py makes the SKUs from this export day on


def sku_of(asin, cost, day, qty, tag=None):
    """Invenno's SKU for a purchase: B004E1SLES-8.99-21/10/26-100. The ones autolist.py makes (from 10 Nov 2026) have
    -prep (Send to S2S) or -home (Send Home) after the date: B0DMRV5S9D-64.15-10/11/26-prep-2."""
    return f"{asin}-{cost:.2f}-{day.strftime('%d/%m/%y')}-" + (f"{tag}-" if tag else "") + str(qty)


def sku_options(r, asin, cost, day, qty, dest):
    """[(day, SKU)] a sheet row's purchase may be under, likeliest first: Invenno's own (untagged) SKU when Invenno
    processed the row, else, from TAGGED_FROM on, the tagged SKU autolist.py makes, then Invenno's guesses."""
    inv = [(d, sku_of(asin, cost, d, qty)) for d in _days(r, day)]
    if day < TAGGED_FROM:
        return inv
    tagged = (day, sku_of(asin, cost, day, qty, TAGS[dest]))
    return inv + [tagged] if "PROCESSED" in str(r.get("Invenno Status") or "") else [tagged] + inv


def _days(r, day):
    """Days Invenno may have put in the SKU, likeliest first. It dates a purchase by the UK day it imported the row:
    usually the export day, the next one when it went in late (exported 21 Oct UTC, "PROCESSED: 2026-10-22T00:03Z"
    = SKU 22/10/26). Older rows only say "SKIPPED: NOT_CURRENT_DAY", so the export day and the day after are tried."""
    out = []
    m = re.search(r"PROCESSED:\s*(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})", str(r.get("Invenno Status") or ""))
    if m:
        t = datetime.fromisoformat(m.group(1)).replace(tzinfo=timezone.utc)
        out.append((t + uk_offset(t)).date())
    return out + [d for d in (day, day + timedelta(days=1)) if d not in out]


def save_invenno(purchases):
    """Called by purchases.build after every good Invenno read: the fallback reuses its ids and parcel history."""
    INV_LAST.write_text(json.dumps({"at": datetime.now().isoformat(timespec="minutes"), "purchases": purchases},
                                   ensure_ascii=False), encoding="utf-8")


def remember_portal():
    """Add the latest Source2Store read to s2s_seen.json (cheap, run on every purchases refresh). A parcel that was open
    and then drops off the open list was completed, which is how prep status is known without Invenno."""
    import source2store
    s2s = source2store.last() or {}
    at = (s2s.get("updated") or "")[:10]
    if not at:
        return _load(SEEN, {})
    seen = _load(SEEN, {})
    for p in s2s.get("parcels") or []:
        if p.get("sku"):
            s = seen.setdefault(p["sku"], {"first": at})
            s.update({"last": at, "status": p["status"], "qty": p.get("qty"), "received": p.get("received"),
                      # s2s_gap.py matches parcels the user adds by hand (SKU like 142.93.a2auk.prep.1) by ASIN + cost + qty
                      "asin": p.get("asin"), "added": p.get("added"), "viaInvenno": p.get("viaInvenno")})
    SEEN.write_text(json.dumps(seen, ensure_ascii=False), encoding="utf-8")
    return seen


def read_sheets():
    """Both sheets' rows through the Apps Script: (data, note). note says when the saved copy had to be used."""
    env = load_env()
    url, token = env.get("SHEET_WEBHOOK_URL", ""), env.get("SHEET_WEBHOOK_TOKEN", "")
    try:
        if not url.startswith("https://script.google.com/") or not token:
            raise RuntimeError("SHEET_WEBHOOK_URL and SHEET_WEBHOOK_TOKEN are missing from .env")
        req = urllib.request.Request(url, data=json.dumps({"token": token, "action": "purchases"}).encode(), method="POST",
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=120) as r:
            res = json.loads(r.read().decode() or "{}")
        if not res.get("sheets"):
            # a script older than v8 doesn't know the action: it answers like a normal sync with nothing in it
            raise RuntimeError("the sheet script needs updating to v8 (paste purchases_sheet_script.gs and deploy a new version)"
                               if res.get("ok") else f"the sheet script said {res.get('error') or 'nothing'}")
        data = {"at": datetime.now().isoformat(timespec="minutes"), "sheets": res["sheets"]}
        LAST.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return data, None
    except Exception as e:
        old = _load(LAST, None)
        if not old:
            raise RuntimeError(f"Couldn't read your purchase sheets: {e}") from e
        return old, f"Couldn't read the sheets just now ({str(e)[:140]}), so this is the copy from {old['at'].replace('T', ' ')}"


def fetch(days=None):
    """Purchases from the two sheets in fetch_invenno()'s shape (only the last `days` days when given).
    Returns (purchases, info) where info says what was read and from when."""
    import tracker
    data, note = read_sheets()
    seen = remember_portal()
    import source2store
    s2s = source2store.last() or {}
    open_by = {}
    for p in s2s.get("parcels") or []:
        if p.get("sku"):
            open_by.setdefault(p["sku"], p)
            if p["sku"].count(".") > 1:   # a second parcel for one SKU gets ".1" on the end (B001Q1HPGE-19.17-16/07/26-8.1)
                open_by.setdefault(p["sku"].rsplit(".", 1)[0], p)
    ships = tracker._ship_index()   # SKU -> units sent to / received by Amazon
    live_by = {}
    for r in ((_load(ROOT / "amz_last.json", {}).get("stock") or {}).get("rows") or []):
        live_by[r.get("asin")] = live_by.get(r.get("asin"), 0) + (r.get("available") or 0)
    inv_old = (_load(INV_LAST, {}) or {}).get("purchases") or []
    known = set(open_by) | set(seen) | set(ships) | {p.get("sku") for p in inv_old}
    used = set()

    def cached(asin, cost, day, qty, sku):
        """The same purchase in the last Invenno read: same SKU, or same ASIN, cost and qty a day either side."""
        best = None
        for p in inv_old:
            if p["id"] in used or p.get("asin") != asin or (p.get("qty") or 0) != qty:
                continue
            if p.get("sku") == sku:
                best = p
                break
            if abs((p.get("unit") or 0) - cost) <= .01 and abs((date.fromisoformat(p["date"]) - day).days) <= 1:
                best = best or p
        if best:
            used.add(best["id"])
        return best

    cutoff = str(date.today() - timedelta(days=days)) if days else ""
    out, counts = [], {}
    for name, dest in SHEETS.items():
        rows = ((data["sheets"].get(name) or {}).get("rows") or [])
        counts[name] = 0
        for r in rows:
            asin = str(r.get("ASIN") or "").strip().upper()
            cost, qty, day = _num(r.get("Cost Price")), _num(r.get("Quantity")), _day(r.get(DATE_COL))
            if not re.fullmatch(r"[A-Z0-9]{10}", asin) or cost is None or not qty or qty < 0 or not day or str(day) < cutoff:
                continue
            qty = int(qty)
            options = sku_options(r, asin, cost, day, qty, dest)
            day, sku = next((o for o in options if o[1] in known), options[0])
            old = cached(asin, cost, day, qty, sku) or {}
            sku = old.get("sku") or sku   # Invenno's own spelling wins when it's known
            ship = ships.get(sku) or {}
            sent = ship.get("sent") or 0
            p = {"id": old.get("id") or str(r.get("Invenno Row ID") or "").strip() or f"{'s2s' if dest == 'Prep' else 'home'}-row{r.get('row')}",
                 "date": str(day), "asin": asin, "title": old.get("title") or str(r.get("Product Name") or ""),
                 "sku": sku, "s2sSku": None, "friendlyId": old.get("friendlyId"), "sheet": name, "hasParcel": False,
                 "image": str(r.get("Image URL") or "") or old.get("image"), "brand": str(r.get("Brand") or "") or old.get("brand"),
                 "qty": qty, "unit": round(cost, 2),
                 "a2a": old["a2a"] if "a2a" in old else bool(EU_AMAZON.search(str(r.get("Source URL") or ""))),
                 "delivered": bool(old.get("delivered")), "deliveredQty": old.get("deliveredQty") or 0,
                 "prepStatus": None, "received": 0, "prepped": 0, "missing": False, "leftToPrep": None,
                 "prepDelivered": old.get("prepDelivered"), "prepUpdated": None,
                 "sent": max(sent, old.get("sent") or 0), "live": live_by.get(asin, 0), "dest": dest,
                 "from": "sheet", "sheetStatus": str(r.get("Invenno Status") or "")}
            if dest == "Prep":
                parcel, was = open_by.get(sku), seen.get(sku)
                if parcel:   # open at Source2Store now
                    st = parcel["status"]
                    got = parcel["received"] if parcel.get("received") is not None else (0 if st == "In Transit" else parcel.get("qty") or qty)
                    p.update({"prepStatus": PORTAL_STATUS.get(st, st), "received": got, "hasParcel": True, "s2sSku": sku,
                              "missing": st == "Needs Attention" and got < (parcel.get("qty") or qty)})
                elif was and was.get("removed") and not p["sent"]:
                    # deleted from the portal because the order was cancelled (cancel_cleanup.py), not completed by prep
                    p.update({"prepStatus": "Cancelled", "s2sSku": sku, "prepUpdated": was["removed"][:10]})
                elif was or old.get("hasParcel") or p["sent"]:
                    # was open (or Invenno had a parcel, or units already went to Amazon) and isn't now: prep finished it
                    p.update({"prepStatus": "Complete", "received": qty, "prepped": qty, "hasParcel": True, "s2sSku": sku,
                              "prepUpdated": (was or {}).get("last") or old.get("prepUpdated")})
            out.append(p)
            counts[name] += 1
    info = {"source": "sheets", "at": data["at"], "note": note, "counts": counts,
            "portal": (s2s.get("updated") or "").replace("T", " ") or None,
            "invennoCopy": ((_load(INV_LAST, {}) or {}).get("at") or "").replace("T", " ") or None}
    return out, info


if __name__ == "__main__":
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    ps, info = fetch(days=45)
    print(json.dumps(info, indent=1))
    from collections import Counter
    print(Counter((p["dest"], p["prepStatus"]) for p in ps))
    for p in ps[-15:]:
        print(p["date"], p["dest"], p["sku"], p["prepStatus"], p["received"], p["sent"], p["live"], p["title"][:40])
