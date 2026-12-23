"""Prep check: what you bought (Purchases cards: order emails + purchases sheets) vs what Source2Store has (open parcels),
with each order's email evidence (cancelled / delayed / dispatched / delivered).

Problem groups on the Prep page:
  missing    bought for prep, not booked in at Source2Store, past the delivery limit
  short      Needs Attention parcels (x of y received)
  cancelled  open parcels whose order was cancelled (close them in the portal)
  transit    In Transit past the delivery limit (Amazon EU 14 days, UK 7 from the order; TRANSIT_DAYS with no order)
  atprep     In Warehouse / Prepping for more than ATPREP_DAYS (at prep, not sent to Amazon)
Email evidence comes from the card itself (purchases.py events) plus prep_emails.search for problem orders,
cached in prep_emails_cache.json and refreshed at most every EMAIL_TTL hours per order.
"""
import json
import re
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).parent
EMAIL_CACHE = ROOT / "prep_emails_cache.json"
TRANSIT_DAYS, ATPREP_DAYS, LOOKBACK_DAYS, MATCH_DAYS = 10, 7, 75, 12   # TRANSIT_DAYS: parcels with no matching order
PREP_BOOKIN_DAYS = 7   # delivered to prep but not booked in: flagged after this ("7 days at prep", the user's relaxed limit)
EMAIL_TTL = 12
STOP = {"with", "and", "the", "for", "of", "in", "to", "a", "x", "inch", "ml", "pack", "new", "black", "white", "uk"}


def _words(s):
    return [w for w in re.sub(r"[^a-z0-9 ]", " ", (s or "").lower()).split() if len(w) > 1 and w not in STOP]


def _d(s):
    try:
        return date.fromisoformat((s or "")[:10])
    except Exception:
        return None


def _age(d):
    return (date.today() - d).days if d else None


