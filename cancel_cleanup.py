"""Cancelled stock orders -> off the Source2Store portal and out of Seller Central.

User, 17 Nov 2026: "if my order gets cancelled, please remove it from portal and delete from seller central and mark as
cancelled on order tracker". The order tracker (Purchases page + the Purchases Tracker sheet's Stage column) already
shows a cancelled order as Cancelled; this does the other two, and only when it's certain:

  FULL  every unit on the SKU's purchase-sheet rows is covered by cancelled orders (the order card's purchase row,
        card.inv, is that row) -> the open portal parcel is deleted (Send to S2S rows; In Transit with nothing
        received) and the SKU is deleted in Seller Central (only a SKU autolist made, with no FBA stock or inbound units).
  PART  some units stay (another row or another order on the same SKU, or the order was part of a bigger row): the SKU
        stays, and the one open parcel on it is lowered to the units still expected (edit form: ASIN quantity + total
        units; user, 17 Nov 2026 "Yes, automate it"), unless prep already has more than that or several parcels share
        the SKU (then the Purchases / Prep pages keep their "change the parcel to N" advice).

Only orders cancelled in the last LOOKBACK_DAYS, and only one-per-purchase SKUs (ASIN-COST-DATE-[prep|home-]QTY, made by
Invenno or autolist). A SKU is looked at again when another order on it is cancelled later (a part-cancel can become full).
A failed step is retried after 6 hours.
After a clean-up: s2s_seen.json marks the SKU "removed" (so sheet_purchases doesn't call the vanished parcel Complete),
autolist's row record gets "cancelled", and one message goes to #purchase-alerts.
State: cancel_cleanup_state.json {"done": {sku: {...}}}.   Log: server.log ("Cancel clean-up: ...").
Run: python cancel_cleanup.py            what it would do (changes nothing)
     python cancel_cleanup.py --run [--sku SKU]
"""
import json
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path

import autolist
import sheet_purchases as sp
import spapi

ROOT = Path(__file__).parent
STATE = ROOT / "cancel_cleanup_state.json"
CARDS = ROOT / "purchases_last.json"
LOOKBACK_DAYS = 30
CONFIRM = re.compile(r"^\s*(delete|confirm|yes|remove|continue)\b", re.I)
SKU_RE = re.compile(r"^[A-Z0-9]{10}-\d+\.\d{2}-\d\d/\d\d/\d\d-(?:(?:prep|home)-)?\d+$")   # one purchase row's SKU (Invenno or autolist)


def _load(p, default):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return default


def _now():
    return datetime.now().isoformat(timespec="minutes")


