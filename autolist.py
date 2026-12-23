"""Send to S2S -> Amazon UK FBA offer + Source2Store parcel, Send Home -> Amazon UK FBA offer only: what Invenno did
for every new row on the user's two purchase sheets until 10 Nov 2026.

Why (10 Nov 2026): the user moved from Invenno to SellerFuse. SellerFuse only imports the sheet into its Purchase
Orders (no listings) and doesn't link to Source2Store, so every new row on the "Send to S2S" sheet (spreadsheet
YOUR_SEND_TO_PREP_SHEET_ID, tab "Pending Purchases") needed a listing and a portal parcel by hand.
The "Send Home" sheet (YOUR_SEND_HOME_SHEET_ID) gets the same Amazon step but no portal parcel
(user, 10 Nov 2026: "do the same with send home sheet as well, but with these, no need to add to prep portal").

For each new row (export date from START on), every EVERY_MIN minutes once switched on (state "live": true):
  1. SKU the Invenno way: ASIN-COST-DD/MM/YY-QTY (sheet_purchases.sku_of), dated by the export day.
  2. Amazon: skipped when the SKU is already there (Invenno may still be creating them until it's cancelled).
     Else Amazon's restrictions check (/listings/2021-08-01/restrictions): a gated item is still listed, like Invenno
     did (user, 10 Nov 2026: "List anyway, like Invenno"), and reported. Then putListingsItem (LISTING_OFFER_ONLY) on the
     existing ASIN with the product type from the catalog: new, AMAZON_EU, price = the sheet's Sale Price (the user:
     "Sale Price, repricer later", so prices are never touched afterwards), plus the offer settings Invenno used
     (max 3 per order, batteries required no, dangerous goods not applicable). A validation preview goes first.
  3. Send to S2S rows only. Source2Store (portal.source2store.co.uk ▸ Parcels ▸ Add Parcel ▸ Single) through the saved login source2store.py
     uses (its profile lock): ASIN, SKU, ASIN Quantity = Total Expected Units = qty, Unit Type Regular, Order Type
     "Amazon to Amazon". When the listing's issues say "Transparency protected" (code 18669, on this SKU or any of the
     user's SKUs on the ASIN): Is Gated + the Shared Note asking prep for pictures on Discord. No other notes.
     A gated row waits for Amazon to show the listing's issues (up to ISSUE_WAIT_H hours) so the note isn't missed.
     Rows already in the portal (s2s_gap's match, or on the portal's newest pages) are never added twice.
  4. After adding parcels the portal is read again (source2store.fetch) so s2s_gap.py shows 0.
  5. One Discord post per run that did something: what was listed and added, gated items, problems.

State: autolist_state.json {"live", "rows": {row key: {...}}} (Send Home keys start "home|")   Log: server.log ("Autolist: ...")
Dry run (creates nothing):  python autolist.py --dry-run [--sample N | --rows 790,813,h405]
  --sample N (or --rows; "h405" = Send Home row 405) treats the last N rows of each sheet (or those rows) as new, to show exactly what would be sent, with Amazon's
  validation preview and the portal form filled in but not submitted (screenshots in autolist_dryrun\\).
"""
import json
import re
import sys
import time
import urllib.parse
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path

import sheet_purchases as sp
import spapi

ROOT = Path(__file__).parent
STATE = ROOT / "autolist_state.json"
DRY_DIR = ROOT / "autolist_dryrun"
SELLER = spapi.load_env().get("SP_API_SELLER_ID", "")
MP = spapi.MARKETPLACE          # A1F83G8C2ARO7P, amazon.co.uk
SHEETS = {"Send to S2S": False, "Send Home": True}   # sheet -> home (Amazon offer only, no prep parcel)
START = date(2026, 11, 10)      # rows exported before the move to SellerFuse were Invenno's
EVERY_MIN = 15
SHEET_MAX_AGE_MIN = 10
ISSUE_WAIT_H = 3                # a gated row's parcel waits this long for Amazon to show the listing's issues
GIVE_UP_DAYS = 7                # a row that still isn't done after this many days is left alone
MAX_ORDER_QTY = 3               # what Invenno put on every offer
ORDER_TYPE = "Amazon to Amazon"
TRANSPARENCY_NOTE = ("This item needs Transparency ungating. Please send pictures of it on Discord "
                     "(including the Transparency code / T label on the box).")


# ---------- helpers ----------

def _load(p, default):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except Exception:
        return default


