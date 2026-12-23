"""Cash position for the top of the Money page (user, 30 Oct 2026). PC only: never pushed to the web copy.

What you owe per card, bank cash, stock at cost, what Amazon owes, refunds due, the net position, cash tied up per
product and true profit. Everything comes from collectors the Command Centre already has:
  * Amex (main card + a supplementary card, AMEX_MAIN_LAST4 / AMEX_SUPP_LAST4 in .env), Revolut, Tide:
    bank_transactions.json (TrueLayer). The main card's balance already includes the supplementary card.
  * Capital on Tap (not on TrueLayer): its "Your monthly statement is ready" and "Your upcoming Direct Debit payment"
    emails in COT_INBOX (read only), plus the Capital on Tap CSV exports in bank_exports for the
    spending and repayments since the statement.
  * Metro Bank (METRO_LAST4 in .env; Amazon payouts land there, Capital on Tap is paid from it): CSV exports only, with no balance column.
  * Stock: Amazon FBA stock (SP-API, amz_state.json) and the Purchases cards for prep and in transit. Unit costs follow
    the claims hub's rules (your purchase records, then the cost in the SKU), as paid.
  * Amazon owes: SP-API settlement groups; the open one is the next payout.
  * Refunds due: Purchases cards charged but cancelled with no refund in the bank feed, or units missing at prep.
  * True profit: the month's profit from stock_report.json (SellerFuse from Nov 2026, Invenno before) minus prep invoices
    paid (bank), Capital on Tap interest and storage.
Test:  python cash.py
"""
import email
import email.utils
import html
import imaplib
import json
import re
import time
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import bank
import claims_hub
import important
import ledger
import spapi

ROOT = Path(__file__).parent
STATE = ROOT / "cash_state.json"     # Capital on Tap emails, Amazon payouts, storage fees (refreshed by the worker)
CHASE = ROOT / "chaser_state.json"   # refunds marked resolved (the old Insights chaser)
MANUAL = ROOT / "cash_manual.json"   # what you type in: Metro balance, Amex statement + due date, cards to leave out
COT_INBOX = spapi.load_env().get("COT_INBOX", "")   # the inbox that gets the Capital on Tap emails
COT_Q = {"statement": 'from:capitalontap.com subject:"monthly statement is ready" newer_than:120d',
         "dd": 'from:capitalontap.com subject:"upcoming Direct Debit" newer_than:60d'}
_ENV = spapi.load_env()
AMEX_MAIN = _ENV.get("AMEX_MAIN_LAST4", "1111")   # main Amex card (its balance includes the supplementary card)
AMEX_SUPP = _ENV.get("AMEX_SUPP_LAST4", "2222")   # supplementary Amex card
METRO = "Metro Bank ··" + _ENV.get("METRO_LAST4", "3333")


def _load(p, default):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return default


def _num(s):
    return float(s.replace(",", "")) if s else None


def _nice(iso):
    try:
        return f"{date.fromisoformat(iso[:10]):%d %b}".lstrip("0")
    except Exception:
        return iso or "—"


def _dmy(s):
    try:
        return datetime.strptime(s, "%d/%m/%Y").date().isoformat()
    except Exception:
        return None


# ---------- Capital on Tap: statement + Direct Debit emails ----------
def _mail_texts(query, n):
    """Newest n emails matching a Gmail search in the Capital on Tap inbox, as plain text (read only, BODY.PEEK)."""
    acc = next((a for a in important.imap_accounts() if a[0].lower() == COT_INBOX), None)
    if not acc:
        raise RuntimeError(f"{COT_INBOX} isn't connected")
    M = imaplib.IMAP4_SSL(acc[2], 993, timeout=40)
    out = []
    try:
        M.login(acc[0], acc[1])
        M.select('"[Gmail]/All Mail"', readonly=True)
        typ, data = M.uid("search", None, "X-GM-RAW", '"' + query.replace('"', '\\"') + '"')
        for u in reversed((data[0] or b"").split()[-n:]):
            typ, md = M.uid("fetch", u, "(BODY.PEEK[])")
            msg = email.message_from_bytes(next(p[1] for p in md if isinstance(p, tuple)))
            text = ""
            for part in msg.walk():
                if part.get_content_type() in ("text/html", "text/plain"):
                    t = part.get_payload(decode=True).decode(part.get_content_charset() or "utf-8", "ignore")
                    if part.get_content_type() == "text/html":
                        t = html.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"(?s)<style.*?</style>", " ", t)))
                    text = re.sub(r"\s+", " ", t)
                    break
            out.append((email.utils.parsedate_to_datetime(msg["Date"]).isoformat(timespec="minutes"), text))
    finally:
        try:
            M.logout()
        except Exception:
            pass
    return out