def plan(cards=None, state=None, done=None):
    """[{sku, verdict: full|part|skip, why, recs, cards, parcel}] for every recent cancelled stock order on an autolist SKU."""
    cards = cards if cards is not None else (_load(CARDS, {}).get("cards") or [])
    recs = (state if state is not None else autolist.load_state()).get("rows") or {}
    done = done if done is not None else (_load(STATE, {}).get("done") or {})
    s2s = _load(ROOT / "s2s_last.json", {})
    since = (datetime.now() - timedelta(days=LOOKBACK_DAYS)).isoformat()
    by_sku = {}
    for c in cards:
        inv = c.get("inv") or {}
        when = (c.get("events") or {}).get("cancelled") or ""
        if c.get("cancelled") and not c.get("personal") and inv.get("sku") and when >= since:
            by_sku.setdefault(inv["sku"], []).append(c)
    # every purchase-sheet row the Purchases page knows (each one is some card's inv, with or without an order email)
    purchases = {}
    for c in cards:
        inv = c.get("inv") or {}
        if inv.get("id") and inv.get("sku"):
            purchases[inv["id"]] = inv
    out = []
    for sku, cs in by_sku.items():
        if sku in done and {c.get("order") for c in cs} <= set(done[sku].get("orders") or []):
            continue   # handled; a later cancellation on the same SKU is looked at again (a part-cancel can become full)
        mine = [r for r in recs.values() if r.get("sku") == sku or r.get("parcelSku") == sku]
        rows = {p["id"]: int(p.get("qty") or 0) for p in purchases.values() if p.get("sku") == sku}
        item = {"sku": sku, "cards": cs, "recs": mine, "rows": [purchases[k] for k in rows],
                "parcels": [p for p in s2s.get("parcels") or [] if p.get("sku") == sku]}
        if not SKU_RE.match(sku):
            out.append(dict(item, verdict="skip", why="hand-made SKU (not one per purchase row): left as it is"))
            continue
        if mine and len(mine) != len(rows):
            out.append(dict(item, verdict="skip", why="the sheet rows on this SKU don't add up: check by hand"))
            continue
        cancelled = {}   # purchase row id -> cancelled units, never more than the row holds
        for c in cs:
            k = c["inv"]["id"]
            cancelled[k] = cancelled.get(k, 0) + int(c.get("qty") or 0)
        left = {k: q - min(q, cancelled.get(k, 0)) for k, q in rows.items()}
        if not rows:
            out.append(dict(item, verdict="skip", why="no purchase-sheet row found for this SKU"))
        elif any(left.values()):
            keep, total = sum(left.values()), sum(rows.values())
            prep = any(p.get("dest") == "Prep" for p in item["rows"])
            par = item["parcels"]
            base = f"{total - keep} of {total} units cancelled, {keep} still expected: the SKU stays"
            if not prep:
                out.append(dict(item, verdict="part", act="none", keep=keep, note="no parcel (Send Home)", why=base + " (Send Home: no parcel)"))
            elif not par:
                out.append(dict(item, verdict="part", act="none", keep=keep, note="no open parcel", why=base + " (no open parcel)"))
            elif len(par) > 1:
                out.append(dict(item, verdict="skip", keep=keep, why=base + f", but {len(par)} parcels share the SKU: change one by hand"))
            elif (par[0].get("received") or 0) > keep:
                out.append(dict(item, verdict="skip", keep=keep, why=base + f", but prep has {par[0]['received']} already: ask them"))
            elif int(par[0].get("qty") or 0) <= keep:
                out.append(dict(item, verdict="part", act="none", keep=keep, note=f"the parcel already expects {par[0].get('qty')}",
                                why=base + f" and the parcel already expects {par[0].get('qty')}"))
            else:
                out.append(dict(item, verdict="part", act="lower", keep=keep, was=int(par[0]["qty"]),
                                why=base + f": the parcel goes from {par[0]['qty']} to {keep}"))
        elif any((p.get("received") or 0) > 0 or p.get("status") not in ("In Transit",) for p in item["parcels"]):
            out.append(dict(item, verdict="skip", why="prep has already received or booked in units: ask them first"))
        else:
            out.append(dict(item, verdict="full", why="every unit on this SKU was cancelled"))
    return out


# ---------- Seller Central ----------

def fba_units(c, sku):
    """Units Amazon holds or expects under the SKU (fulfillable, reserved, inbound). 0 when it has none."""
    d = c.get("/fba/inventory/v1/summaries", {"details": "true", "granularityType": "Marketplace", "granularityId": autolist.MP,
                                               "marketplaceIds": autolist.MP, "sellerSkus": sku})
    n = 0
    for s in (d.get("payload") or {}).get("inventorySummaries") or []:
        det = s.get("inventoryDetails") or {}
        n += int(s.get("totalQuantity") or 0) + sum(int(det.get(k) or 0) for k in
                                                     ("inboundWorkingQuantity", "inboundShippedQuantity", "inboundReceivingQuantity"))
    return n


def delete_listing(c, sku):
    """'deleted' / 'not on Amazon' / 'kept: ...'."""
    if autolist.get_listing(c, sku, data="summaries") is None:
        return "not on Amazon"
    units = fba_units(c, sku)
    if units:
        return f"kept: Amazon holds or expects {units} units under it"
    r = c.get(autolist._sku_path(sku), {"marketplaceIds": autolist.MP}, method="DELETE")
    if (r.get("status") or "").upper() != "ACCEPTED":
        raise RuntimeError(f"Amazon didn't accept the delete: {json.dumps(r)[:200]}")
    return "deleted"


# ---------- Source2Store portal ----------

def _search(page, s2s, sku):
    """The In Transit parcel rows with this SKU (the portal's own search)."""
    page.goto(f"{s2s.BASE}/parcels?status=In+Transit&search={sku}", wait_until="domcontentloaded")
    for _ in range(40):
        page.wait_for_timeout(500)
        if not s2s._on_parcels(page):
            raise s2s.NeedsLogin()
        r = page.evaluate(s2s.READ_JS)
        if r["total"] is not None and (r["rows"] or r["empty"]):
            break
    return page.locator("tbody tr", has_text=sku)


