"""Business spending ledger: categorise every bank/card transaction, match stock payments to purchases,
and raise questions for anything unclear. Learns from the user's answers (merchant -> category).

Categories are the ones the user chose (business basics, overheads, travel & food) plus Transfers / Other.
Answers live in bank_answers.json: {"txn": {txn_id: category}, "rules": {merchant_key: category}}.
"""
import json
import re
from datetime import date, datetime, timedelta
from pathlib import Path

from spapi import load_env

_OWN = load_env().get("OWN_COMPANY_NAME", "").strip().lower()
OWN_COMPANY_RX = (f"|^from {re.escape(_OWN)}|{re.escape(_OWN)}" if _OWN else "")

ROOT = Path(__file__).parent
ANSWERS = ROOT / "bank_answers.json"

CATEGORIES = ["Stock", "Prep fees", "Shipping & postage", "Amazon fees", "Amazon payouts", "Refunds",
              "Software & subscriptions", "Phone & internet", "Accountant", "Bank fees",
              "Fuel", "Train", "Parking", "Meals", "Tax (VAT / HMRC)", "Director's loan", "Transfers", "Other / not sure"]
# Director's loan (23 Oct 2026): money the user moves between their personal account and the business. Like Transfers it is
# neither spending nor income, but it is kept apart so the director's loan account balance can be seen.

STORES = r"amazon|amzn|currys|argos|b&q|diy\.com|tradepoint|john ?lewis|costco|superdrug|boots|lookfantastic|very\.co|ebuyer|toolstation|screwfix|game digital|game\.co|harvey ?norman|sports ?direct|a1 ?tech|approved ?food|lloyds ?pharmacy|awd-?it|scan computers|box\.co|ao\.com|wilko|smyths|the entertainer|tesco|asda|sainsbury|morrisons|home ?bargains|b&m|aldi|lidl|b ?q limited|tendr|garmin|egift|gift ?card|selfridges|pokemon center|perfumesclub|allbeauty|zatu|sharkninja|central computers|crampton|jarrold|everup|very\b|next\b|tassimo|harrods|notino|feelunique|cult beauty|space nk|boots|hamleys|lego|nintendo|currys business|amazon business|ebay|paypal \*amazon"
RULES = [  # (regex on merchant + description, category, money direction: "out"/"in"/None)
    (r"unpaid direct debit|returned direct debit|direct debit return|unpaid dd\b|returned dd\b", "Transfers", None),   # a bounced card repayment, not income
    (r"amazon (eu|payments)|amzn mktp payout|amazon\.co\.uk.*(settlement|disbursement)|amazon services europe", "Amazon payouts", "in"),
    (r"amazon (seller|selling|fba)|seller ?fees|amazon advertising|amzn ads", "Amazon fees", "out"),
    (STORES, "Refunds", "in"),
    (STORES, "Stock", "out"),
    (r"prep|fulfil|source ?2 ?store|s2s|3pl|warehouse", "Prep fees", "out"),
    (r"royal ?mail|parcelforce|evri|hermes|dpd|\bups\b|fedex|dhl|yodel|inpost|parcel2go|parcel ?monkey|parcelhero|packlink|post office", "Shipping & postage", "out"),
    (r"invenno|keepa|selleramp|\bsas\b|discord|anthropic|claude|openai|chatgpt|google|microsoft|adobe|shopify|netlify|sourcing tool|leadsite ?deals|"
     r"leadsite ?deal|reclaimhq|skyridge|tactical ?arbitrage|jungle ?scout|helium|canva|notion|zoom|dropbox|icloud|apple\.com/bill|patreon|whop|airtable|tailscale|truelayer", "Software & subscriptions", "out"),
    (r"\bee\b|vodafone|\bo2\b|three\.co|\bthree\b|\bbt\b|sky (digital|broadband)|virgin media|giffgaff|tesco mobile|id mobile|hyperoptic|plusnet|talktalk", "Phone & internet", "out"),
    (r"accountan|accounting|bookkeep|intuit|qbooks|xero|quickbooks|freeagent|crunch|companies house", "Accountant", "out"),
    (r"\bfee\b|fees|interest|charge|annual fee|late payment|fx fee|non-sterling", "Bank fees", "out"),
    (r"shell|\bbp\b|esso|texaco|jet petrol|gulf|sainsbury.?s petrol|tesco petrol|asda petrol|fuel|petrol", "Fuel", "out"),
    (r"trainline|\btfl\b|transport for london|lner|gwr|avanti|southern rail|thameslink|c2c|greater anglia|southeastern|national rail|uber(?! eats)|bolt\.eu|addison lee", "Train", "out"),
    (r"ncp|ringgo|paybyphone|justpark|parking|apcoa|q-park|euro car parks", "Parking", "out"),
    (r"pret|mcdonald|costa|starbucks|greggs|deliveroo|uber ?eats|just ?eat|nando|kfc|subway|wagamama|five guys|leon|itsu|caffe nero|burger king|domino|pizza|restaurant|cafe|coffee", "Meals", "out"),
    (r"transfer|balance migration|payment received|direct debit payment|repayment|thank you for your payment|top.?up|to savings|from savings|save the change|"
     r"(^|\s)to american exp|american express|(^|\s)to capital on tap|capital on tap|money added from|payment made \(|exchanged to" + OWN_COMPANY_RX, "Transfers", None),
]


