"""Send to S2S -> Source2Store watch: every purchase on the "Send to S2S" sheet should become a portal parcel.

Why (user, 10 Nov 2026): Invenno silently stopped sending purchases to the prep centre on 6 Nov 2026 after 21:03,
and 34 parcels (about £10.6k at cost) were missing from the portal for four days before anyone noticed.
The same day the user moved from Invenno to SellerFuse,
and SellerFuse doesn't link to Source2Store, so from 10 Nov 2026 every Send to S2S row is added to the portal by
hand (Add Parcel, SKU / ASIN / qty as on Amazon). This watch says which rows still need adding.

How it works (no logins, reads files the Command Centre already keeps):
  * sheet rows: sheet_purchases_last.json, sheet "Send to S2S" only (Send Home never goes to the prep centre).
    run() re-reads the sheet through the Apps Script when the saved copy is over 20 minutes old.
  * portal parcels: s2s_last.json (open now) + s2s_seen.json (every SKU the portal has ever shown open).
  * a row is matched by the SKU Invenno gives it (ASIN-COST-DD/MM/YY-QTY, sheet_purchases.sku_of / _days) or, for a
    parcel the user added by hand (SKU like 142.93.a2auk.prep.1), by ASIN + qty + cost. A hand-added parcel covers one row.
  * a row is late when the last portal read is GRACE_HOURS after it reached the sheet and the portal still hasn't got
    it, so a stale portal read never raises a false alarm. "Reached the sheet" = Invenno's PROCESSED time while Invenno
    still reads the sheet, else when this watch first saw the row (s2s_gap_state.json "firstSeen").
Shown on the Purchases page (/api/purchases "s2sGap"), on the must-action list (nag.py) and posted once to
#purchase-alerts (PURCHASE_WEBHOOK_URL) when a gap starts, plus once when it clears.
State: s2s_gap_state.json      Test: python s2s_gap.py
"""
import json
import re
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import sheet_purchases as sp
from spapi import load_env, uk_offset

ROOT = Path(__file__).parent
STATE = ROOT / "s2s_gap_state.json"
SHEET = "Send to S2S"
GRACE_HOURS = 6          # time to add a new row by hand before it's flagged; the portal is read every 3 hours
LOOKBACK_DAYS = 21
SHEET_MAX_AGE_MIN = 20
INVENNO_SKU = re.compile(r"^[A-Z0-9]{10}-\d+\.\d{2}-\d\d/\d\d/\d\d-(?:(?:prep|home)-)?\d+$")   # + autolist's -prep-/-home-


def _load(p, default):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except Exception:
        return default


def _local(t_utc):
    """UTC datetime -> UK local naive (the portal read time is local)."""
    return (t_utc + uk_offset(t_utc)).replace(tzinfo=None)


def _row_key(r):
    return f"{r.get('row')}|{str(r.get('ASIN') or '').strip().upper()}|{r.get('Quantity')}|{r.get('Cost Price')}"


def _taken_in(r, day, first_seen=None):
    """When the row reached the sheet (UK local): Invenno's PROCESSED time while Invenno still reads the sheet, else when
    this watch first saw it (run() records that), else the end of the export day (rows from before the watch)."""
    m = re.search(r"PROCESSED:\s*(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})", str(r.get("Invenno Status") or ""))
    if m:
        return _local(datetime.fromisoformat(m.group(1)).replace(tzinfo=timezone.utc))
    seen = (first_seen or {}).get(_row_key(r))
    if seen:
        return datetime.fromisoformat(seen)
    return _local(datetime(day.year, day.month, day.day, 23, 59, tzinfo=timezone.utc))


