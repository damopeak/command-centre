"""Phone order tracker (user, 22 Oct 2026): a 6-dot journey per stock order
(Ordered, Dispatched, At prep, Prepped, Sent, Received by Amazon) with Recv and Sent ticks.

The user's choices: stock orders only (Invenno purchases; personal and home-only buys stay off), every open one plus
anything Amazon received in the last 30 days, and it must work with the PC off. So purchases.build() calls push()
after each run (every 20 min) and the rows go to a password-protected Netlify site (the companion order-tracker project) that
keeps them in Netlify Blobs. Only order data leaves the PC: no finances, emails or delivery codes.
.env: TRACKER_URL (https://<site>.netlify.app), TRACKER_PUSH_TOKEN (matches the site's env var), TRACKER_PASSWORD.
Test:  python tracker.py          (builds from purchases_last.json and prints; add "push" to send it)
"""
import json
import sys
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from spapi import load_env

ROOT = Path(__file__).parent
LAST = ROOT / "tracker_last.json"
KEEP_DAYS = 30   # fully received by Amazon more than this long ago = off the tracker

STEPS = ["Ordered", "Dispatched", "At prep", "Prepped", "Sent", "Received by Amazon"]


def _ship_index():
    """SKU -> units Amazon has been sent and received for it, from the Shipments page data (amz_ops)."""
    try:
        d = json.loads((ROOT / "amzops_last.json").read_text(encoding="utf-8"))
    except Exception:
        return {}
    out = {}
    for s in d.get("shipments") or []:
        for it in s.get("items") or []:
            sku = (it.get("sku") or "").rsplit(".", 1)[0] if (it.get("sku") or "").count(".") > 1 else it.get("sku") or ""
            x = out.setdefault(sku, {"sent": 0, "got": 0, "last": None, "ids": []})
            x["sent"] += it.get("sent") or 0
            x["got"] += it.get("got") or 0
            if s.get("lastReceived") and (it.get("got") or 0) > 0:
                x["last"] = max(x["last"] or "", s["lastReceived"])
            if s.get("id") not in x["ids"]:
                x["ids"].append(s.get("id"))
    return out


def _journey(c, p, amz):
    """(dots 1-6, label, recv tick, sent tick) for one stock order."""
    qty = p.get("qty") or c.get("qty") or 0
    home = c.get("dest") == "Me"
    ev = c.get("events") or {}
    got = amz["got"] if amz else 0
    sent = max(p.get("sent") or 0, amz["sent"] if amz else 0)
    received, prepped = p.get("received") or 0, p.get("prepped") or 0
    delivered = "delivered" in ev or p.get("delivered") or p.get("prepDelivered")
    recv = (bool(delivered) if home else qty and received >= qty) or (qty and sent >= qty)
    sent_tick = bool(qty and sent >= qty)
    if got > 0 or (p.get("live") or 0) > 0 and sent > 0:
        return 6, ("Received by Amazon" if not got or got >= sent else f"Part received by Amazon ({got}/{sent})"), bool(recv), sent_tick
    if sent > 0:
        return 5, ("Sent to Amazon" if sent >= qty else f"Part sent ({sent}/{qty})"), bool(recv), sent_tick
    if p.get("prepStatus") == "Complete" or (qty and prepped >= qty):
        return 4, "Prepped", bool(recv), sent_tick
    if prepped > 0:
        return 4, f"Part prepped ({prepped}/{qty})", bool(recv), sent_tick
    if home and delivered:
        return 3, "Delivered home", True, sent_tick
    if received > 0:
        return 3, ("At prep centre" if received >= qty else f"Part received ({received}/{qty})"), bool(recv), sent_tick
    if delivered or c.get("stage") == "atprep":
        return 3, "Delivered to prep", False, sent_tick
    if c.get("stage") in ("shipped", "delivered") or "shipped" in ev or "out" in ev:
        return 2, "Dispatched", False, sent_tick
    return 1, "Ordered", False, sent_tick


def annotate(cards):
    """The Purchases page's list (user, 2 Nov 2026: "so messy", make it work like the tracker): the same journey on every
    card, personal and cancelled ones too, so the page and the phone tracker can't disagree. `step` is the page's stage chip."""
    amz_by = _ship_index()
    for c in cards:
        if c.get("cancelled") or c.get("stage") == "cancelled":
            c["journey"] = {"dots": 0, "label": "Cancelled", "step": "cancelled", "recv": False, "sent": False, "counts": None, "shipments": []}
            continue
        p = c.get("inv") or {}
        amz = amz_by.get(p.get("sku") or "") if p else None
        dots, label, recv, sent = _journey(c, p, amz)
        home = c.get("dest") == "Me"
        step = {1: "ordered", 2: "transit", 3: "delivered", 4: "prepped", 5: "sent", 6: "amazon"}[dots]
        if dots == 2:
            label = "In transit"
        elif dots == 3 and not home and (c.get("stage") == "atprep" or (p.get("received") or 0) > 0):
            step = "atprep"
            label = "At prep centre" if label == "Delivered to prep" else label
        elif dots == 3 and (c.get("personal") or (not home and c.get("dest") != "Prep")):
            label, recv = "Delivered", True   # nothing says it went to prep
        c["journey"] = {"dots": dots, "label": label, "step": step, "recv": bool(recv), "sent": bool(sent),
                        "counts": {"received": p.get("received") or 0, "prepped": p.get("prepped") or 0,
                                   "sent": max(p.get("sent") or 0, amz["sent"] if amz else 0), "atAmazon": amz["got"] if amz else 0,
                                   "live": p.get("live") or 0} if p else None,
                        "shipments": (amz or {}).get("ids") or []}
    return cards