def load_answers():
    try:
        return json.loads(ANSWERS.read_text(encoding="utf-8"))
    except Exception:
        return {"txn": {}, "rules": {}}


def merchant_key(t):
    """Stable key for 'the same merchant' so one answer covers future payments.
    Drops payment-processor prefixes (PAYPAL *, SP ), towns after double spaces and reference codes with digits."""
    s = (t.get("merchant") or t.get("description") or "").lower().strip()
    s = re.split(r"\s{2,}", s)[0]                                         # Amex: "MERCHANT     TOWN"
    s = re.sub(r"^(paypal|sp|sq|sumup|zettle|izettle|stripe|gc|pp)\s*\*\s*", "", s)   # PAYPAL *B Q LIMITED -> b q limited
    s = " ".join(w for w in re.split(r"[\s*]+", s) if not re.search(r"\d", w))      # drop codes like BT7LQ09S4
    s = re.sub(r"[^a-z& ]+", " ", s)
    words = [w for w in s.split() if len(w) > 1 and w not in {"ltd", "limited", "uk", "gb", "london", "www", "com", "co"}]
    return " ".join(words[:3]) or s.strip()[:20]


def answer(txn_id, category, merchant=None, remember=True):
    return answer_many([{"id": txn_id, "category": category, "merchantKey": merchant}], remember)


def answer_many(items, remember=True):
    """Save several answers in one write (the Money page's 'Confirm all guesses')."""
    a = load_answers()
    for it in items:
        a["txn"][it["id"]] = it["category"]
        if remember and it.get("merchantKey"):
            a["rules"][it["merchantKey"]] = it["category"]
    ANSWERS.write_text(json.dumps(a, indent=1, ensure_ascii=False), encoding="utf-8")
    return a


def categorise(t, answers):
    if t["id"] in answers["txn"]:
        return answers["txn"][t["id"]], "you"
    mk = merchant_key(t)
    if mk in answers["rules"]:
        return answers["rules"][mk], "learned"
    text = f"{t.get('merchant', '')} {t.get('description', '')}".lower()
    direction = "in" if (t.get("amount") or 0) > 0 else "out"
    for rx, cat, d in RULES:
        if (d is None or d == direction) and re.search(rx, text, re.I):
            return cat, "rule"
    return None, None

