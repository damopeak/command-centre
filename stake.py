"""Money at stake: every open item with money attached, largest first, for the weekly close-the-loops slot
(Sunday 18:00; user, 30 Oct 2026). Top of the Home page, PC only: never pushed to the web copy.

Built from what the other modules already produce:
  * refunds owed and units missing at prep: cash.refunds() (Purchases cards + the bank feed)
  * claims ready to file or close to their deadline, and reimbursements pending: the claims hub
  * card payments due: cash.py (Amex from the bank feed, Capital on Tap from its statement emails)
  * missing VAT invoices, valued at the VAT on them: the VAT invoice chaser (grouped per shop)
  * unspent gift / refund cards: stake_manual.json (typed in; there's no feed for them)
Done ticks are kept in stake_done.json. A ticked row comes back if its amount changes.
"""
import json
import re
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).parent
DONE = ROOT / "stake_done.json"       # {"items": {key: {"at", "amount"}}, "cleared": iso}
MANUAL = ROOT / "stake_manual.json"   # {"items": [{"key", "title", "amount", "since", "action", "link"}]}
CLAIM_SOON = 14                       # days left that make a claim urgent
VAT_GROUPS = {   # VAT chaser status -> what it means and what to do
    "missing": ("chased twice, no invoice", "Ask {s} again or download it from your account"),
    "reminded": ("asked and reminded, waiting", "Wait for {s}'s reply or download it from your account"),
    "requested": ("asked, waiting for the invoice", "Wait for {s}'s reply (a reminder goes after 7 days)"),
    "no contact": ("no email address to ask", "Download the invoices from your {s} account or find their email"),
    "bad address": ("the request never arrived", "Download the invoices from your {s} account or find their real email"),
    "replied": ("the shop wrote back", "Read {s}'s reply"),
    "wrong account": ("the order is on an email I can't send from", "Ask {s} from the order's email or download it from your account"),
    "invoice link in email": ("invoice link is in the email", "Open the {s} email and save the invoice"),
    "invoice in email": ("invoice is in the email", "Save the invoice from the {s} email"),
}


def _load(p, default):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return default


def _d(iso):
    """2026-10-30 -> 30 Oct"""
    try:
        return f"{date.fromisoformat(iso[:10]):%d %b}".lstrip("0")
    except Exception:
        return iso or "—"


def _days(since):
    try:
        return (date.today() - date.fromisoformat(since[:10])).days
    except Exception:
        return None


def _row(key, kind, amount, title, action, since=None, link=None, page=None, estimate=False, urgent=False, due=None):
    return {"key": key, "kind": kind, "amount": round(amount, 2), "title": title, "action": action, "since": since,
            "age": _days(since) if since else None, "due": due, "link": link, "page": page or "#overview",
            "estimate": estimate, "urgent": urgent}


def _claims(claims):
    out = []
    for c in claims or []:
        if c.get("stage") == "found" and not c.get("opensIn") and c.get("value"):
            soon = c.get("daysLeft") is not None and c["daysLeft"] <= CLAIM_SOON
            left = f" · {c['daysLeft']} days left" if c.get("daysLeft") is not None else ""
            out.append(_row(f"claim|{c['key']}", "Claim to file", c["value"], f"{c['type']} · {c.get('units') or ''}× {(c.get('title') or '')[:60]}",
                            f"File it on the Claims page{left}", since=c.get("firstSeen") or c.get("date"), page="#claims", urgent=soon))
        elif c.get("stage") == "filed" and c.get("value"):
            case = f" (case {c['caseId']})" if c.get("caseId") else ""
            out.append(_row(f"reimb|{c['key']}", "Reimbursement pending", c["value"], f"{c['type']} · {(c.get('title') or '')[:60]}",
                            f"Filed{case}: wait for Amazon or reply on the case", since=c.get("filedAt") or c.get("firstSeen"), page="#claims"))
    return out


def _cards(cash):
    out = []
    for c in cash.get("cards") or []:
        if not c.get("connected"):
            continue
        if c["name"].startswith("Capital on Tap") and c.get("stillDue"):
            dd = f" The £{c['dd']:,.2f} Direct Debit from {c['ddFrom']} is set for {_d(c['ddDate'])}." if c.get("dd") else ""
            out.append(_row(f"card|cot|{c['statementTo']}", "Card payment due", c["stillDue"], "Capital on Tap statement",
                            f"Pay £{c['stillDue']:,.2f} by {_d(c['due'])} (statement £{c['statement']:,.2f}, £{c['repaidSince']:,.2f} paid since)."
                            + dd, since=c["statementTo"], page="#money", due=c.get("due"),
                            urgent=bool(c.get("due") and c["due"] <= date.today().isoformat())))
        elif c["name"].startswith("Amex") and c.get("statement") and c.get("stillDue"):
            out.append(_row(f"card|amex|{c['due']}", "Card payment due", c["stillDue"], "Amex statement",
                            f"Pay £{c['stillDue']:,.2f} by {_d(c['due'])} (statement £{c['statement']:,.2f}, £{c['repaidSince'] or 0:,.2f} paid since you typed it in)."
                            + (f" The card is £{c['overLimit']:,.2f} over its limit." if c.get("overLimit") else ""),
                            page="#money", due=c["due"], urgent=c["due"] <= date.today().isoformat() or bool(c.get("overLimit"))))
        elif c["name"].startswith("Amex") and c.get("balance") and not c.get("statement"):
            over = f", £{c['overLimit']:,.2f} over the £{c['limit']:,.0f} limit" if c.get("overLimit") else ""
            last = f" Last paid £{c['lastPaid']['amount']:,.2f} on {_d(c['lastPaid']['date'])} from {c['lastPaid']['from']}." if c.get("lastPaid") else ""
            out.append(_row(f"card|amex|{date.today():%Y-%m}", "Card payment due", c["balance"], "Amex balance (includes the supplementary card)",
                            f"Pay it down{over}. Type the statement and due date in on the Money page." + last, page="#money", urgent=bool(c.get("overLimit"))))
    return out