def load_state():
    st = _load(STATE, {})
    st.setdefault("live", False)
    st.setdefault("rows", {})
    return st


def save_state(st):
    STATE.write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")


def _now():
    return datetime.now().isoformat(timespec="minutes")


def _key(r):
    """Same key s2s_gap uses for a sheet row."""
    return f"{r.get('row')}|{str(r.get('ASIN') or '').strip().upper()}|{r.get('Quantity')}|{r.get('Cost Price')}"


def _sku_path(sku):
    return f"/listings/2021-08-01/items/{SELLER}/{urllib.parse.quote(sku, safe='')}"


def _transparency(issues):
    return any(str(i.get("code")) == "18669" or "transparency protected" in (i.get("message") or "").lower()
               for i in issues or [])


def get_listing(c, sku, data="summaries,issues"):
    """The listing for one of the user's SKUs, or None when Amazon doesn't have it."""
    try:
        return c.get(_sku_path(sku), {"marketplaceIds": MP, "includedData": data})
    except spapi.SPAPIError as e:
        if "returned 404" in str(e):
            return None
        raise


def asin_listings(c, asin):
    """Every SKU the user has on an ASIN, with its issues."""
    d = c.get(f"/listings/2021-08-01/items/{SELLER}", {"marketplaceIds": MP, "identifiers": asin, "identifiersType": "ASIN",
                                                       "includedData": "summaries,issues", "pageSize": 20})
    return d.get("items") or []


def restrictions(c, asin):
    """[(reasonCode, message)] when Amazon says the user can't list the ASIN new without approval, else []."""
    d = c.get("/listings/2021-08-01/restrictions", {"asin": asin, "sellerId": SELLER, "marketplaceIds": MP, "conditionType": "new_new"})
    return [(r.get("reasonCode"), r.get("message") or "") for x in d.get("restrictions") or [] for r in x.get("reasons") or []]


def product_type(c, asin):
    d = c.get(f"/catalog/2022-04-01/items/{asin}", {"marketplaceIds": MP, "includedData": "productTypes,summaries"})
    pt = ((d.get("productTypes") or [{}])[0]).get("productType")
    title = ((d.get("summaries") or [{}])[0]).get("itemName")
    return pt, title


def offer_body(ptype, asin, price):
    """The offer Invenno created on an existing ASIN (seen on its 10 Nov 2026 SKUs), priced at the sheet's Sale Price."""
    v = lambda x: [{"value": x, "marketplace_id": MP}]
    return {"productType": ptype, "requirements": "LISTING_OFFER_ONLY", "attributes": {
        "condition_type": v("new_new"),
        "merchant_suggested_asin": v(asin),
        "fulfillment_availability": [{"fulfillment_channel_code": "AMAZON_EU"}],
        "purchasable_offer": [{"currency": "GBP", "audience": "ALL", "marketplace_id": MP,
                               "our_price": [{"schedule": [{"value_with_tax": round(price, 2)}]}]}],
        "max_order_quantity": v(MAX_ORDER_QTY),
        "batteries_required": v(False),
        "supplier_declared_dg_hz_regulation": v("not_applicable"),
    }}


def put_offer(c, sku, body, preview=False):
    params = {"marketplaceIds": MP}
    if preview:
        params["mode"] = "VALIDATION_PREVIEW"
    return c.get(_sku_path(sku), params, body, method="PUT")


# ---------- the sheet ----------

def sheet_rows(fresh=True):
    """Both sheets' rows (fresh through the Apps Script when the saved copy is old). Returns ({sheet: rows}, note)."""
    data, note = _load(sp.LAST, {}), None
    age = datetime.now() - datetime.fromisoformat(data.get("at") or "2000-01-01T00:00")
    if fresh and age > timedelta(minutes=SHEET_MAX_AGE_MIN):
        data, note = sp.read_sheets()
    out = {name: ((data.get("sheets") or {}).get(name) or {}).get("rows") or [] for name in SHEETS}
    if any(rows and "Sale Price" not in rows[-1] for rows in out.values()):
        note = (note + "; " if note else "") + "the sheet script doesn't send Sale Price (needs v10 deployed)"
    return out, note