NICE = [  # merchant text -> store name shown on the tracker
    (r"amazon\.de|amazon de", "Amazon DE"), (r"amazon\.it|amazon it", "Amazon IT"), (r"amazon\.fr|amazon fr", "Amazon FR"),
    (r"amazon\.es|amazon es", "Amazon ES"), (r"amazon business", "Amazon Business"), (r"amazon eu sarl|www\.amazon\b(?!\.co)", "Amazon EU"),
    (r"amazon|amzn", "Amazon UK"), (r"currys", "Currys"), (r"argos", "Argos"), (r"b ?& ?q|b q limited|diy\.com", "B&Q"),
    (r"tradepoint", "TradePoint"), (r"john ?lewis", "John Lewis"), (r"costco", "Costco"), (r"\bvery\b", "Very"), (r"ebay", "eBay"),
    (r"selfridges", "Selfridges"), (r"lookfantastic", "Lookfantastic"), (r"superdrug", "Superdrug"), (r"boots", "Boots"),
    (r"smyths", "Smyths"), (r"screwfix", "Screwfix"), (r"toolstation", "Toolstation"), (r"ebuyer", "Ebuyer"), (r"a1 ?tech|omnibytes", "A1Techdeals"),
    (r"sharkninja", "SharkNinja"), (r"garmin", "Garmin"), (r"tassimo", "Tassimo"), (r"pokemon center", "Pokémon Center"),
    (r"perfumesclub", "PerfumesClub"), (r"hsamuel|h samuel", "H Samuel"), (r"sgs-?engineering", "SGS Engineering"),
    (r"baby mori", "Mori"), (r"fragrance shop|tfsstores", "The Fragrance Shop"), (r"marks elec", "Marks Electrical"),
    (r"logitech", "Logitech"), (r"haier", "Haier"), (r"historic ?roy", "Historic Royal Palaces"), (r"myprotein", "Myprotein"),
    (r"halfords", "Halfords"), (r"netxl", "NetXL"), (r"manuka doctor", "Manuka Doctor"), (r"sonova", "Sonova"), (r"amicum", "Amicum Team"), (r"playstation", "PlayStation Store"), (r"allbeauty", "allbeauty"), (r"tk ?maxx|tendr", "TK Maxx"), (r"harvey ?norman", "Harvey Norman"),
]


def store_name(t):
    text = f"{t.get('merchant', '')} {t.get('description', '')}".lower()
    for rx, name in NICE:
        if re.search(rx, text):
            return name
    raw = re.split(r"\s{2,}| - ", (t.get("merchant") or t.get("description") or "").strip())[0]
    raw = re.sub(r"^(paypal|sp|sq|sumup)\s*\*\s*", "", raw, flags=re.I)
    raw = re.sub(r"\b(ltd|limited|uk|online|www\.|\.com|\.co\.uk)\b", "", raw, flags=re.I).strip(" .*-")
    return raw.title()[:30] or "Unknown"


def card_name(source):
    """Short account/card label: 'American Express · Business Gold Supplementary Charge ··1234' -> 'Amex ··1234'."""
    s = (source or "").strip()
    m = re.search(r"··\s*(\d+)", s)
    last4 = m.group(1)[-4:] if m else ""
    if re.match(r"amex|american express", s, re.I):
        return f"Amex ··{last4}" if last4 else "Amex"
    if re.match(r"capital on tap", s, re.I):
        return f"Capital on Tap ··{last4}" if last4 else "Capital on Tap"
    if re.match(r"revolut", s, re.I):
        if re.search(r"business" + (f"|{re.escape(_OWN)}" if _OWN else ""), s, re.I):
            return "Revolut Business"
        return "Revolut · " + s.split("·")[-1].strip()
    if re.match(r"tide", s, re.I):
        return "Tide"
    return s


PERSON = re.compile(r"^(to|from) [A-Za-z'-]+( [A-Za-z'-]+){1,2}$", re.I)    # bank transfer to/from a named person
COMPANY = re.compile(r"\b(ltd|limited|llp|plc|inc|gmbh|ecommerce|trading|retail|store|shop|electrical|direct|uk)\b", re.I)


def guess(t, known_stores):
    """Best guess for an unsorted payment, shown pre-filled so the user only has to confirm it."""
    text = f"{t.get('merchant', '')} {t.get('description', '')}"
    raw = re.split(r"\s{2,}| - ", (t.get("merchant") or t.get("description") or "").strip())[0].strip()
    out = (t.get("amount") or 0) < 0
    if re.search(r"\bhmrc\b", text, re.I):
        return "Tax (VAT / HMRC)", ("VAT refund from HMRC" if not out else "tax paid to HMRC") + ", not spending or sales"
    if re.search(r"tide platform", text, re.I) or (not out and re.match(r"tide", t.get("source") or "", re.I) and re.search(r"apple pay|google pay|top.?up", text, re.I)):
        return "Transfers", "money moved to or from your Tide account"
    if re.search(r"\bwise\b", text, re.I):
        return "Other / not sure", "money sent with Wise: who was it to?"
    if re.search(r"frasers group financial", text, re.I):
        return ("Stock", "Frasers Plus repayment: Sports Direct / Frasers stock bought on credit") if out else ("Refunds", "Frasers Plus credit")
    if re.search(r"\bB0[A-Z0-9]{8}\b|\bx\s?\d+\b", text):
        return ("Stock", "has a product code or quantity in the reference") if out else ("Refunds", "has a product code in the reference")
    name = store_name(t).lower()
    if name in known_stores:
        return ("Stock", f"you've bought stock from {store_name(t)} before") if out else ("Refunds", f"{store_name(t)} is one of your suppliers")
    if PERSON.match(raw) and not COMPANY.search(raw):
        return "Other / not sure", "bank transfer with a person"
    if not out and re.search(r"\bakinyemi\b", text, re.I):
        return "Other / not sure", "money from family"
    if out and re.search(r"amex|american express|capital on tap|revolut", t.get("source") or "", re.I) and not re.match(r"to ", raw, re.I):
        return "Stock", "card payment to a shop (your stock cards)"
    if out and COMPANY.search(raw):
        return "Stock", "payment to a company"
    return ("Stock", "most payments out are stock") if out else ("Refunds", "money back from a company")