def check(sheet=None, s2s=None, seen=None, now=None):
    """Compare the sheet with the portal. Pure: reads the saved files unless they're passed in (tests pass them)."""
    now = now or datetime.now()
    sheet = sheet if sheet is not None else _load(sp.LAST, {})
    s2s = s2s if s2s is not None else _load(ROOT / "s2s_last.json", {})
    seen = seen if seen is not None else _load(sp.SEEN, {})
    portal_at = s2s.get("updated")
    out = {"checked": now.isoformat(timespec="minutes"), "portalAt": portal_at, "sheetAt": sheet.get("at"),
           "missing": [], "handAdded": [], "waiting": 0, "count": 0, "units": 0, "value": 0.0, "key": None}
    rows = ((sheet.get("sheets") or {}).get(SHEET) or {}).get("rows") or []
    if not portal_at or not rows:
        out["error"] = "no portal read yet" if not portal_at else "no Send to S2S rows read yet"
        return out
    portal_at = datetime.fromisoformat(portal_at)

    # every parcel the portal has shown: Invenno SKUs (exact) and hand-made ones (by ASIN + qty + cost, used once)
    open_parcels = s2s.get("parcels") or []
    exact = set(seen) | {p["sku"] for p in open_parcels if p.get("sku")}
    hand = {}
    for p in open_parcels:
        if p.get("sku") and not INVENNO_SKU.match(p["sku"]):
            hand[p["sku"]] = {"sku": p["sku"], "asin": p.get("asin"), "qty": p.get("qty"), "cost": p.get("cost"),
                              "added": p.get("added")}
    for sku, s in seen.items():
        if sku not in hand and not INVENNO_SKU.match(sku) and s.get("asin"):
            hand[sku] = {"sku": sku, "asin": s.get("asin"), "qty": s.get("qty"), "cost": None, "added": s.get("added") or s.get("first")}
    used = set()
    # Invenno's own SKU for a row, when the last good Invenno read has it (its date can be the day after the export)
    inv_skus = {}
    for ip in (_load(sp.INV_LAST, {}) or {}).get("purchases") or []:
        if ip.get("sku") and INVENNO_SKU.match(ip["sku"]):
            parts = ip["sku"].split("-")
            inv_skus.setdefault((parts[0], parts[1], int(parts[-1])), []).append(ip["sku"])

    # the portal history (s2s_seen.json) starts on its first day: older rows may have completed unseen
    start = min((s.get("first") for s in seen.values() if s.get("first")), default=None)
    floor = max(now.date() - timedelta(days=LOOKBACK_DAYS),
                (date.fromisoformat(start) + timedelta(days=1)) if start else now.date() - timedelta(days=3))
    last_ok = None
    first_seen = _load(STATE, {}).get("firstSeen") or {}
    for r in rows:
        day = sp._day(r.get(sp.DATE_COL))
        cost, qty = sp._num(r.get("Cost Price")), int(sp._num(r.get("Quantity")) or 0)
        asin = str(r.get("ASIN") or "").strip().upper()
        if not day or day < floor or not qty or cost is None or not asin:
            continue
        taken = _taken_in(r, day, first_seen)
        skus = [s for _, s in sp.sku_options(r, asin, cost, day, qty, "Prep")]
        known = [k for k in inv_skus.get((asin, f"{cost:.2f}", qty), []) if k in skus]
        if known:
            skus = known + [k for k in skus if k not in known]
        item = {"row": r.get("row"), "date": day.isoformat(), "takenIn": taken.isoformat(timespec="minutes"),
                "sku": skus[0], "skuSure": bool(known) or "PROCESSED" in str(r.get("Invenno Status") or ""), "asin": asin, "title": (r.get("Product Name") or "").replace("&quot", '"').strip()[:140],
                "qty": qty, "cost": round(cost, 2), "value": round(cost * qty, 2)}
        if any(s in exact for s in skus):
            if not last_ok or item["takenIn"] >= last_ok["takenIn"]:   # ties: the later sheet row
                last_ok = item
            continue
        c = f"{cost:.2f}"
        h = next((h for k, h in hand.items() if k not in used and h["asin"] == asin and int(h.get("qty") or 0) == qty
                  and (c in k or (h.get("cost") is not None and abs(h["cost"] - cost) < 0.005))
                  and (h.get("added") or "9999") >= (day - timedelta(days=2)).isoformat()), None)
        if h:
            used.add(h["sku"])
            out["handAdded"].append(dict(item, portalSku=h["sku"]))
            continue
        if portal_at - taken >= timedelta(hours=GRACE_HOURS):
            out["missing"].append(item)
        else:
            out["waiting"] += 1
    m = out["missing"]
    if m:
        first = min(x["takenIn"] for x in m)
        out.update({"count": len(m), "units": sum(x["qty"] for x in m), "value": round(sum(x["value"] for x in m), 2),
                    "since": first, "key": "s2s:" + first, "lateSince": (datetime.fromisoformat(first) + timedelta(hours=GRACE_HOURS)).isoformat(timespec="minutes")})
    if last_ok:
        out["lastSent"] = {k: last_ok[k] for k in ("takenIn", "title", "sku", "qty")}
    return out


def _when(iso):
    """6 Nov 21:03, or just 6 Nov when the time is the end-of-day stand-in (older rows lose Invenno's exact time)."""
    d = datetime.fromisoformat(iso)
    return f"{d.day} {d.strftime('%b')}" + ("" if d.strftime("%H:%M") == "23:59" else f" {d.strftime('%H:%M')}")


def _units(n):
    return f"{n} unit{'s' if n != 1 else ''}"


def nag_item(gap=None):
    """The must-action list entry while a gap is open (nag._candidates adds it), else None."""
    gap = gap if gap is not None else check()
    if not gap.get("count"):
        return None
    n = gap["count"]
    return {"key": episode_key(gap), "kind": "alert", "source": "system", "trusted": True,
            "title": f"Add {n} purchase{'s' if n != 1 else ''} to the Source2Store portal (on your Send to S2S sheet since {_when(gap['since'])})",
            "who": "Send to S2S → Source2Store", "account": "", "subject": "", "link": "/#purchases", "linkLabel": "See the list",
            "note": (f"{_units(gap['units'])} (£{gap['value']:,.2f} at cost) from your Send to S2S sheet aren't in the portal yet. "
                     "SellerFuse doesn't send purchases to Source2Store, so add each one by hand (Add Parcel) with the SKU, "
                     "ASIN and quantity as on Amazon."),
            "due": gap["lateSince"], "timed": True}