def lower_parcel(sku, was, new):
    """Part-cancel: change the one open parcel with this SKU from `was` units to `new` (ASIN quantity and total units)."""
    import source2store as s2s
    from playwright.sync_api import sync_playwright
    with s2s._lock, sync_playwright() as pw:
        ctx = s2s._ctx(pw, headless=True)
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            tr = _search(page, s2s, sku)
            if tr.count() != 1:
                raise RuntimeError(f"the portal shows {tr.count()} In Transit parcels with this SKU, expected 1")
            tr.first.locator("button:has(svg.lucide-pen-line)").first.click()
            dlg = page.locator("[role=dialog]").last
            dlg.wait_for(timeout=15000)
            page.wait_for_timeout(600)
            got = (dlg.locator("input[name=sku]").input_value(), dlg.locator("input[name=asin_quantity]").input_value(),
                   dlg.locator("input[name=total_parcel_quantity]").input_value())
            if got != (sku, str(was), str(was)):
                page.keyboard.press("Escape")
                raise RuntimeError(f"the parcel isn't as expected (SKU, units, total): {got}")
            dlg.locator("input[name=asin_quantity]").fill(str(new))
            dlg.locator("input[name=total_parcel_quantity]").fill(str(new))
            page.wait_for_timeout(400)
            if (dlg.locator("input[name=asin_quantity]").input_value(), dlg.locator("input[name=total_parcel_quantity]").input_value()) != (str(new), str(new)):
                page.keyboard.press("Escape")
                raise RuntimeError("the edit form didn't take the new quantity")
            dlg.get_by_role("button", name="Update Parcel").click()
            for _ in range(40):
                page.wait_for_timeout(500)
                if not page.locator("[role=dialog]").count():
                    break
            else:
                msg = page.locator("[role=dialog]").last.inner_text()[:200].replace(chr(10), " ")
                page.keyboard.press("Escape")
                raise RuntimeError(f"the Update Parcel window didn't close: {msg}")
            for _ in range(6):   # the list can lag behind the save
                page.wait_for_timeout(2500)
                _search(page, s2s, sku)
                rows = [s2s.parse_row("In Transit", r) for r in page.evaluate(s2s.READ_JS)["rows"]]
                if any(r["sku"] == sku and r["qty"] == new for r in rows):
                    return True
            raise RuntimeError(f"the portal still doesn't show {new} units after saving")
        finally:
            ctx.close()


def delete_parcels(sku, expect):
    """Delete the open In Transit parcel(s) with this SKU (expect = how many). Returns how many were deleted."""
    import source2store as s2s
    from playwright.sync_api import sync_playwright
    gone = 0
    with s2s._lock, sync_playwright() as pw:
        ctx = s2s._ctx(pw, headless=True)
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()

            def rows():
                page.goto(f"{s2s.BASE}/parcels?status=In+Transit&search={sku}", wait_until="domcontentloaded")
                for _ in range(40):
                    page.wait_for_timeout(500)
                    if not s2s._on_parcels(page):
                        raise s2s.NeedsLogin()
                    r = page.evaluate(s2s.READ_JS)
                    if r["total"] is not None and (r["rows"] or r["empty"]):
                        break
                return page.locator("tbody tr", has_text=sku)

            for _ in range(expect):
                tr = rows()
                n = tr.count()
                if not n:
                    break
                if n > expect - gone:
                    raise RuntimeError(f"the portal shows {n} parcels with this SKU, expected {expect - gone}")
                row = tr.first
                if "In Transit" not in row.inner_text():
                    raise RuntimeError("the parcel isn't In Transit any more")
                row.locator("button.bg-red-500").first.click()
                page.wait_for_timeout(1200)
                dlg = page.locator("[role=alertdialog], [role=dialog]")
                if dlg.count():
                    btn = [b for b in dlg.last.locator("button").all() if CONFIRM.match(b.inner_text() or "")]
                    if not btn:
                        texts = [b.inner_text() for b in dlg.last.locator("button").all()]
                        page.keyboard.press("Escape")
                        raise RuntimeError(f"no delete button in the portal's confirm box: {texts}")
                    btn[-1].click()
                for _ in range(20):
                    page.wait_for_timeout(500)
                    if not page.locator("[role=alertdialog], [role=dialog]").count():
                        break
                page.wait_for_timeout(1500)
                if rows().count() < n:
                    gone += 1
                else:
                    raise RuntimeError("the parcel was still there after deleting it")
        finally:
            ctx.close()
    return gone


# ---------- one pass ----------

def _mark_removed(sku):
    seen = _load(sp.SEEN, {})
    if sku in seen:
        seen[sku]["removed"] = _now()
        sp.SEEN.write_text(json.dumps(seen, ensure_ascii=False), encoding="utf-8")