def _eur_ok(gbp, eur):
    return 0.80 * eur <= gbp <= 0.93 * eur      # EUR orders on GBP cards (rate + card FX fee)


def _site_rx(source):
    """The shop's name as the bank writes it: letters may run together or be split ("Perfume's Club" -> "PerfumesClubCOM",
    "H.Samuel" -> "H Samuel"), and "The Fragrance Shop" is "fragrance", not "the"."""
    s = source.lower()
    if s.startswith("amazon"):
        return r"amazon|amzn"
    words = [w for w in re.findall(r"[a-z0-9]+", s.replace("'", "").replace("’", "")) if w not in ("the", "of", "and", "uk", "ltd", "shop", "store")]
    if not words:
        return re.escape(s)
    key = words[0] if len(words[0]) >= 4 or len(words) == 1 else words[0] + words[1]
    return r"[\W_]*".join(map(re.escape, key))


def match_purchases(cards, txns):
    """Attach a payment to each purchase card; flag charged twice / not charged / cancelled-but-charged."""
    debits = [t for t in txns if (t.get("amount") or 0) < 0]
    credits = [t for t in txns if (t.get("amount") or 0) > 0]
    used, refunds_used = set(), set()   # one refund settles one order (two £1,485 Sonos orders, one refund = one still owed)
    today = date.today()
    same = {}
    for c in cards:  # identical orders (same site + total) placed close together
        if c.get("total"):
            same.setdefault((c["source"], round(float(c["total"]), 2)), []).append(datetime.fromisoformat(c["orderedAt"][:10]).date())
    for c in cards:
        c.pop("payment", None)
        c.pop("refund", None)
        c["problems"] = [p for p in c.get("problems", []) if p.get("type") != "money"]

    def inv_total(c):   # an order email with no total: Invenno's unit cost x quantity (typed by hand, so a looser match)
        p = c.get("inv") or {}
        if "~" in c["id"] or c.get("cancelled"):   # one item line of a bigger order: the charge covers the whole order
            return None
        return round(float(p["unit"]) * int(p["qty"]), 2) if p.get("unit") and p.get("qty") else None

    # Live orders claim their charge before cancelled ones: one Amex charge paid the delivered Canon order while the
    # cancelled twin (payment declined, never charged) took it and showed a false "cancelled but charged" (30 Oct 2026)
    # Orders with a real total go before rows priced from Invenno, so a spare row can't take an order's charge, and newest
    # orders go first: they have the fewest charges to choose from, as a charge can't come before its order (1 Nov 2026)
    for c in sorted(sorted(cards, key=lambda c: c["orderedAt"], reverse=True), key=lambda c: (bool(c.get("cancelled")), not c.get("total"))):
        if c.get("source") == "Invenno" or c.get("store") or not (c.get("total") or inv_total(c)):
            continue
        if c.get("personal"):   # not on the purchases sheet: its payment is not a stock payment
            continue
        if c.get("cancelled") and c.get("pendingPayment"):   # cancelled while the payment was pending: never charged
            continue
        loose = not c.get("total")
        total, cur = float(c.get("total") or inv_total(c)), c.get("currency") or "£"
        od = datetime.fromisoformat(c["orderedAt"][:10]).date()
        rx = _site_rx(c["source"])
        hits = []
        for t in debits:
            if t["id"] in used:
                continue
            td = datetime.fromisoformat(t["date"]).date()
            if not (od - timedelta(days=1) <= td <= od + timedelta(days=14)):
                continue
            if not re.search(rx, f"{t.get('merchant', '')} {t.get('description', '')}", re.I):
                continue
            amt = abs(t["amount"])
            if cur == "€" and t.get("origCurrency") == "EUR":
                ok = abs(abs(t.get("origAmount") or 0) - total) < 0.02      # exact euro amount from the card statement
            elif cur == "€":
                ok = not t.get("origCurrency") and _eur_ok(amt, total)   # only guess the FX when the statement has no original amount
            else:
                tol = max(0.10 * int((c.get("inv") or {}).get("qty") or 1), total * 0.005) if loose else 0.02
                ok = t.get("origCurrency", "GBP") in ("GBP", "") and abs(amt - total) < tol
            if ok:
                hits.append(t)
        if hits:
            # identical orders: shops charge at dispatch, so the charge nearest that date is this order's (Lenovo: Amex for
            # the one dispatched 7 Oct, Capital on Tap for the one dispatched 9 Oct; the user's Amazon page confirms the Amex)
            when = (c.get("events") or {}).get("shipped") or c["orderedAt"]
            anchor = datetime.fromisoformat(when[:10]).date()
            t = min(hits, key=lambda h: abs((datetime.fromisoformat(h["date"]).date() - anchor).days))
            used.add(t["id"])
            c["payment"] = {"amount": abs(t["amount"]), "date": t["date"], "source": t["source"], "txn": t["id"]}
            twins = sum(1 for d in same.get((c["source"], round(total, 2)), []) if abs((d - od).days) <= 14)
            if len(hits) > twins and not loose:
                c.setdefault("problems", []).append({"type": "money", "text": f"{len(hits)} payments of £{abs(t['amount']):.2f} but {twins} order email{'s' if twins > 1 else ''}: a duplicate charge, or another order from an inbox I can't read?"})
            part = round(total - ((c.get("amended") or {}).get("value") or total), 2)
            if part > 0:   # part-cancelled: the rest of this charge should come back (TradePoint: £208.40 paid, 7 of 20 supplied, £135.46 back)
                r = next((r for r in sorted(credits, key=lambda r: r["date"]) if r["id"] not in refunds_used
                          and re.search(rx, f"{r.get('merchant', '')} {r.get('description', '')}", re.I)
                          and abs(r["amount"] - part) <= 0.02 and r["date"] >= t["date"]), None)
                if r:
                    refunds_used.add(r["id"])
                    c["refund"] = {"amount": r["amount"], "date": r["date"], "source": card_name(r["source"])}
                else:
                    c.setdefault("problems", []).append({"type": "money", "text": f"Cancelled but charged £{part:.2f}, no refund seen yet (part of this order)"})
            if c.get("cancelled"):
                tol = 0.02 if cur == "£" else abs(t["amount"]) * .04   # a euro refund converts at a slightly different rate
                r = next((r for r in sorted(credits, key=lambda r: r["date"]) if r["id"] not in refunds_used
                          and re.search(rx, f"{r.get('merchant', '')} {r.get('description', '')}", re.I)
                          and abs(r["amount"] - abs(t["amount"])) <= tol and r["date"] >= t["date"]), None)
                if r:
                    refunds_used.add(r["id"])
                    c["refund"] = {"amount": r["amount"], "date": r["date"], "source": card_name(r["source"])}
                else:
                    c.setdefault("problems", []).append({"type": "money", "text": f"Cancelled but charged £{abs(t['amount']):.2f}, no refund seen yet"})
        elif not c.get("cancelled") and not loose and c.get("stage") not in ("ordered",) and (today - od).days > 10:
            c.setdefault("problems", []).append({"type": "money", "text": "No card payment found for this order"})

    # Purchases known only from Invenno: the card payment tells us the store (a guess: same amount, close date). A shop
    # already read from the purchase sheet's Source URL (purchases._sheet_stores) is kept; only the payment is attached.
    for c in cards:
        if c.get("source") != "Invenno" and not c.get("store"):
            continue
        p = c.get("inv") or {}
        total = round(float(c.get("total") or 0), 2)
        if total <= 0:
            continue
        od = datetime.fromisoformat(c["orderedAt"][:10]).date()
        # Invenno costs are typed in by hand: often 1-10p out per unit, or rounded (300 for 299.97; user, 18 Oct 2026)
        tol = max(0.10 * max(int(p.get("qty") or 1), 1), total * 0.005, 0.02)
        cands = [t for t in debits if t["id"] not in used and abs(abs(t["amount"]) - total) <= tol
                 and od - timedelta(days=4) <= datetime.fromisoformat(t["date"]).date() <= od + timedelta(days=7)]
        cands.sort(key=lambda t: (abs(abs(t["amount"]) - total) >= 0.02, abs((datetime.fromisoformat(t["date"]).date() - od).days)))
        if cands:
            t = cands[0]
            used.add(t["id"])
            if c.get("storeFrom") != "sheet":
                c["store"] = store_name(t)
                c["source"] = c["store"]
                c["storeFrom"], c["storeGuess"] = "bank", True
            c["payment"] = {"amount": abs(t["amount"]), "date": t["date"], "source": t["source"], "txn": t["id"]}
        elif p.get("a2a"):
            c["store"] = c["source"] = "Amazon EU (A2A)"
    return used