def plan_row(r, sheet="Send to S2S"):
    """What a sheet row is: ASIN, cost, qty, day, SKU options, Sale Price. None for rows that aren't purchases."""
    asin = str(r.get("ASIN") or "").strip().upper()
    cost, qty, day = sp._num(r.get("Cost Price")), sp._num(r.get("Quantity")), sp._day(r.get(sp.DATE_COL))
    if not re.fullmatch(r"[A-Z0-9]{10}", asin) or cost is None or not qty or qty <= 0 or not day:
        return None
    qty = int(qty)
    sale = sp._num(r.get("Sale Price")) if str(r.get("Sale Price") or "").strip() else None
    home = SHEETS[sheet]
    dest = "Me" if home else "Prep"
    # Invenno's SKU first when it processed the row (its PROCESSED day, then the export day), else the tagged SKU this
    # module makes. The day-after guess only when Invenno said so: two identical buys a day apart stay apart.
    opts = sp.sku_options(r, asin, cost, day, qty, dest)
    opts = [(d, s) for d, s in opts if d != day + timedelta(days=1) or d == opts[0][0]]
    skus = [s for _, s in opts]
    return {"key": ("home|" if home else "") + _key(r), "sheet": sheet, "home": home, "row": r.get("row"), "asin": asin, "cost": round(cost, 2), "qty": qty, "day": day.isoformat(),
            "sku": sp.sku_of(asin, cost, day, qty, sp.TAGS[dest]), "skuOptions": skus, "sale": sale,
            "title": (r.get("Product Name") or "").replace("&quot", '"').strip()[:120]}


def portal_counts(skus):
    """Parcels per SKU. A second parcel of one Invenno-style SKU can get ".1" on the end, which counts as the same SKU."""
    import s2s_gap
    cnt = Counter()
    for sku in skus:
        m = re.fullmatch(r"(.+)\.\d+", sku or "")
        cnt[m.group(1) if m and s2s_gap.INVENNO_SKU.match(m.group(1)) else sku] += 1
    return cnt


def claims(st, skip=()):
    """Parcels already spoken for by rows this module has handled: twin rows (same ASIN, cost, qty and day) share one
    SKU but each needs its own parcel. skip: rows being looked at afresh (a dry run), whose own claim doesn't count."""
    return Counter(r["parcelSku"] for k, r in st["rows"].items()
                   if k not in skip and r.get("parcel") in ("added", "in portal") and r.get("parcelSku"))


def in_portal(p, claimed):
    """Is this row already a Source2Store parcel nobody else has claimed? s2s_gap's matching: the exact SKU, or a
    parcel added by hand with its own SKU (ASIN + qty + cost). Claims the parcel it finds."""
    import s2s_gap
    s2s = _load(ROOT / "s2s_last.json", {})
    seen = _load(sp.SEEN, {})
    cnt = portal_counts(x.get("sku") for x in s2s.get("parcels") or [])
    for s in p["skuOptions"]:
        if max(cnt[s], 1 if (s in seen or f"{s}.1" in seen) else 0) > claimed[s]:
            claimed[s] += 1
            return s
    for x in s2s.get("parcels") or []:   # added by hand with its own SKU (e.g. 142.93.a2auk.prep.1)
        sku = x.get("sku") or ""
        if (sku and not claimed[sku] and not s2s_gap.INVENNO_SKU.match(sku) and x.get("asin") == p["asin"]
                and int(x.get("qty") or 0) == p["qty"]
                and (f"{p['cost']:.2f}" in sku or (x.get("cost") is not None and abs(x["cost"] - p["cost"]) < 0.005))
                and (x.get("added") or "9999") >= (date.fromisoformat(p["day"]) - timedelta(days=2)).isoformat()):
            claimed[sku] += 1
            return sku
    return None


# ---------- Amazon ----------