def _money_after(label, text):
    m = re.search(label + r"\s*-?£\s*([\d,]+\.\d\d)", text)
    return _num(m.group(1)) if m else None


def parse_statement(text):
    m = re.search(r"period (\d\d/\d\d/\d{4}) to (\d\d/\d\d/\d{4})", text)
    due = re.search(r"Payment Due Date\s*(\d\d/\d\d/\d{4})", text)
    s = {"from": _dmy(m.group(1)) if m else None, "to": _dmy(m.group(2)) if m else None,
         "opening": _money_after("Opening Balance", text), "spend": _money_after("Spend Activity", text),
         "repaid": _money_after("Repayment Activity", text), "interest": _money_after("Interest Applied", text),
         "closing": _money_after("Closing Balance", text), "minimum": _money_after("Minimum Payment Due", text),
         "due": _dmy(due.group(1)) if due else None}
    return s if s["closing"] is not None and s["to"] else None


def parse_dd(text):
    amt = _money_after("Amount", text)
    d = re.search(r"Date\s*(\d\d/\d\d/\d{4})", text)
    acct = re.search(r"account ending in (\d{4})", text)
    ref = re.search(r"reference:\s*([A-Z0-9]+)", text)
    return {"amount": amt, "date": _dmy(d.group(1)) if d else None, "account": acct.group(1) if acct else None,
            "ref": ref.group(1) if ref else None} if amt else None


def refresh_cot(st):
    stmts = [dict(parse_statement(t), email=at) for at, t in _mail_texts(COT_Q["statement"], 3) if parse_statement(t)]
    dds = [dict(parse_dd(t), email=at) for at, t in _mail_texts(COT_Q["dd"], 1) if parse_dd(t)]
    st["cot"] = {"statements": stmts, "dd": dds[0] if dds else None, "at": datetime.now().isoformat(timespec="minutes")}


# ---------- Amazon: settlement groups (next payout) and storage fees ----------
def refresh_payouts(st):
    c = spapi.Client(spapi.load_env())
    frm = (datetime.now(timezone.utc) - timedelta(days=21)).strftime("%Y-%m-%dT00:00:00Z")
    groups = c.get("/finances/v0/financialEventGroups", {"FinancialEventGroupStartedAfter": frm, "MaxResultsPerPage": 50})
    rows = []
    for g in (groups.get("payload") or {}).get("FinancialEventGroupList") or []:
        tot = g.get("OriginalTotal") or g.get("ConvertedTotal") or {}
        if tot.get("CurrencyCode") != "GBP":
            continue
        rows.append({"status": g.get("ProcessingStatus"), "transfer": g.get("FundTransferStatus"),
                     "start": (g.get("FinancialEventGroupStart") or "")[:10], "end": (g.get("FinancialEventGroupEnd") or "")[:10],
                     "paid": (g.get("FundTransferDate") or "")[:10], "amount": float(tot.get("CurrencyAmount") or 0),
                     "account": g.get("AccountTail")})
    st["payouts"] = {"groups": sorted(rows, key=lambda r: r["start"], reverse=True), "at": datetime.now().isoformat(timespec="minutes")}


