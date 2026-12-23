"""Amazon inbound shipments and the claim finder (SP-API) for the Shipments and Claims pages.

Shipments: every FBA inbound shipment updated in the last 90 days with units sent vs received per SKU.
Claims: what Amazon still owes, worked out from its own reports:
    - Lost inbound        closed shipments that arrived short, not reimbursed
    - Lost / damaged      warehouse losses and damage the stock ledger still shows as unreconciled
    - Not returned        refunded orders never returned to stock, not reimbursed (claimable 60-120 days after the refund)
    - Wrong return        returns marked as a different item (switcheroo) or carrier-damaged, not reimbursed
    - Underpaid           reimbursements paid below your cost (re-evaluation with your invoice)
Amazon's API can't open Seller Support cases, so each claim comes with ready-to-paste case text.

Test:  python amz_ops.py
"""
import csv
import gzip
import io
import json
import re
import time
import urllib.request
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

import spapi

ROOT = Path(__file__).parent
SHIP_CACHE = ROOT / "amz_ship_items.json"   # items of finished shipments never change
REPORTS = ROOT / "amz_reports.json"         # parsed reports, refreshed every 6 hours
REPORT_EVERY = 6 * 3600
STATUSES = "WORKING,READY_TO_SHIP,SHIPPED,RECEIVING,CANCELLED,DELETED,CLOSED,ERROR,IN_TRANSIT,DELIVERED,CHECKED_IN"
FINISHED = {"CLOSED", "CANCELLED", "DELETED"}
ORIGIN = {pc.replace(" ", "").upper(): name for name, pc in (("Prep", spapi.load_env().get("PREP_POSTCODE", "")),
                                                              ("Home", spapi.load_env().get("HOME_POSTCODE", ""))) if pc}
CLAIM_DAYS = 60          # Amazon's claim windows are about 60 days (shown as approximate)


def _z(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _load(p, default):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _cost(sku):
    """Your SKUs carry the unit cost (e.g. B0018TXQXK-72.85-11/10/26-4 or 19.75-B09HBL9DQM-31/05/26-3)."""
    m = re.search(r"(?<![\d/])(\d{1,4}\.\d{2})(?![\d/])", sku or "")
    return float(m.group(1)) if m else None


def _day(s):
    """Report dates come as ISO or US MM/DD/YYYY."""
    s = (s or "").strip()
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).date()
    except ValueError:
        pass
    try:
        return datetime.strptime(s[:10], "%m/%d/%Y").date()
    except ValueError:
        return None


# ---------- Reports (every 6 hours) ----------
def _report(client, rtype, days, end_days_ago=0):
    now = datetime.now(timezone.utc)
    body = {"reportType": rtype, "marketplaceIds": [spapi.MARKETPLACE], "dataStartTime": _z(now - timedelta(days=days))}
    if end_days_ago:
        body["dataEndTime"] = _z(now - timedelta(days=end_days_ago))
    rid = client.post("/reports/2021-06-30/reports", body)["reportId"]
    for _ in range(90):
        time.sleep(10)
        st = client.get(f"/reports/2021-06-30/reports/{rid}", {})
        if st["processingStatus"] == "DONE":
            break
        if st["processingStatus"] == "CANCELLED":   # no data in the period
            return []
        if st["processingStatus"] == "FATAL":
            raise spapi.SPAPIError(f"Amazon could not build {rtype}")
    else:
        raise spapi.SPAPIError(f"{rtype} took too long")
    doc = client.get(f"/reports/2021-06-30/documents/{st['reportDocumentId']}", {})
    with urllib.request.urlopen(doc["url"], timeout=120) as r:
        raw = r.read()
    if doc.get("compressionAlgorithm") == "GZIP":
        raw = gzip.decompress(raw)
    return list(csv.DictReader(io.StringIO(raw.decode("utf-8", errors="replace")), delimiter="\t"))