def load_email_cache():
    try:
        return json.loads(EMAIL_CACHE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def limit(c):
    """Days an order may take to reach prep before it's flagged: the user's Purchases limits (Amazon EU 14, UK 7)."""
    eu = (c.get("inv") or {}).get("a2a") or bool(re.match(r"Amazon (DE|FR|IT|ES|NL|EU)", c.get("source") or ""))
    return 14 if eu else 7


def card_asin(c):
    return (c.get("inv") or {}).get("asin") or c.get("asin") or ""


def match(cards, parcels):
    """Pair each open portal parcel with the purchase it came from. First by SKU: the Invenno purchase's SKU is the
    parcel's SKU, and one SKU can cover several orders (user bundles 5 Chanel orders of 2 into one SKU of 10), so every
    card on that SKU shares the parcel (shared[i]). Then same ASIN (or 3+ shared title words) with the dates close."""
    used, pair, shared = set(), {}, {}
    by_sku = {}
    for c in cards:
        sku = (c.get("inv") or {}).get("sku")
        if sku:
            by_sku.setdefault(sku, []).append(c)
    for i, p in enumerate(parcels):
        group = sorted(by_sku.get(p.get("sku") or "") or [], key=lambda c: c.get("orderedAt") or "")
        if group:
            pair[i], shared[i] = group[0], group
            used.update(c["id"] for c in group)
    for i, p in enumerate(parcels):
        if i in pair:
            continue
        pd, pw = _d(p.get("added")), set(_words(p["title"])[:8])
        best, bestgap = None, None
        for c in cards:
            if c["id"] in used:
                continue
            cd = _d(c.get("orderedAt"))
            if not cd or not pd or abs((cd - pd).days) > MATCH_DAYS:
                continue
            a = card_asin(c)
            same = (a and p["asin"] and a == p["asin"]) or len(pw & set(_words(c.get("title"))[:8])) >= 3
            if not same:
                continue
            gap = abs((cd - pd).days)
            if best is None or gap < bestgap:
                best, bestgap = c, gap
        if best:
            used.add(best["id"])
            pair[i] = best
            shared[i] = [best]
    return pair, shared


def evidence(c, cache):
    """Best email status for a purchase: card events first, then the deeper search (cached)."""
    if not c:
        return {"verdict": None}
    ev = c.get("events") or {}
    found = cache.get(c.get("order") or "") or {}
    seen = [(r["kind"], (r.get("date") or "").replace(" ", "T"), r.get("subject") or "") for r in found.get("emails") or []]
    for k, e in (("cancelled", "cancelled"), ("delivered", "delivered"), ("dispatched", "shipped"), ("delayed", "delayed"), ("ordered", "ordered")):
        if ev.get(e):
            seen.append((k, ev[e], ""))
    if c.get("cancelled") or c.get("stage") == "cancelled":
        seen.append(("cancelled", ev.get("cancelled") or "", ""))

    def pick(kinds, latest=True):
        hits = sorted([s for s in seen if s[0] in kinds], key=lambda s: s[1], reverse=latest)
        return hits[0] if hits else None
    # cancelled/refunded beats everything; then delivered; then whichever of shipped / delayed happened last
    stop, arrived = pick({"cancelled", "refunded"}), pick({"delivered"})
    # unless a delivery came after the cancel email: it did arrive (part-cancelled, or the email wasn't about this order)
    if stop and stop[0] == "cancelled" and stop[1] and arrived and arrived[1] > stop[1] and not c.get("cancelled"):
        stop = None
    best = stop or arrived or pick({"dispatched", "delayed"}) or pick({"ordered"}, latest=False)
    if not best:
        return {"verdict": None, "checked": found.get("checked")}
    return {"verdict": best[0], "when": best[1][:16].replace("T", " "), "subject": best[2] or next((s[2] for s in seen if s[0] == best[0] and s[2]), ""),
            "checked": found.get("checked")}


def _nice(d):
    try:
        x = date.fromisoformat(d[:10])
        return f"{x.day} {x.strftime('%b')}"
    except Exception:
        return d or ""


def _action(cat, ev, p=None, c=None):
    v, when = ev.get("verdict"), _nice((ev.get("when") or "")[:10])
    store = (c or {}).get("source") or "the shop"
    if store == "Invenno":   # internal name for a sheet purchase with no order email (e.g. A2A or another account)
        store = "the supplier"
    if v in ("cancelled", "refunded"):
        word = "Refunded" if v == "refunded" else "Cancelled"
        pq, cq = (p or {}).get("qty") or 0, (c or {}).get("qty") or 0
        if p and 0 < cq < pq:
            # one purchase row covers this order and another (Lenovo: 2 orders of 2 on 2 accounts, one cancelled):
            # the parcel stays, it just expects too many
            keep, got = pq - cq, p.get("received") or 0
            if got:   # units already arrived, so the rest of the parcel is real
                return f"{word} {when}: only this order's {cq} of the {pq}. Change the parcel to {keep} in the S2S portal so prep's {got}/{pq} becomes {got}/{keep}"
            return (f"{word} {when}: this order was {cq} of the parcel's {pq}. If the other {keep} are from another order change "
                    f"the parcel to {keep} in the S2S portal, if not close the parcel")
        return f"{word} {when}: close the parcel in the S2S portal"
    if cat == "missing":
        return {"delivered": f"Delivered {when} but not booked in: ask prep to check",
                "dispatched": f"Shipped {when}: check tracking, then ask prep",
                "delayed": f"Delayed ({when}): chase {store} if it's still not here",
                }.get(v, f"No dispatch email yet: chase {store}")
    if cat == "short":
        n = (p["qty"] - (p["received"] or 0)) if p else "?"
        ev_c = (c or {}).get("events") or {}
        sent = ev_c.get("shipped") or ev_c.get("out") or ev_c.get("delivered")
        if sent:   # the shop says it sent them (Screwfix: all 10 by Parcelforce): the parcels are the question, not the shop
            trk = ", ".join(((c or {}).get("tracking") or [])[:2])
            return f"{n} missing: {store} sent them {_nice(sent[:10])}{f' ({trk})' if trk else ''}. Ask prep to check every parcel, then chase {store}"
        return f"{n} missing: chase {store}" + (f" (delivered {when})" if v == "delivered" else "")
    if cat == "transit":
        if not c:
            return "No matching order: probably an old record, close it"
        return {"delivered": f"Delivered {when}: ask prep to book it in",
                "dispatched": f"Shipped {when}: check tracking",
                "delayed": f"Delayed ({when}): chase {store}",
                }.get(v, f"No dispatch email: chase {store}")
    if cat == "atprep":
        return "At prep: ask them to send it to Amazon"
    return ""


def build(cards, s2s, cache=None):
    cache = load_email_cache() if cache is None else cache
    parcels = (s2s or {}).get("parcels") or []
    today = date.today()
    recent = [c for c in cards if _d(c.get("orderedAt")) and (today - _d(c["orderedAt"])).days <= 400]
    pair, shared = match(recent, parcels)
    rows = []

    def row(cat, p=None, c=None, supplied=None):
        ev = evidence(c, cache)
        if cat != "cancelled" and ev.get("verdict") in ("cancelled", "refunded") and p:
            cat = "cancelled"
        # a bundled SKU is one purchase for several orders: count the purchase (parcel / Invenno qty), not one order
        qty = (p or {}).get("qty") or ((c or {}).get("inv") or {}).get("qty") or (c or {}).get("qty")
        value = 0 if supplied else (p or {}).get("value")   # the shop cancelled the rest and refunded it: nothing is missing
        if value is None and c:
            unit = (c.get("inv") or {}).get("unit")
            value = round(unit * qty, 2) if unit and qty else c.get("total")
        rows.append({
            "cat": cat, "title": ((p or {}).get("title") or (c or {}).get("title") or "")[:120],
            "asin": (p or {}).get("asin") or (card_asin(c) if c else ""), "sku": (p or {}).get("sku") or ((c or {}).get("inv") or {}).get("sku"),
            "store": (c or {}).get("source"), "order": (c or {}).get("order"), "ordered": ((c or {}).get("orderedAt") or "")[:10],
            "qty": qty, "received": (p or {}).get("received") if p else ((c or {}).get("inv") or {}).get("received"),
            "portal": (p or {}).get("status"), "added": (p or {}).get("added"), "age": _age(_d((p or {}).get("added") or (c or {}).get("orderedAt"))),
            "value": value, "email": ev, "notes": (p or {}).get("notes") or "",
            "action": (f"Only {supplied} of {p['qty']} supplied: {c.get('source')} cancelled the rest and refunded it. Change the parcel to {supplied} in the S2S portal "
                       "and ask prep to close it") if supplied else _action(cat, ev, p, c),
            "link": (c or {}).get("link"), "cardId": (c or {}).get("id"),
        })

    try:   # parcels cancel_cleanup.py lowered after a part-cancel: {sku: units now expected}
        lowered = {k: v.get("lowerTo") for k, v in (json.loads((ROOT / "cancel_cleanup_state.json").read_text(encoding="utf-8")).get("done") or {}).items()}
    except Exception:
        lowered = {}
    for i, p in enumerate(parcels):
        c = pair.get(i)
        age = _age(_d(p.get("added")))
        group = shared.get(i) or []
        supplied = sum(x.get("qty") or 0 for x in group if not x.get("cancelled")) if any(x.get("amended") for x in group) else None
        if p["status"] == "Needs Attention" and supplied and supplied < p["qty"] and (p.get("received") or 0) >= supplied:
            row("cancelled", p, c, supplied=supplied)
        elif p["status"] == "Needs Attention":
            row("short", p, c)
        elif p["status"] == "In Transit" and (
                _age(_d(c.get("orderedAt"))) > limit(c) if c and _d(c.get("orderedAt")) else age is not None and age > TRANSIT_DAYS):
            row("transit", p, c)   # judged from the order date when there's an order (the parcel is often added days later)
        elif p["status"] in ("In Warehouse", "Prepping") and age is not None and age > ATPREP_DAYS:
            row("atprep", p, c)
        elif c and evidence(c, cache).get("verdict") in ("cancelled", "refunded") and lowered.get(p.get("sku")) != p.get("qty"):
            row("cancelled", p, c)   # (a parcel cancel_cleanup.py already lowered to the units still expected is left alone)

    matched = {c["id"] for grp in shared.values() for c in grp}
    seen_inv = set()   # one row per Invenno purchase: every order on a bundled SKU is the same missing stock
    for c in recent:
        inv = c.get("inv") or {}
        od = _d(c.get("orderedAt"))
        # stock only: it must be on the purchases sheet (= in Invenno; user rule 16 Oct 2026), not A2A and not sent to you
        for_prep = bool(inv) and c.get("dest") != "Me" and not c.get("personal")
        if c["id"] in matched or not for_prep or inv.get("a2a") or not od or inv.get("id") in seen_inv:
            continue
        if not (limit(c) < (today - od).days <= LOOKBACK_DAYS):
            continue
        if c.get("stage") in ("sent", "live", "prepped", "atprep") or (inv.get("sent") or 0) > 0 or (inv.get("received") or 0) >= (inv.get("qty") or c.get("qty") or 1):
            continue
        ev = evidence(c, cache)
        if ev.get("verdict") in ("cancelled", "refunded"):
            continue   # cancelled and never booked in: nothing to do
        seen_inv.add(inv.get("id"))
        row("missing", None, c)

    order = {"cancelled": 0, "missing": 1, "short": 2, "transit": 3, "atprep": 4}
    rows.sort(key=lambda r: (order[r["cat"]], -(r["value"] or 0)))
    groups = {k: {"n": sum(1 for r in rows if r["cat"] == k), "value": round(sum(r["value"] or 0 for r in rows if r["cat"] == k), 2)} for k in order}
    portal = {c["id"]: {k: parcels[i].get(k) for k in ("status", "received", "qty", "added", "sku")} for i, grp in shared.items() for c in grp}
    return {"updated": datetime.now().isoformat(timespec="minutes"), "portalUpdated": (s2s or {}).get("updated"),
            "portalCounts": (s2s or {}).get("counts") or {}, "groups": groups, "rows": rows, "portal": portal,
            "emailChecked": max((v.get("checked") or "" for v in cache.values()), default=None)}


# Purchases page (Prep merged into it, 18 Oct 2026): the prep check decides the delivery / prep flags of every order
# bound for prep, because the portal and the emails know better than Invenno's stale "In Transit".
PREP_TYPE = {"cancelled": "cancelled", "missing": "stuck", "short": "missing", "transit": "stuck", "atprep": "stuck"}
# flags the prep check replaces on prep-bound orders ("Prepped N days ago, not sent" stays: the portal list has no Complete parcels)
REPLACED = re.compile(r"^(Not delivered after|Not received at prep after|Delivered \d+ days ago, not prepped|Prep: )")


def prep_bound(c):
    return bool(c.get("inv")) and c.get("dest") != "Me" and not c.get("personal")


def _quiet(c, r):
    """Why a prep finding isn't a problem on its card (None when it is)."""
    if r["cat"] in ("missing", "transit", "atprep") and c.get("stage") in ("sent", "live"):
        return "Already sent to Amazon: the portal parcel was never closed"
    ev = r.get("email") or {}
    shipped = _d(ev.get("when")) if ev.get("verdict") in ("dispatched", "delayed") else None
    if r["cat"] in ("missing", "transit") and shipped and _age(shipped) <= (7 if limit(c) > 7 else 4):
        return f"Shipped {_nice(ev['when'][:10])}: give it a few days"
    delivered = _d(ev.get("when")) if ev.get("verdict") == "delivered" else None
    if r["cat"] in ("missing", "transit") and delivered and _age(delivered) <= PREP_BOOKIN_DAYS:
        return f"Delivered {_nice(ev['when'][:10])}: prep has {PREP_BOOKIN_DAYS} days to book it in"
    return None


def apply(cards, res, cache=None):
    """Put each order's prep check on its Purchases card (c["prep"]) and swap its delivery / prep flags for the prep
    verdict. Safe to run again and again: it always starts from the card's own flags (c["baseProblems"])."""
    cache = load_email_cache() if cache is None else cache
    by_card = {}
    for r in res.get("rows") or []:
        if r.get("cardId") and r["cardId"] not in by_card:   # rows come sorted by importance
            by_card[r["cardId"]] = r
    for c in cards:
        base = c.setdefault("baseProblems", list(c.get("problems") or []))
        c.pop("doneProblems", None)   # purchases.apply_done splits the rebuilt flags again
        r = by_card.get(c["id"])
        c["portal"] = (res.get("portal") or {}).get(c["id"])   # its open Source2Store parcel, flagged or not
        c["prep"] = {k: r.get(k) for k in ("cat", "portal", "received", "qty", "added", "age", "email", "action", "value", "notes")} if r else None
        probs = [dict(p) for p in base]
        # an open parcel for a cancelled order needs closing whatever the order is (even with no Invenno match)
        if prep_bound(c) or (r and r["cat"] == "cancelled"):
            probs = [p for p in probs if not (p["type"] in ("stuck", "missing") and REPLACED.match(p["text"]))]
            quiet = _quiet(c, r) if r else None
            if quiet and quiet.startswith("Already sent"):
                # the order went to Amazon but this parcel is still open: an extra sheet row or a parcel nobody closed.
                # Still a job for the user (user, 18 Oct 2026: "why did you remove it from stuck in transit?")
                probs.append({"type": "stuck", "prep": r["cat"],
                              "text": f"Already sent to Amazon, but this {r.get('portal') or 'open'} parcel is still open: close it in the portal "
                                      "or remove the extra row from your Send to S2S sheet"})
            elif quiet:
                c["prep"]["quiet"] = quiet
            elif r:
                if r["cat"] == "atprep":
                    probs = [p for p in probs if not p["text"].startswith("Prepped ")]
                if r["cat"] == "cancelled":
                    probs = [p for p in probs if p["type"] != "cancelled"]
                probs.append({"type": PREP_TYPE[r["cat"]], "text": r["action"], "prep": r["cat"]})
        elif any(p["text"].startswith("Not delivered after") for p in probs):
            # going to you (or not on the sheet): an email that says delivered / cancelled settles it
            if evidence(c, cache).get("verdict") in ("delivered", "cancelled", "refunded"):
                probs = [p for p in probs if not p["text"].startswith("Not delivered after")]
        tw = c.get("twin")
        if tw:   # same item, same shop and day, already further along on another card: probably logged twice on the sheet
            word = {"atprep": "at prep", "prepped": "prepped", "sent": "sent to Amazon", "live": "live"}.get(tw["stage"], tw["stage"])
            for p in probs:
                if p["type"] == "stuck" or (p["type"] == "missing" and p.get("prep") != "short"):
                    p["text"] = f"Already {word} on another card ({tw.get('qty') or '?'}×): if your purchases sheet has it twice remove the extra row. If not: {p['text']}"
        c["problems"] = probs
    return [r for r in res.get("rows") or [] if not r.get("cardId")]


def summary(res, orphans):
    """What the Purchases page shows about the portal: counts per check, read times and parcels with no order."""
    return {k: res.get(k) for k in ("portalUpdated", "portalCounts", "groups", "emailChecked")} | {"orphans": orphans}


def orders_to_check(result, cache, limit=40):
    """Order numbers on problem rows whose emails haven't been searched in EMAIL_TTL hours."""
    cutoff = (datetime.now() - timedelta(hours=EMAIL_TTL)).isoformat(timespec="minutes")
    todo = []
    for r in result.get("rows") or []:
        o = (r.get("order") or "").strip()
        if len(o) >= 5 and (cache.get(o, {}).get("checked") or "") < cutoff and o not in todo:
            todo.append(o)
    return todo[:limit]


def refresh_emails(orders):
    import prep_emails
    cache = load_email_cache()
    if not orders:
        return cache, []
    found, errors = prep_emails.search(orders)
    now = datetime.now().isoformat(timespec="minutes")
    for o, rows in found.items():
        cache[o] = {"checked": now, "verdict": prep_emails.verdict(rows), "emails": rows[:6]}
    EMAIL_CACHE.write_text(json.dumps(cache, ensure_ascii=False, indent=1), encoding="utf-8")
    return cache, errors


if __name__ == "__main__":
    import source2store
    cards = json.loads((ROOT / "purchases_last.json").read_text(encoding="utf-8")).get("cards") or []
    s2s = source2store.last()
    res = build(cards, s2s)
    print({k: v for k, v in res["groups"].items()})
    for r in res["rows"][:25]:
        print(f"[{r['cat']:9}] {r['title'][:40]:<40} | {r['store']} {r['order']} | {r['portal']} {r['received']}/{r['qty']} | £{r['value']} | {r['email'].get('verdict')} | {r['action'][:60]}")