def amazon_step(c, p, rec, dry=False, sample=False):
    """Create the offer for one row (or find it). Fills rec: listing, sku, gated, transparency, issues, error."""
    if not sample:
        for s in p["skuOptions"]:
            got = get_listing(c, s)
            if got:
                rec.update({"listing": "exists", "sku": s, "issues": [i.get("message", "")[:160] for i in got.get("issues") or []]})
                if _transparency(got.get("issues")):
                    rec["transparency"] = True
                return
    rec["sku"] = p["sku"]
    gated = restrictions(c, p["asin"])
    if gated:
        rec["gated"] = [f"{code}: {msg}" for code, msg in gated]
        if any(code == "ASIN_NOT_FOUND" for code, _ in gated):
            rec.update({"listing": "failed", "error": "Amazon UK doesn't have this ASIN"})
            return
    try:   # Transparency already known from another of the user's SKUs on this ASIN
        if any(_transparency(it.get("issues")) for it in asin_listings(c, p["asin"])):
            rec["transparency"] = True
    except spapi.SPAPIError:
        pass
    if not p["sale"] or p["sale"] <= 0:
        rec.update({"listing": "failed", "error": "no Sale Price on the sheet row"})
        return
    ptype, title = product_type(c, p["asin"])
    if not ptype:
        rec.update({"listing": "failed", "error": "Amazon's catalog has no product type for this ASIN"})
        return
    body = offer_body(ptype, p["asin"], p["sale"])
    rec.update({"productType": ptype, "price": round(p["sale"], 2), "amazonTitle": title})
    pre = put_offer(c, p["sku"], body, preview=True)
    if pre.get("status") != "VALID":
        rec.update({"listing": "failed", "error": "Amazon's validation said: " + "; ".join(i.get("message", "") for i in pre.get("issues") or [])[:300]})
        return
    if dry:
        rec.update({"listing": "would create", "preview": "VALID", "body": body})
        return
    res = put_offer(c, p["sku"], body)
    if res.get("status") != "ACCEPTED":
        rec.update({"listing": "failed", "error": "Amazon didn't accept it: " + json.dumps(res.get("issues") or res)[:300]})
        return
    rec.update({"listing": "created", "listedAt": _now(), "submissionId": res.get("submissionId")})


def issues_step(c, rec, wait_s=0):
    """Read the new listing's issues (Amazon takes a minute or two). True once they're readable: for a gated item
    that means its gating issue has shown up, since that's where "Transparency protected" appears."""
    end = time.time() + wait_s
    while True:
        got = get_listing(c, rec["sku"])
        iss = (got or {}).get("issues") or []
        if got and got.get("summaries") and (iss or not rec.get("gated")):
            rec["issues"] = [i.get("message", "")[:160] for i in iss]
            rec["issuesRead"] = _now()
            if _transparency(iss):
                rec["transparency"] = True
            return True
        if time.time() >= end:
            return False
        time.sleep(30)


def ready_for_portal(rec):
    """Gated rows wait for the listing's issues (that's where Transparency shows) unless that's taking too long."""
    if rec.get("transparency") or not rec.get("gated") or rec.get("issuesRead") or rec.get("listing") in ("exists", "failed"):
        return True
    t = rec.get("listedAt") or rec.get("first")
    return bool(t) and datetime.now() - datetime.fromisoformat(t) > timedelta(hours=ISSUE_WAIT_H)


# ---------- Source2Store ----------

def portal_step(items, claimed, dry=False):
    """Add each item as a Single parcel. items: [{p, rec}]. Fills rec["parcel"] / ["parcelAt"] / ["error"].
    claimed: parcels per SKU other rows already own (twin rows share a SKU). dry: fill the form, screenshot it and
    close it without submitting."""
    import source2store as s2s
    from playwright.sync_api import sync_playwright
    if dry:
        DRY_DIR.mkdir(exist_ok=True)
    with s2s._lock, sync_playwright() as pw:
        ctx = s2s._ctx(pw, headless=True)
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            recent = Counter()
            for n in (1, 2):   # the newest parcels (All statuses): a last check against adding one twice
                page.goto(f"{s2s.BASE}/parcels?page={n}", wait_until="domcontentloaded")
                r = _wait_table(page, s2s)
                recent += portal_counts(s2s.parse_row("?", row)["sku"] for row in r["rows"])
            for it in items:
                p, rec = it["p"], it["rec"]
                if it.get("verifyOnly"):   # submitted on an earlier pass but not seen then: look again, never resend
                    if recent[rec["sku"]] > claimed[rec["sku"]]:
                        claimed[rec["sku"]] += 1
                        rec.update({"parcel": "added", "parcelSku": rec["sku"]})
                        rec.pop("error", None)
                    else:
                        rec.update({"parcel": "failed", "error": "the portal didn't confirm this parcel: check it's there (it's never sent twice)"})
                    continue
                if recent[rec["sku"]] > claimed[rec["sku"]] and not dry:
                    claimed[rec["sku"]] += 1
                    rec.update({"parcel": "in portal", "parcelSku": rec["sku"]})
                    continue
                try:
                    _fill_and_add(page, s2s, p, rec, dry)
                    if rec.get("parcel") == "added":
                        claimed[rec["sku"]] += 1
                except Exception as e:
                    rec.update({"parcel": "failed", "error": f"portal: {str(e)[:200]}"})
                    try:
                        page.keyboard.press("Escape")
                    except Exception:
                        pass
        finally:
            ctx.close()