def _refunds(client, days=125):
    """Refunded order lines (order, SKU, units, date) from the Finances API."""
    params = {"PostedAfter": _z(datetime.now(timezone.utc) - timedelta(days=days)), "MaxResultsPerPage": 100}
    out = []
    while True:
        p = client.get("/finances/v0/financialEvents", params).get("payload", {})
        for rf in (p.get("FinancialEvents") or {}).get("RefundEventList", []):
            for it in rf.get("ShipmentItemAdjustmentList", []):
                amt = sum(float(c["ChargeAmount"]["CurrencyAmount"]) for c in it.get("ItemChargeAdjustmentList", []) if c.get("ChargeAmount"))
                out.append({"order": rf.get("AmazonOrderId"), "sku": it.get("SellerSKU"), "qty": int(it.get("QuantityShipped") or 1),
                            "date": str(_day(rf.get("PostedDate"))), "amount": round(-amt, 2)})
        if not p.get("NextToken"):
            return out
        params = {"NextToken": p["NextToken"]}
        time.sleep(2.1)


def reports(client, prev=None):
    """Reimbursements (180 days), stock ledger (90 days), customer returns (120 days) and refunds (125 days)."""
    prev = prev or {}
    if time.time() - prev.get("at", 0) < REPORT_EVERY:
        return prev
    out, errors = {"at": time.time()}, []
    for key, args in (("reimb", ("GET_FBA_REIMBURSEMENTS_DATA", 180)), ("ledger", ("GET_LEDGER_DETAIL_VIEW_DATA", 90, 1)),
                      ("returns", ("GET_FBA_FULFILLMENT_CUSTOMER_RETURNS_DATA", 120))):
        try:
            rows = _report(client, *args)
            if key == "ledger":   # keep only what the pages use
                rows = [r for r in rows if r.get("Event Type") in ("Receipts", "Adjustments")]
            out[key] = rows
        except spapi.SPAPIError as e:
            errors.append(f"{key}: {e}")
            out[key] = prev.get(key, [])
    try:
        out["refunds"] = _refunds(client)
    except spapi.SPAPIError as e:
        errors.append(f"refunds: {e}")
        out["refunds"] = prev.get("refunds", [])
    out["errors"] = errors
    REPORTS.write_text(json.dumps(out), encoding="utf-8")
    return out


# ---------- Inbound shipments ----------
def shipments(client, titles, ledger, days=90):
    now = datetime.now(timezone.utc)
    params = {"MarketplaceId": spapi.MARKETPLACE, "QueryType": "DATE_RANGE", "ShipmentStatusList": STATUSES,
              "LastUpdatedAfter": _z(now - timedelta(days=days)), "LastUpdatedBefore": _z(now)}
    found = []
    while True:
        p = client.get("/fba/inbound/v0/shipments", params).get("payload", {})
        found += p.get("ShipmentData", [])
        if not p.get("NextToken"):
            break
        params = {"MarketplaceId": spapi.MARKETPLACE, "QueryType": "NEXT_TOKEN", "NextToken": p["NextToken"]}
        time.sleep(0.6)

    cache = _load(SHIP_CACHE, {})
    got = {}                                   # receipts per shipment from the stock ledger
    for r in ledger:
        if r.get("Event Type") == "Receipts" and r.get("Reference ID"):
            d = _day(r.get("Date"))
            g = got.setdefault(r["Reference ID"], {"first": d, "last": d})
            if d:
                g["first"], g["last"] = min(filter(None, (g["first"], d))), max(filter(None, (g["last"], d)))
    out = []
    for s in found:
        sid, status = s["ShipmentId"], s.get("ShipmentStatus")
        items = cache.get(sid)
        if items is None or status not in FINISHED or cache.get(sid + ":status") != status:
            try:
                data = client.get(f"/fba/inbound/v0/shipments/{sid}/items", {"MarketplaceId": spapi.MARKETPLACE}).get("payload", {})
                items = [{"sku": i.get("SellerSKU"), "fnsku": i.get("FulfillmentNetworkSKU"), "sent": int(i.get("QuantityShipped") or 0),
                          "got": int(i.get("QuantityReceived") or 0)} for i in data.get("ItemData", [])]
                cache[sid], cache[sid + ":status"] = items, status
                time.sleep(0.6)
            except spapi.SPAPIError:
                items = items or []
        addr = s.get("ShipFromAddress") or {}
        post = re.sub(r"\s", "", (addr.get("PostalCode") or "")).upper()
        for i in items:
            i["title"] = titles.get(i["sku"]) or ""
            i["short"] = max(0, i["sent"] - i["got"]) if status == "CLOSED" else 0
            i["toCome"] = max(0, i["sent"] - i["got"]) if status not in FINISHED else 0
        g = got.get(sid) or {}
        out.append({"id": sid, "name": s.get("ShipmentName") or "", "status": status, "fc": s.get("DestinationFulfillmentCenterId"),
                    "from": ORIGIN.get(post) or addr.get("City") or "", "sent": sum(i["sent"] for i in items),
                    "got": sum(i["got"] for i in items), "short": sum(i["short"] for i in items), "toCome": sum(i["toCome"] for i in items),
                    "firstReceived": str(g["first"]) if g.get("first") else None, "lastReceived": str(g["last"]) if g.get("last") else None,
                    "items": sorted(items, key=lambda i: (-i["short"], i["sku"] or ""))})
    SHIP_CACHE.write_text(json.dumps(cache), encoding="utf-8")
    order = {"WORKING": 0, "READY_TO_SHIP": 1, "SHIPPED": 2, "IN_TRANSIT": 3, "DELIVERED": 4, "CHECKED_IN": 5, "RECEIVING": 6}
    out.sort(key=lambda s: (order.get(s["status"], 9), s["lastReceived"] or "9999") if s["status"] not in FINISHED
             else (10, "".join(chr(255 - ord(c)) for c in (s["lastReceived"] or ""))))
    return out