def _message(item, res):
    c = item["cards"][0]
    orders = ", ".join(sorted({x.get("order") or "?" for x in item["cards"]}))
    rows = ", ".join(f"{p.get('sheet') or ''} {str(p['id']).split('-row')[-1] if '-row' in str(p['id']) else ''}".strip() for p in item["rows"])
    units = sum(int(p.get("qty") or 0) for p in item["rows"])
    refund = c.get("refund")
    paid = (f"Refund: £{refund['amount']} on {refund.get('source')} ({refund.get('date')})" if isinstance(refund, dict) and refund.get("amount")
            else "No refund seen on the cards yet")
    return (f"🗑️ **Cancelled order cleaned up:** {c.get('source')} {orders} · {(c.get('title') or '')[:80]} ×{units} ({rows})\n"
            f"• S2S portal: {res['portal']}\n• Seller Central SKU `{item['sku']}`: {res['listing']}\n"
            f"• Order tracker: Cancelled\n• {paid}")


def run(dry=False, only=None):
    st = _load(STATE, {"done": {}})
    items = [i for i in plan(done=st.get("done") or {}) if not only or i["sku"] == only]
    log = []
    todo = [i for i in items if i["verdict"] == "full" or (i["verdict"] == "part" and i.get("act"))]
    if dry or not todo:
        return {"items": items, "log": log}
    c = spapi.Client(spapi.load_env())
    al = autolist.load_state()
    for it in todo:
        sku, res = it["sku"], {}
        failed = (st.get("failed") or {}).get(sku)
        if failed and failed.get("at", "") > (datetime.now() - timedelta(hours=6)).isoformat(timespec="minutes"):
            continue   # failed in the last 6 hours: try again later, not every 15 minutes
        prep_rows = [p for p in it["rows"] if p.get("dest") == "Prep"]
        try:
            if it["verdict"] == "part":
                if it["act"] == "lower":
                    lower_parcel(sku, it["was"], it["keep"])
                    res.update(portal=f"parcel lowered from {it['was']} to {it['keep']} units", lowerTo=it["keep"])
                else:
                    res["portal"] = it.get("note") or "nothing to change"
                res["listing"] = f"kept ({it['keep']} units still expected)"
            else:   # FULL only: a part-cancel's SKU is never deleted (units are still coming)
                if prep_rows and it["parcels"]:
                    n = delete_parcels(sku, len(it["parcels"]))
                    res["portal"] = f"parcel deleted" + (f" ({n})" if n > 1 else "") if n else "no open parcel found"
                    _mark_removed(sku)
                else:
                    res["portal"] = "no parcel (Send Home)" if not prep_rows else "no open parcel"
                res["listing"] = delete_listing(c, sku)
        except Exception as e:
            res["error"] = str(e)[:250]
            log.append(f"{sku}: FAILED {res['error']}")
            st.setdefault("failed", {})[sku] = dict(res, at=_now())
            continue
        for r in (it["recs"] if it["verdict"] == "full" else []):
            for k, v in al["rows"].items():
                if v is r or (v.get("row") == r.get("row") and v.get("home") == r.get("home") and v.get("sku") == sku):
                    v["cancelled"] = dict(res, at=_now())
        st["done"][sku] = dict(res, at=_now(), orders=[x.get("order") for x in it["cards"]], rows=[p["id"] for p in it["rows"]])
        st.get("failed", {}).pop(sku, None)
        log.append(f"{sku}: portal {res['portal']}, listing {res['listing']}")
        if it["verdict"] == "part" and it["act"] != "lower":
            continue   # nothing changed anywhere: no Discord post
        try:
            import s2s_gap
            s2s_gap._post(_message(it, res))
        except Exception as e:
            log.append(f"Discord post failed: {str(e)[:100]}")
    autolist.save_state(al)
    STATE.write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"items": items, "log": log}


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    args = sys.argv[1:]
    only = args[args.index("--sku") + 1] if "--sku" in args else None
    out = run(dry="--run" not in args, only=only)
    for i in out["items"]:
        cs = ", ".join(f"{c.get('source')} {c.get('order')} ×{c.get('qty')}" for c in i["cards"])
        print(f"{i['verdict'].upper():5} {i['sku']} | {cs} | rows {[p['id'] for p in i['rows']]} | parcels {len(i['parcels'])} | {i['why']}")
    for line in out["log"]:
        print("LOG", line)