def _wait_table(page, s2s):
    for _ in range(40):
        page.wait_for_timeout(500)
        if not s2s._on_parcels(page):
            raise s2s.NeedsLogin()
        r = page.evaluate(s2s.READ_JS)
        if r["total"] is not None and (r["rows"] or r["empty"] or r["total"] == 0):
            return r
    raise RuntimeError("the Source2Store parcels page didn't load")


def _newest(page, s2s):
    page.goto(f"{s2s.BASE}/parcels", wait_until="domcontentloaded")
    return portal_counts(s2s.parse_row("?", row)["sku"] for row in _wait_table(page, s2s)["rows"])


def _fill_and_add(page, s2s, p, rec, dry):
    before = _newest(page, s2s)[rec["sku"]]
    page.get_by_role("button", name="Add Parcel").first.click()
    dlg = page.locator("[role=dialog]")
    dlg.wait_for(timeout=15000)
    page.wait_for_timeout(500)
    dlg.locator("input[name=asin]").fill(p["asin"])
    combos = dlg.locator("[role=combobox]")
    if combos.nth(0).inner_text().strip() != "Regular":
        combos.nth(0).click()
        page.get_by_role("option", name="Regular", exact=True).click()
    if combos.nth(1).inner_text().strip() != ORDER_TYPE:
        combos.nth(1).click()
        page.get_by_role("option", name=ORDER_TYPE, exact=True).click()
        page.wait_for_timeout(300)
    dlg.locator("input[name=sku]").fill(rec["sku"])
    dlg.locator("input[name=asin_quantity]").fill(str(p["qty"]))
    dlg.locator("input[name=total_parcel_quantity]").fill(str(p["qty"]))
    if rec.get("transparency"):
        dlg.locator("textarea[name=shared_notes]").fill(TRANSPARENCY_NOTE)
        box = dlg.locator("input[name=is_gated]")
        try:
            box.check(timeout=3000)
        except Exception:
            box.check(force=True)
    page.wait_for_timeout(400)
    got = {"asin": dlg.locator("input[name=asin]").input_value(), "unit": combos.nth(0).inner_text().strip(),
           "order": combos.nth(1).inner_text().strip(), "sku": dlg.locator("input[name=sku]").input_value(),
           "asinQty": dlg.locator("input[name=asin_quantity]").input_value(),
           "units": dlg.locator("input[name=total_parcel_quantity]").input_value(),
           "sharedNotes": dlg.locator("textarea[name=shared_notes]").input_value(),
           "clientNotes": dlg.locator("textarea[name=client_notes]").input_value(),
           "gated": dlg.locator("input[name=is_gated]").is_checked(),
           "dangerous": dlg.locator("input[name=is_dangerous_goods]").is_checked()}
    want = {"asin": p["asin"], "unit": "Regular", "order": ORDER_TYPE, "sku": rec["sku"], "asinQty": str(p["qty"]),
            "units": str(p["qty"]), "sharedNotes": TRANSPARENCY_NOTE if rec.get("transparency") else "", "clientNotes": "",
            "gated": bool(rec.get("transparency")), "dangerous": False}
    rec["form"] = got
    if got != want:
        bad = {k: got[k] for k in want if got[k] != want[k]}
        raise RuntimeError(f"the form didn't take the values: {bad}")
    if dry:
        shot = DRY_DIR / f"row{p['row']}.png"
        dlg.screenshot(path=str(shot))
        rec.update({"parcel": "would add", "screenshot": str(shot)})
        page.keyboard.press("Escape")
        page.wait_for_timeout(500)
        return
    rec["parcelSubmitted"] = _now()   # never submitted twice, even if the check below fails
    dlg.get_by_role("button", name="Add Parcel", exact=True).click()
    for _ in range(40):   # the dialog closes once the portal has saved it
        page.wait_for_timeout(500)
        if not page.locator("[role=dialog]").count():
            break
    else:
        msg = page.locator("[role=dialog]").inner_text()[:200].replace("\n", " ")
        raise RuntimeError(f"the Add Parcel window didn't close: {msg}")
    for _ in range(12):   # the list can lag behind (10 and 11 Nov 2026: parcels were there, the reads missed them)
        page.wait_for_timeout(5000)
        if _newest(page, s2s)[rec["sku"]] > before:
            break
    else:
        raise RuntimeError("the parcel didn't show on the parcels page after adding it")
    rec.update({"parcel": "added", "parcelAt": _now(), "parcelSku": rec["sku"]})