# ---------- Claim finder ----------
def _reclaim_text(reclaim):
    """Everything ReclaimHQ shows, as one lowercase blob, to tag claims Reclaim already has."""
    if not reclaim:
        return ""
    bits = []
    for k in ("claims", "leaks", "expiring"):
        bits += [json.dumps(x) for x in reclaim.get(k) or []]
    bits += [json.dumps(x) for x in (reclaim.get("dashboard") or {}).get("radar") or []]
    return " ".join(bits).lower()


def claims(rep, ships, titles, reclaim=None):
    today = datetime.now().date()
    reimb = rep.get("reimb") or []
    paid_orders = {r.get("amazon-order-id") for r in reimb if r.get("amazon-order-id")}
    paid_units = defaultdict(int)              # (reason, sku) -> units reimbursed
    for r in reimb:
        try:
            paid_units[(r.get("reason"), r.get("sku"))] += int(r.get("quantity-reimbursed-total") or 0)
        except ValueError:
            pass
    out = []

    def add(kind, sku, units, when, ref, text, asin=None, value=None, note="", window=CLAIM_DAYS):
        cost = _cost(sku)
        v = value if value is not None else (round(cost * units, 2) if cost else None)
        age = (today - when).days if when else None
        out.append({"type": kind, "sku": sku, "asin": asin, "title": titles.get(sku) or "", "units": units, "value": v,
                    "date": str(when) if when else None, "age": age,
                    "left": window - age if age is not None else None, "ref": ref, "note": note, "case": text})

    # 1. Lost inbound: closed shipments that arrived short (minus Lost_Inbound reimbursements for that SKU)
    for s in ships:
        if s["status"] != "CLOSED" or not s["short"]:
            continue
        when = _day(s["lastReceived"]) if s["lastReceived"] else _name_date(s["name"])
        spare = sum(max(0, i["got"] - i["sent"]) for i in s["items"])   # over-received SKUs = probably mislabelled
        for i in s["items"]:
            short = i["short"]
            if spare:
                take = min(spare, short)
                short, spare = short - take, spare - take
            covered = min(short, paid_units[("Lost_Inbound", i["sku"])])
            paid_units[("Lost_Inbound", i["sku"])] -= covered
            if short - covered > 0:
                n = short - covered
                add("Lost inbound", i["sku"], n, when, s["id"],
                    f"Hello, shipment {s['id']} ({s['name']}) has been closed with {n} unit(s) of SKU {i['sku']} (FNSKU {i['fnsku']}) "
                    f"not received: we sent {i['sent']} and only {i['got']} were received. No reimbursement has been issued for them. "
                    f"Please investigate the shipment and reimburse the missing units. Proof of delivery and invoices are available on request. Thank you.")

    # 2. Warehouse lost / damaged that the ledger still shows as unreconciled
    for r in rep.get("ledger") or []:
        if r.get("Event Type") != "Adjustments" or r.get("Reason") not in ("M", "E"):
            continue
        try:
            unrec = abs(int(r.get("Unreconciled Quantity") or 0))
        except ValueError:
            unrec = 0
        when = _day(r.get("Date"))
        if unrec and when and (today - when).days >= 30:   # Amazon usually finds or pays within 30 days
            what = "lost (misplaced)" if r["Reason"] == "M" else "damaged in the warehouse"
            add("Lost in warehouse" if r["Reason"] == "M" else "Damaged in warehouse", r.get("MSKU"), unrec, when, r.get("Reference ID"),
                f"Hello, the inventory ledger shows {unrec} unit(s) of SKU {r.get('MSKU')} (FNSKU {r.get('FNSKU')}) {what} at "
                f"{r.get('Fulfillment Center')} on {when:%d %b %Y} (reference {r.get('Reference ID')}). The units are still unreconciled "
                f"after 30 days. Please reimburse them. Thank you.", asin=r.get("ASIN"))

    # 3. Refunded but never returned (45+ days) and not reimbursed
    returned = {r.get("order-id") for r in rep.get("returns") or []}
    for f in rep.get("refunds") or []:
        when = _day(f.get("date"))
        if not when or (today - when).days < 60 or f["order"] in returned or f["order"] in paid_orders:
            continue
        cost = _cost(f["sku"])
        if (f.get("amount") or 0) < 5 or (cost and f["amount"] < 0.5 * cost):   # partial / goodwill refund, not a refunded item
            continue
        add("Not returned", f["sku"], f["qty"], when, f["order"],
            f"Hello, order {f['order']} (SKU {f['sku']}) was refunded on {when:%d %b %Y} but the item has not been returned to "
            f"FBA inventory after more than 60 days and no reimbursement has been issued. Please reimburse the unit(s). Thank you.",
            note=f"refunded {spapi_money(f.get('amount'))}", window=120)

    # 4. Returns marked as a different item or carrier-damaged, not reimbursed
    for r in rep.get("returns") or []:
        odd = r.get("reason") == "SWITCHEROO" or r.get("detailed-disposition") == "CARRIER_DAMAGED"
        if not odd or r.get("order-id") in paid_orders:
            continue
        when = _day(r.get("return-date"))
        why = "a different item was returned (switcheroo)" if r.get("reason") == "SWITCHEROO" else "the item came back damaged by the carrier"
        add("Wrong item returned" if r.get("reason") == "SWITCHEROO" else "Carrier-damaged return", r.get("sku"),
            int(r.get("quantity") or 1), when, r.get("order-id"),
            f"Hello, for order {r.get('order-id')} (SKU {r.get('sku')}) the customer return received on {when:%d %b %Y} at "
            f"{r.get('fulfillment-center-id')} shows that {why} (LPN {r.get('license-plate-number')}). The customer was refunded but we "
            f"have not been reimbursed. Please investigate and reimburse. Thank you.", asin=r.get("asin"))

    # 5. Reimbursements paid below your cost
    for r in reimb:
        if r.get("reason") not in ("Lost_Warehouse", "Damaged_Warehouse", "Lost_Inbound", "Lost_Outbound", "CustomerReturn"):
            continue
        try:
            per, qty = float(r.get("amount-per-unit") or 0), int(r.get("quantity-reimbursed-cash") or 0)
        except ValueError:
            continue
        cost, when = _cost(r.get("sku")), _day(r.get("approval-date"))
        if not qty or not cost or per >= cost - 0.5 or not when:
            continue
        add("Underpaid", r.get("sku"), qty, when, r.get("reimbursement-id"),
            f"Hello, reimbursement {r.get('reimbursement-id')} for SKU {r.get('sku')} ({r.get('reason')}) paid £{per:.2f} per unit, "
            f"which is below our cost of £{cost:.2f}. Please re-evaluate the reimbursement using the attached invoice. Thank you.",
            asin=r.get("asin"), value=round((cost - per) * qty, 2), note=f"paid £{per:.2f}/unit vs cost £{cost:.2f}")

    blob = _reclaim_text(reclaim)
    for c in out:
        c["inReclaim"] = bool(blob) and any(x and x.lower() in blob for x in (c["sku"], c["asin"], c["ref"]))
        c["key"] = f"{c['type']}|{c['ref']}|{c['sku']}"
    live = [c for c in out if c["left"] is None or c["left"] >= 0]
    live.sort(key=lambda c: (c["left"] if c["left"] is not None else 999, -(c["value"] or 0)))
    return live