def refresh_storage(st):
    """Storage and other service fees per month from Amazon's finance feed (last month + this month). Service fee events
    carry no date of their own, so each month is asked for separately (PostedAfter / PostedBefore)."""
    c = spapi.Client(spapi.load_env())
    this = date.today().replace(day=1)
    last = (this - timedelta(days=1)).replace(day=1)
    now = (datetime.now(timezone.utc) - timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
    out = {}
    for start, end in ((last, f"{this}T00:00:00Z"), (this, now)):
        fees = defaultdict(float)
        params = {"PostedAfter": f"{start}T00:00:00Z", "PostedBefore": end, "MaxResultsPerPage": 100}
        for _ in range(400):
            data = c.get("/finances/v0/financialEvents", params)
            payload = data.get("payload") or {}
            for ev in (payload.get("FinancialEvents") or {}).get("ServiceFeeEventList") or []:
                for f in ev.get("FeeList") or []:
                    fees[f.get("FeeType") or "Other"] += -float((f.get("FeeAmount") or {}).get("CurrencyAmount") or 0)
            if not payload.get("NextToken"):
                break
            params = {"NextToken": payload["NextToken"]}
            time.sleep(2.1)   # 0.5 requests a second
        out[start.strftime("%Y-%m")] = {k: round(v, 2) for k, v in fees.items()}
    st["fees"] = {"months": out, "at": datetime.now().isoformat(timespec="minutes")}


def refresh(force=False):
    """Called by the server's cash worker. Emails every 6 hours, payouts every 30 minutes, fees twice a day."""
    st = _load(STATE, {})
    errors = []
    now = time.time()
    for key, every, job in (("cot", 6 * 3600, refresh_cot), ("payouts", 30 * 60, refresh_payouts), ("fees", 12 * 3600, refresh_storage)):
        last = (st.get(key) or {}).get("at")
        age = now - datetime.fromisoformat(last).timestamp() if last else 1e9
        if force or age > every:
            try:
                job(st)
            except Exception as e:
                errors.append(f"{key}: {str(e)[:200]}")
    st["errors"] = errors
    STATE.write_text(json.dumps(st, indent=1), encoding="utf-8")
    return st


# ---------- Cards ----------
def cot_card(st, txns):
    cot = st.get("cot") or {}
    stmts = cot.get("statements") or []
    if not stmts:
        return {"name": "Capital on Tap", "connected": False,
                "note": f"No Capital on Tap statement email found in {COT_INBOX} in the last 4 months."}
    s = stmts[0]
    rows = [t for t in txns if (t.get("provider") or "").startswith("Capital on Tap") and t["date"] > s["to"]]
    export_to = max((t["date"] for t in txns if (t.get("provider") or "").startswith("Capital on Tap")), default=None)
    repaid = round(sum(t["amount"] for t in rows if t["amount"] > 0 and re.search(r"payment made", t["description"], re.I)), 2)
    balance = round(s["closing"] - sum(t["amount"] for t in rows), 2)   # spending adds, repayments and refunds take off
    still_due = round(max(0.0, s["closing"] - repaid), 2)
    dd = cot.get("dd") or {}
    return {"name": "Capital on Tap", "connected": True, "balance": balance, "balanceHow": "estimate",
            "statement": s["closing"], "statementTo": s["to"], "due": s["due"], "minimum": s["minimum"],
            "repaidSince": repaid, "stillDue": still_due, "interest": s["interest"], "exportTo": export_to,
            "dd": dd.get("amount"), "ddDate": dd.get("date"), "ddFrom": f"Metro Bank ··{dd['account']}" if dd.get("account") else None,
            "note": (f"Balance = statement £{s['closing']:,.2f} (to {_nice(s['to'])}) plus spending minus repayments in your Capital on Tap "
                     f"export up to {_nice(export_to)}. Payments after the export aren't counted until the next export.")}


def amex_card(live, txns, typed=None):
    src = {s["label"]: s for s in live.get("sources") or [] if s.get("provider") == "American Express"}
    main = next((s for k, s in src.items() if AMEX_MAIN in k), None)
    supp = next((s for k, s in src.items() if AMEX_SUPP in k), None)
    if not main:
        return {"name": f"Amex ··{AMEX_MAIN}", "connected": False, "note": "Amex isn't in the bank feed."}
    pays = sorted((t for t in txns if t["amount"] < 0 and re.search(r"american ?exp", t["description"], re.I)), key=lambda t: t["date"])
    last = pays[-1] if pays else None
    bal, lim = main.get("balance"), main.get("creditLimit")
    typed = typed or {}
    statement, due, at = typed.get("statement"), typed.get("due"), (typed.get("at") or "")[:10]
    # payments to Amex since you typed the statement in (they show as transfers out of Revolut / Metro)
    repaid = round(sum(-t["amount"] for t in pays if at and t["date"] >= at), 2) if statement else None
    return {"name": f"Amex ··{AMEX_MAIN} (+ ··{AMEX_SUPP})", "connected": True, "balance": bal, "balanceHow": "live", "limit": lim,
            "overLimit": round(bal - lim, 2) if bal is not None and lim and bal > lim else 0,
            "supplementary": supp.get("balance") if supp else None, "statement": statement, "due": due, "typedAt": at or None,
            "stillDue": round(max(0.0, statement - repaid), 2) if statement else None, "repaidSince": repaid, "dd": None, "editable": True,
            "ddFrom": f"{ledger.card_name(last['source'])} (you pay it by transfer)" if last else None,
            "lastPaid": {"amount": -last["amount"], "date": last["date"], "from": ledger.card_name(last["source"])} if last else None,
            "note": (f"··{AMEX_MAIN}'s balance already includes the supplementary card ··{AMEX_SUPP} "
                     f"(£{supp.get('balance', 0):,.2f} of it). " if supp else "") +
                    ("Statement and due date typed in by you on " + _nice(at) + "." if statement else
                     "Amex sends no statement amount or due date to the bank feed or by email: type them in from your statement.")}


# ---------- Bank cash ----------
def bank_cash(live, typed=None):
    rows = []
    for s in live.get("sources") or []:
        if s.get("kind") != "account":
            continue
        rows.append({"name": re.sub(r"\s*·\s*", " · ", s["label"]), "currency": s.get("currency"), "balance": s.get("balance"),
                     "gbp": s.get("balance") if s.get("currency") == "GBP" else None})
    m = typed or {}
    if m.get("balance") is not None:
        age = (date.today() - date.fromisoformat(m["at"][:10])).days
        rows.append({"name": METRO, "currency": "GBP", "balance": m["balance"], "gbp": m["balance"], "typed": True, "typedAt": m["at"],
                     "note": f"typed in by you {_nice(m['at'])}" + (f" ({age} days ago)" if age else " (today)") + ": Amazon payouts land here"})
    else:
        rows.append({"name": METRO, "currency": "GBP", "balance": None, "gbp": None, "notConnected": True, "typed": True,
                     "note": "Not on the bank feed: type today's balance in so it counts. Amazon payouts land here."})
    return rows


# ---------- Stock at cost ----------
def stock(cards, amz_state):
    leave_out = (_load(MANUAL, {}) or {}).get("excludeCards") or {}
    raw = (amz_state or {}).get("stockRaw") or []
    skus = {r["sku"]: r.get("asin") for r in raw}
    costs = claims_hub._load_costs(skus)
    per = defaultdict(lambda: {"asin": None, "title": "", "amazon": 0.0, "inbound": 0.0, "prep": 0.0, "transit": 0.0,
                               "unitsAmazon": 0, "unitsInbound": 0, "unitsPrep": 0, "unitsTransit": 0})
    nocost = {"units": 0, "skus": 0}
    for r in raw:
        at = (r.get("available") or 0) + (r.get("reserved") or 0) + (r.get("researching") or 0) + (r.get("unfulfillable") or 0)
        inb = r.get("inbound") or 0
        if not at and not inb:
            continue
        unit = costs.get(r["sku"]) or claims_hub._sku_cost(r["sku"])
        if not unit or unit < 0.05:   # 0 / 0.01 in a SKU is a placeholder, not a cost
            nocost["units"] += at + inb
            nocost["skus"] += 1
            continue
        p = per[r.get("asin") or r["sku"]]
        p["asin"], p["title"] = r.get("asin"), p["title"] or r.get("title") or ""
        p["amazon"] += at * unit
        p["inbound"] += inb * unit
        p["unitsAmazon"] += at
        p["unitsInbound"] += inb
    for c in cards:
        if (c.get("cancelled") or c.get("personal") or c["id"] in leave_out
                or c.get("stage") not in ("ordered", "shipped", "delivered", "atprep", "prepped")):
            continue
        inv = c.get("inv") or {}
        value = c["total"] if c.get("total") and c.get("currency") in ("£", "GBP", None) else (inv.get("unit") or 0) * (c.get("qty") or 0)
        if not value:
            continue
        where = "transit" if c["stage"] in ("ordered", "shipped") else "prep"
        p = per[inv.get("asin") or ("card:" + c["id"])]
        p["asin"], p["title"] = inv.get("asin") or p["asin"], p["title"] or inv.get("title") or c.get("title") or ""
        p[where] += value
        p["units" + where.title()] += c.get("qty") or 0
    rows = []
    for k, p in per.items():
        p = {x: (round(v, 2) if isinstance(v, float) else v) for x, v in p.items()}
        p["total"] = round(p["amazon"] + p["inbound"] + p["prep"] + p["transit"], 2)
        rows.append(p)
    rows.sort(key=lambda r: r["total"], reverse=True)
    tot = {k: round(sum(r[k] for r in rows), 2) for k in ("amazon", "inbound", "prep", "transit", "total")}
    return {"totals": tot, "products": rows, "noCost": nocost, "stockAt": (amz_state or {}).get("stockAt")}


# ---------- Refunds due (also rows on Money at stake) ----------
def mark_refund(key, resolved):
    """Done on a Money at stake refund or missing-units row drops it from Refunds due too (from insights.py, 2 Nov 2026)."""
    st = _load(CHASE, {})
    s = st.setdefault(key, {"firstSeen": datetime.now().isoformat(timespec="minutes")})
    if resolved:
        s["resolved"] = datetime.now().isoformat(timespec="minutes")
    else:
        s.pop("resolved", None)
    CHASE.write_text(json.dumps(st, indent=1), encoding="utf-8")


def refunds(cards):
    """Charged but cancelled with no refund seen in the bank feed, or units paid for but missing at prep."""
    resolved = {k for k, v in _load(CHASE, {}).items() if v.get("resolved")}
    out, now = [], datetime.now()
    for c in cards:
        if c["id"] in resolved:
            continue
        for p in c.get("problems") or []:
            amt, kind = None, None
            m = re.match(r"Cancelled but charged £([\d,]+\.\d\d)", p["text"])
            if m:
                amt, kind = _num(m.group(1)), "refund"
                action = f"Chase {c['source']} for the £{amt:,.2f} refund (order {c.get('order') or '—'})"
            elif p["type"] == "missing":
                n = re.match(r"(\d+) missing", p["text"])
                qty = min(int(n.group(1)), c.get("qty") or 1) if n else 0
                value = (c.get("amended") or {}).get("value") or c.get("total")   # a part-cancelled order's total is still the full charge
                unit = (value / c["qty"]) if value and c.get("qty") else (c.get("inv") or {}).get("unit")
                if qty and unit:
                    amt, kind, action = round(unit * qty, 2), "missing", p["text"]
            if amt:
                start = (c.get("events") or {}).get("cancelled") or c.get("orderedAt") or now.isoformat()
                out.append({"key": f"{kind}|{c['id']}", "card": c["id"], "kind": kind, "amount": amt, "since": start[:10],
                            "title": f"{c['source']} · {c.get('qty') or ''}× {(c.get('title') or '')[:60]}", "action": action,
                            "link": c.get("link"), "order": c.get("order"), "paidWith": (c.get("payment") or {}).get("source")})
    return out


# ---------- True profit ----------
def profit(st, txns):
    rep = _load(ROOT / "stock_report.json", {}) or {}
    months = {r["month"]: r for r in rep.get("months") or []}
    this = date.today().strftime("%Y-%m")
    last = (date.today().replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
    answers = ledger.load_answers()
    prep = defaultdict(float)
    for t in txns:
        if t["amount"] < 0 and ledger.categorise(t, answers)[0] == "Prep fees":
            prep[t["date"][:7]] += -t["amount"]
    interest = defaultdict(float)
    for s in ((st.get("cot") or {}).get("statements") or []):
        if s.get("interest") is not None:
            interest[s["to"][:7]] += s["interest"]
    fees = (st.get("fees") or {}).get("months") or {}
    out = []
    for m, label in ((last, "Last month"), (this, "Month to date")):
        r = months.get(m)
        if not r or r.get("plMissing"):
            out.append({"month": m, "label": label, "missing": "SellerFuse's figures for this month aren't saved yet "
                        "(they arrive with the FBA refresh; if SellerFuse is logged out double-click connect-sellerfuse.bat)."})
            continue
        f = fees.get(m) or {}
        storage = round(sum(v for k, v in f.items() if "Storage" in k), 2)
        other = round(sum(v for k, v in f.items() if "Storage" not in k), 2)
        amazon = round(r["sales"] - r["cogs"] - r["profit"], 2)
        true = round(r["profit"] - prep[m] - interest[m] - storage - other, 2)
        out.append({"month": m, "label": label, "sales": r["sales"], "amazonFeesVat": amazon, "cogs": r["cogs"],
                    "invennoProfit": r["profit"], "prep": round(prep[m], 2), "interest": round(interest[m], 2),
                    "storage": storage, "otherFees": other, "otherFeeTypes": sorted(k for k in f if "Storage" not in k),
                    "trueProfit": true, "partial": m == this, "invennoAt": rep.get("updated"), "profitSource": r.get("source") or "invenno",
                    "backfillPending": bool(rep.get("backfillPending"))})
    return out


def build(cards, live=None, amz_state=None):
    st = _load(STATE, {})
    typed = _load(MANUAL, {}) or {}
    live = live or bank.cached()
    txns, _ = bank.ledger_transactions()
    cot = cot_card(st, txns)
    amex = amex_card(live, txns, typed.get("amex"))
    cash = bank_cash(live, typed.get("metro"))
    stk = stock(cards, amz_state if amz_state is not None else _load(ROOT / "amz_state.json", {}))
    refs = refunds(cards)
    groups = (st.get("payouts") or {}).get("groups") or []
    open_g = [g for g in groups if g["status"] == "Open"]
    owes = round(sum(g["amount"] for g in open_g), 2) if (st.get("payouts") or {}).get("at") else None
    recent = [g for g in groups if g["status"] == "Closed"][:4]
    owe_cards = round(sum(c["balance"] for c in (amex, cot) if c.get("connected") and c.get("balance") is not None), 2)
    cash_gbp = round(sum(r["gbp"] or 0 for r in cash), 2)
    ref_total = round(sum(r["amount"] for r in refs), 2)
    net = round(cash_gbp + stk["totals"]["total"] + (owes or 0) + ref_total - owe_cards, 2)
    return {"updated": datetime.now().strftime("%Y-%m-%d %H:%M"), "cards": [amex, cot], "oweCards": owe_cards,
            "cash": cash, "cashTotal": cash_gbp, "stock": stk,
            "amazon": {"owes": owes, "open": open_g, "recent": recent, "at": (st.get("payouts") or {}).get("at")},
            "refunds": refs, "refundsTotal": ref_total, "net": net,
            "netNote": "Cash in your banks + stock at cost + Amazon's next payout + refunds due − card balances. " +
                       ("Metro is the balance you typed in." if (typed.get("metro") or {}).get("balance") is not None
                        else "Metro isn't in here until you type its balance in."),
            "leftOut": [{"id": k, "note": v} for k, v in (typed.get("excludeCards") or {}).items()],
            "profit": profit(st, txns), "errors": st.get("errors") or [], "sources": {k: (st.get(k) or {}).get("at") for k in ("cot", "payouts", "fees")}}


if __name__ == "__main__":
    import sys
    s = refresh(force="force" in sys.argv)
    print("errors:", s.get("errors"))
    d = build((_load(ROOT / "purchases_last.json", {}) or {}).get("cards") or [])
    print(json.dumps({k: d[k] for k in ("cards", "oweCards", "cashTotal", "amazon", "refundsTotal", "net", "profit")}, indent=1, default=str)[:4000])
    print("stock", d["stock"]["totals"], d["stock"]["noCost"])


def save_typed(metro=None, amex=None):
    """The Metro balance and the Amex statement + due date you type in on the Money page."""
    d = _load(MANUAL, {}) or {}
    now = datetime.now().isoformat(timespec="minutes")
    if metro is not None:
        d["metro"] = {"balance": round(float(metro), 2), "at": now}
    if amex is not None:
        st, due = amex.get("statement"), amex.get("due")
        if st in (None, "") and not due:
            d.pop("amex", None)
        else:
            date.fromisoformat(due)   # must be a real date
            d["amex"] = {"statement": round(float(st), 2), "due": due, "at": now}
    MANUAL.write_text(json.dumps(d, indent=1, ensure_ascii=False), encoding="utf-8")
    return d