# ---------- one run ----------

def finished(rec):
    """Listed (or already on Amazon) and, for Send to S2S rows, in the portal."""
    return rec.get("listing") in ("created", "exists") and (rec.get("home") or rec.get("parcel") in ("added", "in portal"))


def run(dry=False, sample=0, force=False, pick=None):
    """One pass over the sheet. Returns a summary; posts to Discord when something was listed, added or went wrong."""
    st = load_state()
    if not (st["live"] or dry or force):
        return {"live": False, "log": []}
    rowsets, note = sheet_rows()
    out = {"at": _now(), "dry": dry, "note": note, "rows": [], "log": []}
    c = spapi.Client(spapi.load_env())
    plans = [p for name, rows in rowsets.items() for p in (plan_row(r, name) for r in rows) if p]
    if pick:
        todo = [p for p in plans if ("h" if p["home"] else "") + str(p["row"]) in pick]
    elif sample:
        todo = [p for name in SHEETS for p in [q for q in plans if q["sheet"] == name][-sample:]]
    else:
        todo = [p for p in plans if date.fromisoformat(p["day"]) >= START]
    portal_queue = []
    claimed = claims(st, skip={p["key"] for p in todo} if (dry or sample or pick) else ())
    for p in todo:
        sample = sample or bool(pick)
        rec = {} if (dry or sample) else st["rows"].setdefault(p["key"], {"first": _now()})
        rec.setdefault("first", _now())
        rec.update({"row": p["row"], "sheet": p["sheet"], "home": p["home"], "asin": p["asin"], "qty": p["qty"],
                    "cost": p["cost"], "title": p["title"]})
        if finished(rec):
            continue
        if not (dry or sample) and datetime.now() - datetime.fromisoformat(rec["first"]) > timedelta(days=GIVE_UP_DAYS):
            continue   # reported when it went wrong; s2s_gap keeps flagging a missing parcel
        try:
            if rec.get("listing") not in ("created", "exists"):
                rec.pop("error", None)
                amazon_step(c, p, rec, dry=dry, sample=bool(sample))
            elif rec.get("listing") == "created" and not rec.get("issuesRead"):
                issues_step(c, rec)
        except Exception as e:
            rec.update({"listing": "failed", "error": f"Amazon: {str(e)[:250]}"})
            rec.setdefault("sku", p["sku"])
        if p["home"]:
            rec["parcel"] = "not needed (Send Home)"
        elif rec.get("parcel") not in ("added", "in portal"):
            hit = None if sample else in_portal(p, claimed)
            if hit:   # a parcel this module submitted that the portal now shows counts as added
                rec.update({"parcel": "added" if rec.get("parcelSubmitted") else "in portal", "parcelSku": hit})
                if str(rec.get("error") or "").startswith("portal:") or "didn't confirm" in str(rec.get("error") or ""):
                    rec.pop("error", None)
            elif rec.get("parcelSubmitted"):   # submitted once but not seen yet: look on the live portal, never resend
                portal_queue.append({"p": p, "rec": rec, "verifyOnly": True})
            else:
                portal_queue.append({"p": p, "rec": rec})
        out["rows"].append(rec)
    # a gated row's new listing: wait (up to 3 minutes in this run) for Amazon to show its issues
    if not dry:
        for it in portal_queue:
            rec = it["rec"]
            if rec.get("listing") == "created" and rec.get("gated") and not rec.get("issuesRead"):
                try:
                    issues_step(c, rec, wait_s=180)
                except Exception:
                    pass
    ready = [it for it in portal_queue if dry or it.get("verifyOnly") or ready_for_portal(it["rec"])]
    for it in portal_queue:
        if it not in ready:
            it["rec"]["parcel"] = "waiting for Amazon's listing check"
    if ready:
        try:
            portal_step(ready, claimed, dry=dry)
        except Exception as e:
            for it in ready:
                if it["rec"].get("parcel") not in ("added", "in portal", "would add"):
                    it["rec"].update({"parcel": "failed", "error": f"portal: {str(e)[:200]}"})
    added = [it["rec"] for it in ready if it["rec"].get("parcel") == "added"]
    if not dry and not sample:
        save_state(st)
        if added or any((it["rec"].get("parcelSubmitted") or "") >= out["at"] for it in ready):   # submitted this pass: the read s2s_gap.py uses
            try:
                import source2store
                source2store.fetch()
                sp.remember_portal()
            except Exception as e:
                out["log"].append(f"portal re-read failed: {str(e)[:150]}")
        posted = report(out["rows"], st)
        if posted:
            out["log"].append("posted to Discord")
            save_state(st)
    for rec in out["rows"]:
        if rec.get("listing") in ("created", "failed") or rec.get("parcel") in ("added", "failed"):
            out["log"].append(f"row {rec['row']} {rec.get('sku')}: listing {rec.get('listing')}, parcel {rec.get('parcel')}"
                              + (f" ({rec['error']})" if rec.get("error") else ""))
    return out


