"""Claim packs for "file claims" (user, 22 Oct 2026): Claude fills each Seller Central case in the user's Chrome
with the invoice attached, and the user checks it and presses Submit. ReclaimHQ is being dropped, so every claim the
Claims page finds is covered, except ones already marked Filed (amz_claims_filed.json) or that ReclaimHQ filed.

For each open claim, most urgent first: type, units, value, days left, the ready-made case text and the evidence:
  * proof of cost is needed for lost inbound, lost/damaged in warehouse and underpaid claims; returns claims go on
    the order number
  * the purchase behind the SKU (ASIN-COST-DD/MM/YY-QTY): the Purchases card with that SKU gives the store, order
    number and inbox; a saved PDF in Documents\\VAT invoices (by order number) is the invoice to attach
  * anything not found locally is listed as "find it": Claude then searches the inboxes / the store's order page
Writes claims_pack.json and prints a summary.   Test:  python claim_pack.py
"""
import json
import re
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).parent
INVOICES = Path.home() / "Documents" / "VAT invoices"
OUT = ROOT / "claims_pack.json"
NEEDS_INVOICE = {"Lost inbound", "Lost in warehouse", "Damaged in warehouse", "Underpaid"}
WHERE = {
    "Lost inbound": "Seller Central > Shipments > open the shipment > Reconcile tab > the SKU > claim / investigate (proof of ownership)",
    "Lost in warehouse": "Seller Central > Help > Get support > Fulfilment by Amazon > lost or damaged inventory",
    "Damaged in warehouse": "Seller Central > Help > Get support > Fulfilment by Amazon > lost or damaged inventory",
    "Underpaid": "Seller Central > Reports > Fulfilment > Reimbursements > the reimbursement ID > dispute the amount (proof of cost)",
    "Not returned": "Seller Central > Help > Get support > Fulfilment by Amazon > customer return not received",
    "Wrong item returned": "Seller Central > Help > Get support > Fulfilment by Amazon > customer returned a different item",
    "Carrier-damaged return": "Seller Central > Help > Get support > Fulfilment by Amazon > customer return damaged",
}


def _load(p, default):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except Exception:
        return default


def sku_parts(sku):
    """ASIN, unit cost and purchase date from the SKU formats in use (ASIN-COST-DD/MM/YY-QTY, COST-ASIN-DD/MM/YY-QTY,
    store_COST_ASIN_...)."""
    s = sku or ""
    asin = (re.search(r"\b(B0[A-Z0-9]{8})\b", s.replace("_", " ")) or [None, None])[1]
    m = re.search(r"(\d{2})/(\d{2})/(\d{2})", s)
    d = None
    if m:
        try:
            d = date(2000 + int(m.group(3)), int(m.group(2)), int(m.group(1)))
        except ValueError:
            d = None
    cost = re.search(r"(?:^|[-_])(\d+\.\d{2})(?:[-_]|$)", s)
    return asin, float(cost.group(1)) if cost else None, d


def _invoice_files():
    return [p for p in INVOICES.rglob("*.pdf")] if INVOICES.exists() else []


def build():
    ops = _load(ROOT / "amzops_last.json", {})
    filed = _load(ROOT / "amz_claims_filed.json", {})
    cards = (_load(ROOT / "purchases_last.json", {}) or {}).get("cards") or []
    by_sku = {}
    for c in cards:
        sku = ((c.get("inv") or {}).get("sku") or "")
        if sku:
            by_sku.setdefault(sku, c)
    vat = (_load(ROOT / "vat_invoices_state.json", {}) or {}).get("orders") or {}
    files = _invoice_files()
    out = []
    for cl in ops.get("claims") or []:
        if cl.get("key") in filed or cl.get("inReclaim"):
            continue
        asin, cost, bought = sku_parts(cl.get("sku"))
        card = by_sku.get(cl.get("sku")) or by_sku.get((cl.get("sku") or "").rsplit(".", 1)[0])
        order = (card or {}).get("order")
        pdfs = []
        if order:
            pdfs += [str(p) for p in files if order in p.name]
            v = vat.get(order) or {}
            for k in ("invoicePath", "path", "file"):
                if v.get(k) and Path(v[k]).exists():
                    pdfs.append(v[k])
        need = cl.get("type") in NEEDS_INVOICE
        out.append({
            "key": cl.get("key"), "type": cl.get("type"), "sku": cl.get("sku"), "asin": cl.get("asin") or asin, "title": cl.get("title"),
            "units": cl.get("units"), "value": cl.get("value"), "eventDate": cl.get("date"), "daysLeft": cl.get("left"),
            "ref": cl.get("ref"), "case": cl.get("case"), "where": WHERE.get(cl.get("type"), "Seller Central > Help > Get support"),
            "needsInvoice": need, "unitCost": cost, "bought": str(bought) if bought else None,
            "purchase": {"store": card.get("source"), "order": order, "orderedAt": card.get("orderedAt"),
                         "account": None} if card else None,
            "invoice": sorted(set(pdfs))[0] if pdfs else None,
            "findInvoice": None if (not need or pdfs) else (
                f"{card.get('source')} order {order}: look for the invoice PDF in the order / dispatch emails, else download it from the store's order page"
                if card else f"No Purchases card for this SKU (bought {bought or 'date unknown'} at £{cost}): search the inboxes around that date for the order, by product name"),
        })
    out.sort(key=lambda x: (x["daysLeft"] if x["daysLeft"] is not None else 999))
    pack = {"built": datetime.now().isoformat(timespec="minutes"), "claims": out,
            "total": round(sum(x["value"] or 0 for x in out), 2), "dueThisWeek": [x["key"] for x in out if (x["daysLeft"] or 999) <= 7]}
    OUT.write_text(json.dumps(pack, indent=1, ensure_ascii=False), encoding="utf-8")
    return pack


if __name__ == "__main__":
    p = build()
    print(f"{len(p['claims'])} open claims · £{p['total']} · {len(p['dueThisWeek'])} due within 7 days")
    for x in p["claims"]:
        inv = "no invoice needed" if not x["needsInvoice"] else (f"invoice: {x['invoice']}" if x["invoice"] else "FIND INVOICE")
        print(f"{x['daysLeft']:>3}d | {x['type']:<20} | £{x['value']:<7} | {x['units']}u | {x['sku']} | {inv}")