def _vat(vat, cards, history):
    totals, cancelled = {}, set()
    for c in list(history.values()) + list(cards):
        k = re.sub(r"[^A-Z0-9]", "", str(c.get("order") or "").upper())
        if k and c.get("cancelled"):
            cancelled.add(k)   # no invoice is owed on a cancelled order
        if k and c.get("total") and c.get("currency") in ("£", None):
            totals[k] = c["total"]
    groups = defaultdict(lambda: {"vat": 0.0, "n": 0, "est": 0, "unknown": 0, "oldest": None, "orders": []})
    for o in (vat or {}).get("orders") or []:
        if o.get("status") not in VAT_GROUPS or re.sub(r"[^A-Z0-9]", "", str(o.get("order") or o["key"]).upper()) in cancelled:
            continue
        v, est = o.get("vat"), False
        if not v:
            t = totals.get(re.sub(r"[^A-Z0-9]", "", str(o.get("order") or o["key"]).upper()))
            v, est = (round(t / 6, 2), True) if t else (0, False)   # UK prices include 20% VAT: VAT = total / 6
        g = groups[(o.get("supplier") or "Unknown shop", o["status"])]
        g["vat"] += v or 0
        g["n"] += 1
        g["est"] += est
        g["unknown"] += not v
        g["orders"].append(o.get("order") or o["key"])
        g["oldest"] = min(filter(None, [g["oldest"], o.get("orderDate")]), default=None)
    out = []
    for (shop, status), g in groups.items():
        what, todo = VAT_GROUPS[status]
        title = f"{shop}: {g['n']} VAT invoice{'s' if g['n'] > 1 else ''} missing ({what})"
        act = todo.format(s=shop) + f" · orders {', '.join(g['orders'][:4])}{'…' if len(g['orders']) > 4 else ''}"
        if g["unknown"]:
            act += f" · VAT not known for {g['unknown']}"
        out.append(_row(f"vat|{shop}|{status}", "VAT invoice missing", g["vat"], title, act, since=g["oldest"],
                        page="#purchases", estimate=bool(g["est"])))
    return out


def _manual():
    return [_row(m["key"], m.get("kind") or "Gift / refund card", float(m["amount"]), m["title"], m.get("action") or "Spend it",
                 since=m.get("since"), link=m.get("link"), page=m.get("page") or "#overview")
            for m in (_load(MANUAL, {}) or {}).get("items") or []]


def build(cards, claims, vat, cash, history=None):
    rows = ([_row(r["key"], "Refund owed" if r["kind"] == "refund" else "Units missing", r["amount"], r["title"], r["action"],
                  since=r["since"], link=r.get("link"), page="#purchases") for r in cash.get("refunds") or []]
            + _claims(claims) + _cards(cash) + _vat(vat, cards, history or {}) + _manual())
    done = _load(DONE, {}) or {}
    ticks = done.get("items") or {}
    shown, hidden = [], 0
    for r in rows:
        t = ticks.get(r["key"])
        if t and abs((t.get("amount") or 0) - r["amount"]) < 0.01:
            hidden += 1
            continue
        if t:
            r["changed"] = f"was £{t['amount']:,.2f} when you ticked it on {t['at'][:10]}"
        shown.append(r)
    shown.sort(key=lambda r: r["amount"], reverse=True)
    by_kind = defaultdict(float)
    for r in shown:
        by_kind[r["kind"]] += r["amount"]
    return {"updated": datetime.now().strftime("%Y-%m-%d %H:%M"), "rows": shown, "total": round(sum(r["amount"] for r in shown), 2),
            "byKind": {k: round(v, 2) for k, v in sorted(by_kind.items(), key=lambda x: -x[1])}, "doneCount": hidden,
            "lastCleared": done.get("cleared")}


def set_done(key, amount, on=True):
    d = _load(DONE, {}) or {}
    items = d.setdefault("items", {})
    if on:
        items[key] = {"at": datetime.now().isoformat(timespec="minutes"), "amount": round(float(amount), 2)}
    else:
        items.pop(key, None)
    DONE.write_text(json.dumps(d, indent=1), encoding="utf-8")


def set_cleared():
    d = _load(DONE, {}) or {}
    d["cleared"] = datetime.now().isoformat(timespec="minutes")
    DONE.write_text(json.dumps(d, indent=1), encoding="utf-8")
    return d["cleared"]


def add_manual(title, amount, action="", since=None):
    d = _load(MANUAL, {}) or {}
    key = "manual|" + datetime.now().strftime("%Y%m%d%H%M%S")
    d.setdefault("items", []).append({"key": key, "title": title[:120], "amount": round(float(amount), 2),
                                      "action": action[:200] or "Spend it", "since": since or date.today().isoformat()})
    MANUAL.write_text(json.dumps(d, indent=1, ensure_ascii=False), encoding="utf-8")
    return key