def rows(cards):
    amz_by = _ship_index()
    now = datetime.now()
    out = []
    for c in cards:
        p = c.get("inv")
        if not p or c.get("personal") or c.get("cancelled"):
            continue
        sku = p.get("sku") or ""
        amz = amz_by.get(sku)
        dots, label, recv, sent = _journey(c, p, amz)
        if dots == 6 and amz and amz.get("last"):
            try:
                if (now - datetime.fromisoformat(amz["last"][:19])).days > KEEP_DAYS and amz["got"] >= amz["sent"]:
                    continue
            except ValueError:
                pass
        unit = p.get("unit")
        qty = p.get("qty") or c.get("qty") or 0
        out.append({
            "id": c["id"], "title": c.get("title") or p.get("title") or "", "image": c.get("image") or p.get("image"),
            "asin": p.get("asin"), "sku": sku,
            # the page links this name to supplierUrl when there is one; no shop email = the name from the supplier link
            "store": (c.get("source") + (" (guess)" if c.get("storeGuess") else "")) if c.get("source") != "Invenno" else c.get("supplierName") or "Store not known",
            "order": c.get("order"), "link": c.get("link"), "qty": qty, "unit": unit,
            # the shop's product page it was bought from (purchases.supplier_links); "link" stays the order-details page
            "supplierUrl": c.get("supplierUrl"), "supplierFrom": c.get("supplierFrom"), "supplierNote": c.get("supplierNote"),
            "supplierName": c.get("supplierName"),
            "cost": round(unit * qty, 2) if unit is not None else None,
            "dest": {"Prep": "Prep centre", "Me": "Home"}.get(c.get("dest"), "Not known"),
            "orderedAt": c.get("orderedAt"), "eta": c.get("eta") if dots <= 2 else None,
            "dots": dots, "label": label, "recv": recv, "sent": sent,
            "counts": {"received": p.get("received") or 0, "prepped": p.get("prepped") or 0,
                       "sent": max(p.get("sent") or 0, amz["sent"] if amz else 0), "atAmazon": amz["got"] if amz else 0,
                       "live": p.get("live") or 0},
            "shipments": (amz or {}).get("ids") or [],
            "problems": [x["text"] for x in c.get("problems") or []],
            "note": c.get("userNote") or "", "tracking": c.get("tracking") or [],
        })
    out.sort(key=lambda r: r["orderedAt"] or "", reverse=True)
    return out


def payload(cards):
    rs = rows(cards)
    open_rs = [r for r in rs if r["dots"] < 6 or r["counts"]["atAmazon"] < r["counts"]["sent"]]
    return {
        "updated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "orders": rs,
        "summary": {
            "byStep": {s: sum(1 for r in rs if r["dots"] == i + 1) for i, s in enumerate(STEPS)},
            "open": len(open_rs),
            "openUnits": sum(r["qty"] for r in open_rs),
            "openCost": round(sum(r["cost"] or 0 for r in open_rs), 2),
            "problems": sum(1 for r in rs if r["problems"]),
        },
    }


def push(cards):
    """Send the stock orders to the Netlify site. Quietly does nothing until .env has TRACKER_URL and TRACKER_PUSH_TOKEN."""
    data = payload(cards)
    LAST.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    env = load_env()
    url, token = env.get("TRACKER_URL", "").rstrip("/"), env.get("TRACKER_PUSH_TOKEN", "")
    if not url.startswith("https://") or not token:
        return None
    req = urllib.request.Request(url + "/api/push", data=json.dumps(data, ensure_ascii=False).encode("utf-8"), method="POST",
                                 headers={"content-type": "application/json", "x-push-token": token})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode("utf-8"))


if __name__ == "__main__":
    d = json.loads((ROOT / "purchases_last.json").read_text(encoding="utf-8"))
    data = payload(d.get("cards") or [])
    print(json.dumps(data["summary"], indent=1))
    for r in data["orders"][:15]:
        print(r["dots"], r["label"], "|", "R" if r["recv"] else "-", "S" if r["sent"] else "-", "|", r["qty"], "x", r["title"][:50], "|", r["store"])
    if "push" in sys.argv:
        print(push(d.get("cards") or []))