# ---------- Discord ----------

def report(recs, st):
    """One post per run about what's new: listed / added, gated, problems. Each thing is reported once."""
    import s2s_gap
    done, gated, probs = [], [], []
    for rec in recs:
        told = rec.setdefault("told", [])
        name = f"{'Home' if rec.get('home') else 'S2S'} · {rec['qty']} × {rec['title'][:55]} · `{rec.get('sku')}`"
        if finished(rec) and (rec.get("parcel") == "added" or rec.get("listing") == "created") and "done" not in told:
            bits = ["listed at £%.2f" % rec["price"] if rec.get("listing") == "created" and rec.get("price") else
                    "SKU already on Amazon" if rec.get("listing") == "exists" else "not listed"]
            bits.append("no prep parcel needed" if rec.get("home") else
                        "parcel added" if rec.get("parcel") == "added" else "parcel was already in the portal")
            if rec.get("transparency") and rec.get("parcel") == "added":
                bits.append("Is Gated + pictures note")
            done.append(f"• {name} ({', '.join(bits)})")
            told.append("done")
        if rec.get("gated") and rec.get("listing") == "created" and "gated" not in told:
            why = "Transparency" if rec.get("transparency") else rec["gated"][0].split(": ", 1)[-1][:90]
            gated.append(f"• {name}: {why}")
            told.append("gated")
        err = rec.get("error")
        if err and f"err:{err}" not in told:
            probs.append(f"• {name}: {err[:160]}")
            told.append(f"err:{err}")
    if not (done or gated or probs):
        return False
    parts = []
    if done:
        parts.append(f"🛒 **{len(done)} new purchase{'s' if len(done) != 1 else ''} set up** (S2S: Amazon offer + Source2Store parcel · Home: Amazon offer)\n" + "\n".join(done[:15]))
    if gated:
        parts.append("⛔ **Gated: listed but suppressed until you're approved**\n" + "\n".join(gated[:10]))
    if probs:
        parts.append("⚠️ **Needs a look** (add these by hand if they don't clear)\n" + "\n".join(probs[:10]))
    return s2s_gap._post("\n\n".join(parts))


# ---------- CLI ----------

def _print(out):
    print(json.dumps({k: out[k] for k in ("at", "dry", "note")}, ensure_ascii=False))
    for rec in out["rows"]:
        print(f"\n{rec['sheet']} row {rec['row']} · {rec['qty']} × {rec['title'][:70]}")
        print(f"  SKU {rec.get('sku')} · cost £{rec['cost']:.2f}"
              + (f" · price £{rec['price']:.2f}" if rec.get("price") else "")
              + (f" · type {rec['productType']}" if rec.get("productType") else ""))
        print(f"  Amazon: {rec.get('listing')}" + (f" (validation {rec['preview']})" if rec.get("preview") else ""))
        if rec.get("gated"):
            print(f"  gated: {rec['gated']}")
        if rec.get("transparency"):
            print("  Transparency: yes (Is Gated + Shared Note)")
        print(f"  Source2Store: {rec.get('parcel')}" + (f" · form {rec['form']}" if rec.get("form") else ""))
        if rec.get("error"):
            print(f"  error: {rec['error']}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    args = sys.argv[1:]
    n = int(args[args.index("--sample") + 1]) if "--sample" in args else 0
    rows = args[args.index("--rows") + 1].split(",") if "--rows" in args else None
    if "--dry-run" in args:
        _print(run(dry=True, sample=n, pick=rows))
    elif "--run" in args:   # one live pass even while the worker is off (used to verify a real row)
        _print(run(force=True))
    else:
        print(__doc__)