def _post(text):
    env = load_env()   # #purchase-alerts when it's set up, else the urgent channel the must-action popups post to
    url = next((u for u in (env.get("PURCHASE_WEBHOOK_URL", ""), env.get("URGENT_WEBHOOK_URL", ""))
                if u.startswith("https://discord.com/api/webhooks/")), "")
    if not url:
        return False
    body = {"content": text[:1990], "allowed_mentions": {"parse": []}}
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "User-Agent": "CommandCentre/1.0"})
    urllib.request.urlopen(req, timeout=20).read()
    return True


def alert(gap):
    """One gap = one episode: a Discord post when it starts and one when it clears, however the oldest missing row
    changes in between (the user adding parcels by hand). Returns what was posted."""
    st = _load(STATE, {})
    st.setdefault("history", [])
    ep = st.get("episode")
    if gap.get("count") and not ep:
        lines = [f"• {x['qty']} × {x['title'][:60]} ({_when(x['date'] + 'T23:59')})" for x in gap["missing"][:12]]
        more = gap["count"] - len(lines)
        text = (f"📦 **{gap['count']} purchase{'s' if gap['count'] != 1 else ''} to add to Source2Store by hand** "
                f"({_units(gap['units'])}, £{gap['value']:,.2f} at cost) from your Send to S2S sheet since {_when(gap['since'])}:"
                + "\n" + "\n".join(lines) + (f"\n…and {more} more" if more > 0 else "")
                + "\nSellerFuse doesn't send purchases to the portal, so add each one (Add Parcel) with the SKU, ASIN and qty as on Amazon."
                  " Full list with SKUs on the Command Centre Purchases page.")
        if _post(text):
            st["episode"] = {"key": gap["key"], "at": datetime.now().isoformat(timespec="minutes"), "count": gap["count"]}
            STATE.write_text(json.dumps(st), encoding="utf-8")
            return "gap"
    elif not gap.get("count") and ep and not gap.get("error"):
        if _post("✅ Every purchase on your Send to S2S sheet is in the Source2Store portal now."):
            st["history"] = (st["history"] + [dict(ep, cleared=datetime.now().isoformat(timespec="minutes"))])[-30:]
            st["episode"] = None
            STATE.write_text(json.dumps(st), encoding="utf-8")
            return "cleared"
    return None


def episode_key(gap):
    """The must-action key for this gap: fixed for the whole episode, so a Done press sticks while the list shrinks."""
    ep = _load(STATE, {}).get("episode")
    return (ep or {}).get("key") or gap.get("key")


def _note_first_seen(data):
    """Save when each Send to S2S row was first read (UK local), for rows Invenno doesn't stamp PROCESSED any more.
    Kept for LOOKBACK_DAYS + a week."""
    rows = ((data.get("sheets") or {}).get(SHEET) or {}).get("rows") or []
    if not rows:
        return
    st = _load(STATE, {})
    fs = st.get("firstSeen") or {}
    now = datetime.now().isoformat(timespec="minutes")
    keep = (datetime.now() - timedelta(days=LOOKBACK_DAYS + 7)).isoformat()
    changed = False
    floor = date.today() - timedelta(days=LOOKBACK_DAYS)
    for r in rows:
        day = sp._day(r.get(sp.DATE_COL))
        if not day or day < floor:
            continue
        k = _row_key(r)
        if k not in fs:
            fs[k] = now
            changed = True
    old = [k for k, v in fs.items() if v < keep]
    for k in old:
        del fs[k]
    if changed or old:
        st["firstSeen"] = fs
        STATE.write_text(json.dumps(st), encoding="utf-8")


def run():
    """Worker step (server.nag_worker, every 10 minutes): fresh sheet rows if the saved copy is old, check, alert."""
    errors = []
    data = _load(sp.LAST, {})
    try:
        age = datetime.now() - datetime.fromisoformat(data.get("at") or "2000-01-01T00:00")
        if age > timedelta(minutes=SHEET_MAX_AGE_MIN):
            data, note = sp.read_sheets()
            if note:
                errors.append(note)
    except Exception as e:
        errors.append(f"Send to S2S sheet: {e}")
    try:
        sp.remember_portal()
    except Exception as e:
        errors.append(f"Source2Store history: {e}")
    try:
        _note_first_seen(data)
    except Exception as e:
        errors.append(f"first-seen times: {e}")
    gap = check()
    try:
        gap["posted"] = alert(gap)
    except Exception as e:
        errors.append(f"Discord alert: {e}")
    gap["errors"] = errors
    return gap


if __name__ == "__main__":
    g = check()
    print(json.dumps({k: g.get(k) for k in ("checked", "portalAt", "sheetAt", "count", "units", "value", "since", "lateSince",
                                            "waiting", "key", "lastSent", "error")}, indent=1, ensure_ascii=False))
    for x in g["missing"]:
        print("MISSING", x["row"], x["takenIn"], x["sku"], x["qty"], x["value"], x["title"][:45])
    for x in g["handAdded"]:
        print("HAND", x["row"], x["sku"], "->", x["portalSku"])