def _name_date(name):
    """'FBA STA (13/02/2026 11:52)' -> date the shipment was created."""
    m = re.search(r"(\d{2})/(\d{2})/(\d{4})", name or "")
    try:
        return datetime(int(m.group(3)), int(m.group(2)), int(m.group(1))).date() if m else None
    except ValueError:
        return None


def spapi_money(v):
    return f"£{v:.2f}" if isinstance(v, (int, float)) else "—"


# ---------- One refresh for the server ----------
def refresh(prev=None, titles=None, reclaim=None):
    env = spapi.load_env()
    if not all(env.get(k) for k in spapi.KEYS):
        return {"configured": False}
    client, errors = spapi.Client(env), []
    rep = reports(client, (prev or {}).get("_rep") or _load(REPORTS, {}))
    errors += rep.get("errors") or []
    try:
        ships = shipments(client, titles or {}, rep.get("ledger") or [])
    except spapi.SPAPIError as e:
        errors.append(f"shipments: {e}")
        ships = (prev or {}).get("shipments") or []
    found = claims(rep, ships, titles or {}, reclaim)
    open_ = [s for s in ships if s["status"] not in FINISHED]
    return {"configured": True, "updated": spapi.uk_now().strftime("%H:%M"), "errors": errors,
            "reportsAt": datetime.fromtimestamp(rep["at"]).strftime("%d %b %H:%M") if rep.get("at") else None,
            "shipments": ships,
            "shipStats": {"open": len(open_), "openUnits": sum(s["sent"] for s in open_),
                          "receiving": sum(1 for s in ships if s["status"] == "RECEIVING"),
                          "short": sum(1 for s in ships if s["status"] == "CLOSED" and s["short"]),
                          "shortUnits": sum(s["short"] for s in ships if s["status"] == "CLOSED")},
            "claims": found,
            "claimStats": {"count": len(found), "value": round(sum(c["value"] or 0 for c in found), 2),
                           "notInReclaim": sum(1 for c in found if not c["inReclaim"]),
                           "notInReclaimValue": round(sum(c["value"] or 0 for c in found if not c["inReclaim"]), 2)},
            "_rep": rep}


def public(d):
    return {k: v for k, v in d.items() if k != "_rep"}


if __name__ == "__main__":
    st = _load(ROOT / "amz_state.json", {})
    titles = {r["sku"]: r["title"] for r in st.get("stockRaw") or []}
    d = refresh(titles=titles, reclaim=_load(ROOT / "reclaim_last.json", None))
    print(json.dumps({k: v for k, v in public(d).items() if k not in ("shipments", "claims")}, indent=1))
    for s in d.get("shipments", [])[:8]:
        print("SHIP", s["id"], s["name"], s["status"], s["from"], s["fc"], f"{s['got']}/{s['sent']}", "short", s["short"], s["firstReceived"], s["lastReceived"])
    for c in d.get("claims", [])[:25]:
        print("CLAIM", c["type"], "|", c["sku"], "|", c["units"], "u |", c["value"], "|", c["date"], "left", c["left"], "| Reclaim" if c["inReclaim"] else "| new", "|", c["note"])