def build(bank_data, purchase_cards):
    """Categorised ledger + questions + spend summary."""
    answers = load_answers()
    txns = [dict(t) for t in (bank_data.get("transactions") or [])]
    used = match_purchases(purchase_cards, txns)
    by_txn = {c["payment"]["txn"]: c for c in purchase_cards if c.get("payment")}
    known_stores = {(c.get(k) or "").lower() for c in purchase_cards for k in ("source", "store")} - {"", "invenno"}
    questions, seen_q = [], set()
    for t in txns:
        cat, how = categorise(t, answers)
        t["merchantKey"] = merchant_key(t)
        t["name"] = re.sub(r"\s+\d{4,}\b|^(Sp|Sq|Pp|Paypal|Sumup)\s+", "", re.sub(r"\s+", " ", store_name(t))).strip() or store_name(t)
        t["card"] = card_name(t.get("source"))
        o = by_txn.get(t["id"])
        if o:
            t["order"] = f"{o['source']} {o.get('order') or ''} · {o['qty']}× {o['title'][:60]}".strip()
            cat, how = cat or "Stock", how or "matched"
        if cat == "Stock" and t["amount"] > 0:
            cat = "Refunds"     # money back from a supplier is a refund, not stock
        t["cat"], t["catHow"] = cat, how
        if not cat:
            t["guess"], t["guessWhy"] = guess(t, known_stores)
        q = None
        if not cat:
            name = re.split(r"\s{2,}| - ", (t.get("merchant") or t.get("description") or "").strip())[0]
            name = re.sub(r"\s+\d{6,}$", "", name).strip()
            q = f"What was this {'payment to' if t['amount'] < 0 else 'money from'} {name} for?"
        elif cat == "Stock" and not o and t["amount"] < 0:
            t["note"] = "Stock, no matching order email (bought from an inbox I can't read yet?)"
        t["question"] = q
        if q and t["merchantKey"] not in seen_q:
            seen_q.add(t["merchantKey"])   # one question per merchant; the answer is remembered for the rest
            questions.append({k: t.get(k) for k in ("id", "date", "amount", "currency", "description", "merchant", "source", "merchantKey",
                                                    "question", "cat", "name", "card", "guess", "guessWhy")})
    for q in questions:   # how many unsorted payments one answer will sort
        q["count"] = sum(1 for t in txns if not t["cat"] and t["merchantKey"] == q["merchantKey"])
    out = [t for t in txns if t["amount"] < 0]
    spend = {}
    for t in out:
        spend[t["cat"] or "Uncategorised"] = round(spend.get(t["cat"] or "Uncategorised", 0) + abs(t["amount"]), 2)
    months = {}
    for t in out:
        m = t["date"][:7]
        months.setdefault(m, {})
        k = t["cat"] or "Uncategorised"
        months[m][k] = round(months[m].get(k, 0) + abs(t["amount"]), 2)
    return {"transactions": txns, "questions": questions, "spendByCategory": dict(sorted(spend.items(), key=lambda x: -x[1])),
            "spendByMonth": months, "categories": CATEGORIES, "matched": len(used)}
