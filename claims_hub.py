"""Claims dashboard (23 Oct 2026): the user's own ReclaimHQ, on the Command Centre's Claims page.

Everything comes from Amazon's own reports, with Amazon's claim windows from the policy library the file-claims
session keeps (~/.claude/skills/file-claims/policies.md):
    Overview        recovered (30 days / everything the reimbursement report keeps), money at risk, deadlines, "do this next"
    Claims          every claim: found -> filed -> paid / refused, the window it's in, case text quoting Amazon's policy
    Leak detector   money Amazon may owe that isn't claimable yet (or not under policy), with the date it becomes claimable
    Stock+removals  per SKU: sent, received, sold, returned, lost, damaged, disposed, removed; removal orders with the
                    user's arrival ticks; units Amazon disposed although the Automated unfulfillable setting is "Return"
    Scorecard       ReclaimHQ's findings vs ours during the trial (20 Oct - 20 Nov 2026)
The "Claude" case assistant is in claims_ai.py.

Files:  claims_reports.json  removal orders + removal shipments (1 year), stock ledger + reimbursements (18 months), every 6 h
        claims_mail.json     Seller Support case emails from every inbox (read-only, BODY.PEEK), every 30 minutes
        claims_state.json    per claim: first seen, case ID, refused, notes, chat; removal arrival ticks; ReclaimHQ trial log
        claims_images.json   product image per ASIN (catalog API)
Claims marked Filed are shared with the file-claims skill through amz_claims_filed.json (same keys as amz_ops).
Test:  python claims_hub.py
"""
import email
import imaplib
import json
import re
import threading
import time
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

import amz_ops
import spapi

ROOT = Path(__file__).parent
REPORTS = ROOT / "claims_reports.json"
MAIL = ROOT / "claims_mail.json"
STATE = ROOT / "claims_state.json"
IMAGES = ROOT / "claims_images.json"
FILED = ROOT / "amz_claims_filed.json"
NEED_INVOICE = ROOT / "claims_need_invoice.json"
COSTS = ROOT / "claims_costs.json"   # sourcing cost per FNSKU: Amazon's cost on file (read in Seller Central) + the user's confirmed cost
COST_TYPES = {"Lost inbound", "Lost in warehouse", "Damaged in warehouse", "Disposed against your settings", "Removal not shipped",
              "Removal short", "Removal not delivered"}   # pre-order claims: Amazon pays the sourcing cost on file
ACCEPTED = re.compile(r"seller submitted|approved|accepted", re.I)   # read by vat_invoices.py: these orders are chased first (user, 23 Oct 2026)
SKILL_DIR = Path.home() / ".claude" / "skills" / "file-claims"
POLICIES = SKILL_DIR / "policies.md"
REPORT_EVERY = 6 * 3600
TRIAL = (date(2026, 10, 20), date(2026, 11, 20))
RECLAIM_COST = 24.99 + 14.99          # ReclaimHQ £24.99 + Tarquin Pro £14.99 a month
PAST_KEEP = 120                       # past-window claims stay listed this many days after the window closed
LEDGER_EVENTS = ("Receipts", "Shipments", "CustomerReturns", "VendorReturns", "Adjustments")
LEDGER_COLS = ("Date", "FNSKU", "ASIN", "MSKU", "Title", "Event Type", "Reference ID", "Quantity", "Fulfillment Center",
               "Disposition", "Reason", "Unreconciled Quantity")
lock = threading.RLock()

SC = "https://sellercentral.amazon.co.uk/help/hub/reference/"
POLICY = {
    "inbound": ("FBA inventory reimbursement policy: Shipment to Amazon claims", SC + "GEYPWTSQRTXXXMVB",
                "You must submit your claim no later than six months after the verified date of a shipment delivery to an "
                "Amazon fulfilment centre or to a third-party facility operated on Amazon’s behalf."),
    "fcops": ("FBA inventory reimbursement policy: Fulfilment centre operations claim", SC + "GGEV4254LJJ9BAEG",
              "You must submit your claim no later than 60 days after the date the item was reported as lost or damaged in "
              "your Inventory Defect and Reimbursement portal or Inventory Ledger report."),
    "lost": ("FBA lost and damaged inventory reimbursement policy", SC + "G200213130",
             "If an item that you send to us as part of the Fulfilment by Amazon (FBA) service is lost or damaged at a facility "
             "or by a carrier operated by Amazon or on behalf of Amazon, we replace that item with a new item of the same product "
             "or reimburse you for it."),
    "returns": ("FBA customer returns reimbursement policy", SC + "G9N934L7Y4SFWPJ4",
                "If customer does not return your item to an Amazon fulfilment centre within 45 days of the refund (return less "
                "refund), we will issue a reimbursement and credit your account for the item."),
    "switch": ("FBA customer returns reimbursement policy", SC + "G9N934L7Y4SFWPJ4",
               "If customer does return your item to an Amazon fulfilment centre and we determine it is a non-authentic item or "
               "completely different product, we will issue a reimbursement and credit your account for the item."),
    "fault": ("FBA Damaged Inventory Ownership", SC + "G9MAM9ELJTSSNYS5",
              "Amazon-fault damages are a result of transit or handling issues and include inventory dispositions, such as "
              "“carrier damaged” and reconciled “warehouse damaged”."),
    "window": ("FBA customer return claims", SC + "G84Z6B8BTKVNV53S",
               "You can file a customer return claim no sooner than 45 days and no later than 105 days after the customer "
               "refund or replacement."),
    "dispute": ("FBA lost and damaged inventory reimbursement policy", SC + "G200213130",
                "If you don't agree with our valuation of a unit, you can file a claim on Get support in Seller Central within "
                "60 days after we have issued the reimbursement."),
    "settings": ("Remove inventory automatically", SC + "G200678710",
                 "You may choose your removal preferences using automated unfulfillable removal settings and require that we "
                 "“Return” or “Dispose” your unfulfillable inventory. In that case, we will return it to you at the cadence you "
                 "chose (weekly, bi-weekly, monthly) or dispose of it at our earliest discretion."),
    "removals": ("FBA inventory reimbursement policy: Removals claims", SC + "G9ZB3H4DP4H72U6R",
                 "All claims for items lost in transit must be filed within 74 days of the date that the shipment was created. "
                 "All claims for items damaged in transit or for grading disputes must be filed within 60 days of delivery of the "
                 "removal order to the return address."),
    "postorder": ("FBA lost and damaged inventory reimbursement policy", SC + "G200213130",
                  "If we refunded or replaced an item on your FBA order, we calculate the reimbursement value as the refund "
                  "amount or the price of the replacement item on the original order minus applicable fees and VAT."),
}
# claim type -> (policy, days the window opens after the event, days it closes, what the event is, where to file)
TYPES = {
    "Lost inbound": ("inbound", 0, 183, "last receipt on the shipment",
                     "Shipments > the shipment > Contents tab (one claim per shipment, proof of ownership + tracking)"),
    "Lost in warehouse": ("fcops", 30, 60, "ledger date of the loss",
                          "Inventory Defect and Reimbursement portal > Eligible for claim, or Get help"),
    "Damaged in warehouse": ("fcops", 30, 60, "ledger date of the damage",
                             "Damaged-item tool (Transaction Item ID from the ledger), or Get help"),
    "Not returned": ("returns", 45, 105, "customer refund", "Customer return claims tool (order ID), or Get help"),
    "Wrong item returned": ("switch", 45, 105, "customer refund", "Customer return claims tool (order ID), or Get help"),
    "Carrier-damaged return": ("fault", 45, 105, "customer refund", "Customer return claims tool (order ID), or Get help"),
    "Underpaid": ("dispute", 0, 60, "reimbursement date",
                  "Get help > Submit a reimbursement claim dispute (Reimbursement ID + invoice + full unit value)"),
    "Disposed against your settings": ("settings", 0, 60, "ledger date of the disposal",
                                       "Get help > FBA inventory > lost or damaged inventory (quote the Return setting)"),
    "Removal not shipped": ("removals", 0, 60, "removal order's last update", "Get help > FBA removal orders"),
    "Removal short": ("removals", 0, 60, "removal shipment date (Amazon counts 60 days from delivery: this is the safe side)",
                      "Get help > My issue is not listed > removal order issue (tracking + what arrived)"),
    "Removal not delivered": ("removals", 15, 74, "removal shipment date (Amazon: from 15 days after the last movement, within 74 days of the shipment being created)",
                              "Get help > My issue is not listed > removal order issue > Reimbursement request > Entire shipment not delivered"),
}
NEEDS_INVOICE = {"Lost inbound", "Lost in warehouse", "Damaged in warehouse", "Underpaid", "Disposed against your settings", "Removal not delivered",
                 "Removal not shipped", "Removal short"}
ORDER_TYPES = {"Not returned", "Wrong item returned", "Carrier-damaged return"}
PAY_REASONS = {
    "Lost inbound": {"Lost_Inbound"},
    "Lost in warehouse": {"Lost_Warehouse", "GeneralAdjustment"},
    "Damaged in warehouse": {"Damaged_Warehouse", "GeneralAdjustment"},
    "Not returned": {"CustomerReturn", "CustomerServiceIssue", "GeneralAdjustment"},
    "Wrong item returned": {"CustomerReturn", "CustomerServiceIssue", "GeneralAdjustment"},
    "Carrier-damaged return": {"CustomerReturn", "CustomerServiceIssue", "GeneralAdjustment"},
    "Underpaid": {"GeneralAdjustment"},
    "Disposed against your settings": {"Damaged_Warehouse", "Lost_Warehouse", "GeneralAdjustment"},
    "Removal not shipped": {"GeneralAdjustment", "Lost_Outbound", "RemovalOrderLost", "Removal_Order_Lost"},
    "Removal short": {"GeneralAdjustment", "Lost_Outbound", "RemovalOrderLost", "Removal_Order_Lost"},
    "Removal not delivered": {"GeneralAdjustment", "Lost_Outbound", "RemovalOrderLost", "Removal_Order_Lost"},
}
CONSUMABLE = re.compile(r"\b(gel|shampoo|cream|lotion|soap|wash|serum|vitamin|supplement|food|snack|chocolate|tea|coffee|"
                        r"oil|perfume|fragrance|deodorant|toothpaste|cosmetic|makeup|balm|capsule|tablet)s?\b", re.I)
CARRIERS = (("UPS", "https://www.ups.com/track?tracknum={}"), ("ROYAL", "https://www.royalmail.com/track-your-item#/tracking-results/{}"),
            ("HERMES", "https://www.evri.com/track/parcel/{}"), ("EVRI", "https://www.evri.com/track/parcel/{}"),
            ("DPD", "https://www.dpd.co.uk/apps/tracking/?reference={}"), ("DHL", "https://www.dhl.com/gb-en/home/tracking.html?tracking-id={}"),
            ("PARCELFORCE", "https://www.parcelforce.com/track-trace?trackNumber={}"), ("YODEL", "https://www.yodel.co.uk/tracking/{}"))


def _load(p, default):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _save(p, data):
    tmp = Path(str(p) + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    tmp.replace(p)


_day = amz_ops._day
_COSTS = {}   # SKU -> unit cost, set by build(): Invenno purchase > trusted SKU format > latest purchase of the ASIN


def _sku_cost(sku):
    """Only the SKU formats whose number really is the cost (ASIN-COST-DD/MM/YY, COST-ASIN-DD/MM/YY, store_COST_...).
    Others, like 1.80-B088PPBC5Z-62.2 or 0.79-30/04/26-4, carry something else first (23 Oct 2026: ReclaimHQ's COGs)."""
    s = sku or ""
    m = (re.match(r"^B0[A-Z0-9]{8}-(\d+(?:\.\d+)?)-\d{2}/\d{2}/\d{2}", s) or re.match(r"^(\d+(?:\.\d+)?)-B0[A-Z0-9]{8}-\d{2}/\d{2}/\d{2}", s)
         or re.match(r"^[a-z0-9]+_(\d+(?:\.\d+)?)_", s, re.I))
    return float(m.group(1)) if m else None


VAT = 0.2   # values are cost ex VAT, like ReclaimHQ's "COG (ex VAT)": Amazon reimburses the sourcing cost net of VAT


def _cost(sku):
    c = _COSTS.get(sku) if sku in _COSTS else _sku_cost(sku)
    return round(c / (1 + VAT), 2) if c else None


def _load_costs(skus_asin):
    """Unit cost per SKU from the user's own purchase records (Invenno, then the purchases sheets by ASIN and date)."""
    out = {}
    inv = (_cached(ROOT / "invenno_purchases_last.json", {}) or {}).get("purchases") or []
    by_asin = defaultdict(list)   # ASIN -> [(date, unit cost)]
    for p in inv:
        if p.get("sku") and p.get("unit"):
            out[p["sku"]] = float(p["unit"])
        if p.get("asin") and p.get("unit"):
            by_asin[p["asin"]].append((str(p.get("date") or ""), float(p["unit"])))
    for sheet in ((_cached(ROOT / "sheet_purchases_last.json", {}) or {}).get("sheets") or {}).values():
        for r in sheet.get("rows") or []:
            try:
                by_asin[r.get("ASIN")].append((str(r.get("Export Date (UTC yyyy-mm-dd)") or ""), float(r.get("Cost Price"))))
            except (TypeError, ValueError):
                pass
    for sku, asin in skus_asin.items():
        if sku in out or _sku_cost(sku) is not None or not by_asin.get(asin):
            continue
        m = re.search(r"(\d{2})/(\d{2})/(\d{2})", sku or "")
        when = f"20{m.group(3)}-{m.group(2)}-{m.group(1)}" if m else "9999"
        buys = sorted(by_asin[asin])
        before = [c for d, c in buys if d <= when]
        out[sku] = before[-1] if before else buys[0][1]
    return out


def _int(v):
    try:
        return int(float(v or 0))
    except ValueError:
        return 0


def _money(v):
    try:
        return float(v or 0)
    except ValueError:
        return 0.0


def _asin(sku):
    m = re.search(r"\b(B0[A-Z0-9]{8})\b", (sku or "").replace("_", " ").replace("-", " "))
    return m.group(1) if m else None


def _fmt(d):
    return f"{d.day} {d:%b %Y}" if d else "an unknown date"


def track_url(carrier, number):
    c = (carrier or "").upper()
    for k, url in CARRIERS:
        if k in c and number:
            return url.format(number)
    return None


# ---------- Reports (every 6 hours) ----------
def refresh_reports(force=False):
    """Removal orders and shipments (1 year), the full stock ledger and reimbursements (18 months)."""
    prev = _load(REPORTS, {})
    if not force and time.time() - prev.get("at", 0) < REPORT_EVERY:
        return prev
    env = spapi.load_env()
    if not all(env.get(k) for k in spapi.KEYS):
        return prev
    client, out, errors = spapi.Client(env), {"at": time.time()}, []
    jobs = (("removalOrders", ("GET_FBA_FULFILLMENT_REMOVAL_ORDER_DETAIL_DATA", 365)),
            ("removalShips", ("GET_FBA_FULFILLMENT_REMOVAL_SHIPMENT_DETAIL_DATA", 365)),
            ("ledger", ("GET_LEDGER_DETAIL_VIEW_DATA", 540, 1)),
            ("reimb", ("GET_FBA_REIMBURSEMENTS_DATA", 540)))
    for key, args in jobs:
        try:
            rows = amz_ops._report(client, *args)
            if key == "ledger":   # warehouse transfers are noise here; keep the columns the pages use
                rows = [{k: r.get(k, "") for k in LEDGER_COLS} for r in rows if r.get("Event Type") in LEDGER_EVENTS]
            out[key] = rows
        except spapi.SPAPIError as e:
            errors.append(f"{key}: {e}")
            out[key] = prev.get(key, [])
    out["errors"] = errors
    _save(REPORTS, out)
    try:
        fetch_images(client, out)
    except Exception as e:   # pictures are a nicety: never block the reports
        errors.append(f"images: {e}")
    return out


def fetch_images(client, rep, limit=80):
    """Small product pictures for the tables (catalog API, 20 ASINs a call, cached for good)."""
    have = _load(IMAGES, {})
    want = []
    for r in (rep.get("ledger") or [])[::-1] + (rep.get("reimb") or []):
        a = r.get("ASIN") or r.get("asin")
        if a and a not in have and a not in want:
            want.append(a)
    want = want[:limit]
    for n in range(0, len(want), 20):
        part = want[n:n + 20]
        d = client.get("/catalog/2022-04-01/items", {"identifiers": ",".join(part), "identifiersType": "ASIN",
                                                    "marketplaceIds": spapi.MARKETPLACE, "includedData": "images",
                                                    "pageSize": 20})
        for it in d.get("items") or []:
            imgs = [i for g in it.get("images") or [] for i in g.get("images") or []]
            small = sorted(imgs, key=lambda i: i.get("width") or 9999)
            pick = next((i for i in small if (i.get("width") or 0) >= 75), small[-1] if small else None)
            have[it.get("asin")] = pick.get("link") if pick else ""
        for a in part:
            have.setdefault(a, "")
        time.sleep(0.6)
    _save(IMAGES, have)


# ---------- Seller Support case emails (every 30 minutes, read-only) ----------
CASE_RE = re.compile(r"\b(1\d{10})\b")
REFUSED_RE = re.compile(r"unable to (?:reimburse|approve|offer)|not eligible|cannot (?:reimburse|approve)|can ?not be reimbursed|"
                        r"\bden(?:ied|y|ying)\b|does not qualify|isn't eligible|is not reimbursable|declin|will not be reimbursed", re.I)
PAID_RE = re.compile(r"(?:have|has been|we've) (?:issued a |been )?reimburs|reimbursement (?:of|for|has been|was) (?:issued|processed|£)|"
                     r"credited your account|reimbursed you|initiated (?:a )?reimbursement", re.I)
INFO_RE = re.compile(r"please provide|we need (?:more|additional)|provide (?:the|a|us)|send us|upload|proof of", re.I)
WORKING_RE = re.compile(r"investigat|reviewing|look into|looking into|we will (?:get back|update)", re.I)


def verdict(text):
    t = text or ""
    if PAID_RE.search(t):
        return "part paid" if REFUSED_RE.search(t) else "paid"
    if REFUSED_RE.search(t):
        return "refused"
    if INFO_RE.search(t):
        return "needs info"
    if WORKING_RE.search(t):
        return "investigating"
    return "reply"


def scan_mail(days=200):
    import important
    cache = _load(MAIL, {"accounts": {}, "msgs": {}})
    errors = []
    since = (date.today() - timedelta(days=days)).strftime("%d-%b-%Y")
    for addr, pw, host in important.imap_accounts():
        M = None
        try:
            M = imaplib.IMAP4_SSL(host, 993, timeout=30)
            M.login(addr, pw)
            typ, data = M.select("INBOX", readonly=True)
            validity = str(M.untagged_responses.get("UIDVALIDITY", [b""])[0])
            acc = cache["accounts"].setdefault(addr, {})
            if acc.get("validity") != validity:
                acc.update({"validity": validity, "last": 0})
            uids = set()
            for crit in (f'(SINCE "{since}" FROM "amazon" BODY "case ID")', f'(SINCE "{since}" FROM "amazon" SUBJECT "case")',
                         f'(SINCE "{since}" FROM "amazon" BODY "Seller Support")'):
                typ, d = M.uid("search", None, crit)
                if typ == "OK" and d and d[0]:
                    uids |= {int(u) for u in d[0].split()}
            for u in sorted(x for x in uids if x > acc.get("last", 0))[-300:]:
                typ, md = M.uid("fetch", str(u), "(BODY.PEEK[]<0.80000>)")
                raw = next((p[1] for p in md if isinstance(p, tuple)), None)
                if not raw:
                    continue
                msg = email.message_from_bytes(raw)
                subject, sender = important._dec(msg.get("Subject")), important._dec(msg.get("From"))
                body = important._body_text(msg, limit=9000)
                case = CASE_RE.search(subject) or CASE_RE.search(body)
                if not case and not re.search(r"seller support|selling partner support", sender + " " + body, re.I):
                    continue
                try:
                    when = email.utils.parsedate_to_datetime(msg.get("Date")).strftime("%Y-%m-%d %H:%M")
                except (TypeError, ValueError):
                    when = None
                mid = (msg.get("Message-ID") or f"{addr}-{u}").strip()
                cache["msgs"][mid] = {"account": addr, "from": sender, "subject": subject, "date": when,
                                      "caseId": case.group(1) if case else None, "body": body, "verdict": verdict(body)}
            if uids:
                acc["last"] = max(uids)
        except Exception as e:   # one bad inbox must not stop the others
            errors.append(f"{addr}: {str(e)[:120]}")
        finally:
            try:
                M and M.logout()
            except Exception:
                pass
    cache["at"] = time.time()
    cache["errors"] = errors
    _save(MAIL, cache)
    return cache


# ---------- State (case IDs, refusals, notes, ticks, chats) ----------
def load_state():
    st = _load(STATE, {})
    for k in ("claims", "book", "removals", "chats", "reclaim"):
        st.setdefault(k, {})
    return st


def save_state(st):
    with lock:
        _save(STATE, st)


def _filed_map():
    return _load(FILED, {})


def set_filed(key, on, case_id=None):
    """Shared with the file-claims skill: amz_claims_filed.json uses the same keys."""
    with lock:
        filed = _filed_map()
        st = load_state()
        c = st["claims"].setdefault(key, {})
        if on:
            filed[key] = filed.get(key) or datetime.now().strftime("%d %b")
            c["filedAt"] = c.get("filedAt") or date.today().isoformat()
            if case_id:
                c["caseId"] = str(case_id).strip()
            c.pop("refusedAt", None)
        else:
            filed.pop(key, None)
            for k in ("filedAt", "caseId", "refusedAt"):
                c.pop(k, None)
        _save(FILED, filed)
        save_state(st)


def claim_action(key, action, value=None):
    with lock:
        if action in ("filed", "unfiled"):
            set_filed(key, action == "filed", value)
            return
        st = load_state()
        c = st["claims"].setdefault(key, {})
        if action == "refused":
            c["refusedAt"] = date.today().isoformat()
        elif action == "reopen":
            c.pop("refusedAt", None)
        elif action == "caseId":
            c["caseId"] = str(value or "").strip()
        elif action == "note":
            c["note"] = str(value or "")[:2000]
        elif action == "dismiss":    # "Not a claim": the user checked it (e.g. the same item came back); hidden from To file
            c["dismissedAt"], c["dismissReason"] = date.today().isoformat(), str(value or "").strip()[:500] or "checked: not a claim"
        elif action == "undismiss":
            c.pop("dismissedAt", None)
            c.pop("dismissReason", None)
        elif action == "seen":       # the user has read Amazon's latest reply
            c["seenReplies"] = sorted(set(c.get("seenReplies") or []) | set(value or []))
        else:
            raise ValueError("unknown action")
        save_state(st)


def tick_removal(order_id, arrived, counts=None, note=""):
    with lock:
        st = load_state()
        if arrived:
            st["removals"][order_id] = {"arrived": date.today().isoformat(), "counts": {k: _int(v) for k, v in (counts or {}).items()},
                                        "note": str(note or "")[:500]}
        else:
            st["removals"].pop(order_id, None)
        save_state(st)


def record_reclaim(data):
    """Keeps every claim / leak / deadline ReclaimHQ showed during the trial, for the Scorecard."""
    if not data or not data.get("configured") or data.get("pastDue"):
        return
    with lock:
        st = load_state()
        log = st["reclaim"].setdefault("items", {})
        today = date.today().isoformat()
        for c in data.get("claims") or []:
            k = "claim|" + (c.get("caseId") or c.get("order") or c.get("product") or "")[:80]
            log[k] = {**log.get(k, {"first": today}), "kind": "claim", "product": c.get("product"), "order": c.get("order"),
                      "caseId": c.get("caseId"), "status": c.get("status"), "value": _num(c.get("value")), "last": today}
        for l in data.get("leaks") or []:
            k = "leak|" + (l.get("reimbursementId") or "")
            log[k] = {**log.get(k, {"first": today}), "kind": "leak", "product": l.get("product"), "reimbursementId": l.get("reimbursementId"),
                      "status": l.get("status"), "value": l.get("shortfall"), "caseId": l.get("caseId"), "last": today}
        for r in (data.get("dashboard") or {}).get("radar") or []:
            if not re.fullmatch(r"B0[A-Z0-9]{8}", r.get("asin") or ""):   # a half-loaded radar row (title "£4.25", asin "5d")
                continue
            k = "radar|" + r["asin"]
            log[k] = {**log.get(k, {"first": today}), "kind": "deadline", "product": r.get("title"), "asin": r.get("asin"),
                      "value": r.get("value"), "last": today}
        cc = data.get("claimCounts") or {}
        st["reclaim"]["counts"] = {**cc, "at": today}
        st["reclaim"]["dashboard"] = {k: (data.get("dashboard") or {}).get(k) for k in ("recovered30", "recoveredAllTime", "atRisk14", "leakShortfall")}
        save_state(st)


def _num(s):
    if isinstance(s, (int, float)):
        return float(s)
    m = re.search(r"£\s?([\d,]+(?:\.\d+)?)", s or "")
    return float(m.group(1).replace(",", "")) if m else None


# ---------- The claim finder (Amazon's policy windows) ----------
def _case_text(kind, f):
    """Ready-to-paste case text that quotes Amazon's own policy. f holds the facts."""
    pol = POLICY[TYPES[kind][0]]
    quote = f"Amazon's policy ({pol[0]}) says: \"{pol[2]}\""
    cost = f"£{f['cost']:.2f} (ex VAT)" if f.get("cost") else "our sourcing cost"
    if kind == "Lost inbound":
        body = (f"Shipment {f['ref']} ({f['name']}) was closed with {f['units']} unit(s) of SKU {f['sku']} (FNSKU {f['fnsku']}) not received: "
                f"we sent {f['sent']} but only {f['got']} were received. No reimbursement has been issued for these units. {quote} "
                f"The shipment was delivered on {_fmt(f['date'])} so this claim is inside that window. Please investigate the shipment "
                f"then reimburse the missing units at our sourcing cost of {cost} per unit. Our purchase invoice is attached; carrier tracking "
                f"is available on request.")
    elif kind in ("Lost in warehouse", "Damaged in warehouse"):
        what = "lost (misplaced)" if kind == "Lost in warehouse" else "damaged in the fulfilment centre"
        body = (f"The Inventory Ledger shows {f['units']} unit(s) of SKU {f['sku']} (FNSKU {f['fnsku']}) {what} at {f['fc']} on "
                f"{_fmt(f['date'])} (reference {f['ref']}). The units are still unreconciled after 30 days with no reimbursement. "
                f"{quote} Please reimburse the units at our sourcing cost of {cost} per unit (invoice attached).")
    elif kind == "Not returned":
        body = (f"Order {f['ref']} (SKU {f['sku']}) was refunded on {_fmt(f['date'])} but the item has not been returned to our FBA "
                f"inventory after more than 45 days. No reimbursement has been issued. {quote} Please reimburse the {f['units']} unit(s).")
    elif kind == "Wrong item returned":
        body = (f"For order {f['ref']} (SKU {f['sku']}) the customer return received on {_fmt(f['returned'])} at {f['fc']} (LPN {f['lpn']}) "
                f"is not our item: a different product was returned. The customer was refunded on {_fmt(f['date'])} but we have not been "
                f"reimbursed. {quote} Please investigate the returned unit then reimburse us.")
    elif kind == "Carrier-damaged return":
        body = (f"For order {f['ref']} (SKU {f['sku']}) the customer return received on {_fmt(f['returned'])} at {f['fc']} (LPN {f['lpn']}) "
                f"was graded CARRIER_DAMAGED. {quote} Please reimburse the damaged unit as Amazon-fault damage.")
    elif kind == "Underpaid":
        body = (f"Reimbursement {f['ref']} for SKU {f['sku']} (FNSKU {f['fnsku']}, reason {f['reason']}) paid £{f['paid']:.2f} per unit "
                f"on {_fmt(f['date'])}, below our sourcing cost of {cost} per unit. {quote} Please re-evaluate it using the attached purchase "
                f"invoice: the full unit value is {cost}.")
    elif kind == "Disposed against your settings":
        body = (f"The Inventory Ledger shows {f['units']} unit(s) of SKU {f['sku']} (FNSKU {f['fnsku']}, {f['disp'].lower().replace('_', ' ')}) "
                f"disposed of at {f['fc']} on {_fmt(f['date'])} (reference {f['ref']}). Our Automated unfulfillable setting is "
                f"\"Return the units to me\" so these units should have been returned to us, not disposed of. {quote} We did not ask for "
                f"a disposal. Please reimburse the {f['units']} unit(s) at our sourcing cost of {cost} per unit (invoice attached).")
    elif kind == "Removal not shipped":
        body = (f"Removal order {f['ref']} (SKU {f['sku']}) is marked Completed but {f['units']} unit(s) were never shipped to us: requested "
                f"{f['requested']}, shipped {f['shipped']}, cancelled {f['cancelled']}, disposed {f['disposed']}. {quote} Please locate "
                f"the units or reimburse them at our sourcing cost of {cost} per unit.")
    elif kind == "Removal not delivered":
        body = (f"Removal order {f['ref']} (SKU {f['sku']}, FNSKU {f['fnsku']}) shipped {f['shipped']} unit(s) on {_fmt(f['date'])} "
                f"({f['carrier']} {f['tracking']}) but the parcel never arrived at our return address. A tracking status is not proof of "
                f"delivery. {quote} Please show a signature or photo at our address, or reimburse the {f['units']} unit(s) at our sourcing "
                f"cost of {cost} per unit.")
    else:   # Removal short
        body = (f"Removal order {f['ref']} (SKU {f['sku']}) shipped {f['shipped']} unit(s) on {_fmt(f['date'])} ({f['carrier']} {f['tracking']}) "
                f"but only {f['got']} arrived. {quote} Please investigate then reimburse the {f['units']} missing unit(s) at our sourcing "
                f"cost of {cost} per unit.")
    return f"Hello, {body[0].lower() + body[1:]} Thank you."


def find(today, ops, rep, ext, removal_ticks, titles):
    """All claims (in window, not yet open, or past the window) plus leaks. Same keys as amz_ops for the shared types."""
    reimb = ext.get("reimb") or rep.get("reimb") or []
    ledger = ext.get("ledger") or rep.get("ledger") or []
    returns, refunds = rep.get("returns") or [], rep.get("refunds") or []
    ships = ops.get("shipments") or []
    paid_orders = {r.get("amazon-order-id") for r in reimb if r.get("amazon-order-id") and r.get("reason") != "Reimbursement_Reversal"}
    paid_units = defaultdict(int)
    for r in reimb:
        paid_units[(r.get("reason"), r.get("sku"))] += _int(r.get("quantity-reimbursed-total"))
    fnsku = {r.get("MSKU"): r.get("FNSKU") for r in ledger if r.get("MSKU")}
    fnsku.update({r.get("sku"): r.get("fnsku") for r in reimb if r.get("sku")})
    refund_day = {}
    for f in refunds:
        d = _day(f.get("date"))
        if d and (f["order"] not in refund_day or d < refund_day[f["order"]]):
            refund_day[f["order"]] = d
    claims, leaks = {}, []

    def add(kind, sku, units, when, ref, facts, asin=None, value=None, note=""):
        pol, opens, closes, event, where = TYPES[kind]
        cost = _cost(sku)
        v = value if value is not None else (round(cost * units, 2) if cost else None)
        key = f"{kind}|{ref}|{sku}"
        if key in claims:
            return
        o, c = (when + timedelta(days=opens), when + timedelta(days=closes)) if when else (None, None)
        facts = {"sku": sku, "fnsku": fnsku.get(sku) or "", "units": units, "date": when, "ref": ref, "cost": cost, **facts}
        claims[key] = {
            "key": key, "type": kind, "sku": sku, "asin": asin or _asin(sku), "fnsku": facts["fnsku"], "title": titles.get(sku) or "",
            "units": units, "unitCost": cost, "value": v, "date": str(when) if when else None, "ref": ref, "note": note,
            "opens": str(o) if o else None, "closes": str(c) if c else None, "event": event, "where": where,
            "daysLeft": (c - today).days if c else None, "opensIn": max(0, (o - today).days) if o else 0,
            "window": "past" if c and c < today else "soon" if o and o > today else "open",
            "policy": {"name": POLICY[pol][0], "url": POLICY[pol][1], "quote": POLICY[pol][2]},
            "needsInvoice": kind in NEEDS_INVOICE, "case": _case_text(kind, facts)}

    # 1. Lost inbound: closed shipments that arrived short (net of Lost_Inbound reimbursements for the SKU and of units
    #    found or credited back later; a credit-back on the day Amazon reverses a reimbursement is that reimbursed unit)
    reversal_days = defaultdict(set)
    for r in reimb:
        if r.get("reason") == "Reimbursement_Reversal" and _day(r.get("approval-date")):
            reversal_days[r.get("sku")].add(_day(r.get("approval-date")))
    back_later = defaultdict(list)   # MSKU -> dates a unit was found (F) or credited back (N) into stock
    for r in ledger:
        if r.get("Event Type") == "Adjustments" and r.get("Reason") in ("F", "N") and _int(r.get("Quantity")) > 0:
            d = _day(r.get("Date"))
            if d and not any(abs((d - x).days) <= 2 for x in reversal_days.get(r.get("MSKU"), ())):
                back_later[r.get("MSKU")] += [d] * _int(r.get("Quantity"))
    for s in ships:
        if s.get("status") != "CLOSED" or not s.get("short"):
            continue
        when = _day(s["lastReceived"]) if s.get("lastReceived") else amz_ops._name_date(s.get("name"))
        spare = sum(max(0, i["got"] - i["sent"]) for i in s["items"])
        for i in s["items"]:
            short = i["short"]
            if spare:
                take = min(spare, short)
                short, spare = short - take, spare - take
            covered = min(short, max(0, paid_units[("Lost_Inbound", i["sku"])]))
            paid_units[("Lost_Inbound", i["sku"])] -= covered
            first = _day(s.get("firstReceived")) or when
            while short - covered > 0 and first and any(d >= first for d in back_later[i["sku"]]):
                back_later[i["sku"]].remove(min(d for d in back_later[i["sku"]] if d >= first))
                covered += 1
            if short - covered > 0:
                add("Lost inbound", i["sku"], short - covered, when, s["id"],
                    {"name": s.get("name") or s["id"], "sent": i["sent"], "got": i["got"], "fnsku": i.get("fnsku")})

    # 2. Warehouse lost / damaged still unreconciled: a leak for the first 30 days (Amazon is still looking), then a claim
    for r in ledger:
        if r.get("Event Type") != "Adjustments" or r.get("Reason") not in ("M", "E"):
            continue
        unrec, when = abs(_int(r.get("Unreconciled Quantity"))), _day(r.get("Date"))
        if not unrec or not when:
            continue
        kind = "Lost in warehouse" if r["Reason"] == "M" else "Damaged in warehouse"
        sku, cost = r.get("MSKU"), _cost(r.get("MSKU"))
        if (today - when).days < 30:
            leaks.append(_leak("Amazon still searching", sku, r.get("ASIN"), unrec, cost, when, when + timedelta(days=30),
                               when + timedelta(days=60), r.get("Reference ID"), titles,
                               f"{unrec} unit(s) {'lost' if r['Reason'] == 'M' else 'damaged'} at {r.get('Fulfillment Center')} on "
                               f"{_fmt(when)}. Amazon reconciles or pays most of these within 30 days; if not, it becomes a claim.",
                               "Wait: it moves to Claims by itself on the date shown."))
            continue
        add(kind, sku, unrec, when, r.get("Reference ID"), {"fc": r.get("Fulfillment Center")}, asin=r.get("ASIN"))

    # 3. Refunded, never returned, not reimbursed: a leak until day 45, then a claim until day 105.
    #    The returns report names the order; the ledger's CustomerReturns rows (no order number) are matched by SKU and date,
    #    so a return the report doesn't cover still cancels the claim (Jellycat 026-9906474-8825123, back sellable).
    returned = {r.get("order-id") for r in returns}
    pool = defaultdict(list)   # MSKU -> ledger return dates not already explained by a returns-report row
    for r in ledger:
        if r.get("Event Type") == "CustomerReturns" and _int(r.get("Quantity")) > 0 and _day(r.get("Date")):
            pool[r.get("MSKU")] += [_day(r.get("Date"))] * _int(r.get("Quantity"))
    for r in returns:
        d, lst = _day(r.get("return-date")), pool.get(r.get("sku"))
        if d and lst:
            lst.remove(min(lst, key=lambda x: abs((x - d).days)))
    for f in sorted(refunds, key=lambda f: f.get("date") or ""):
        when = _day(f.get("date"))
        if not when or f["order"] in returned or f["order"] in paid_orders:
            continue
        near = [d for d in pool.get(f["sku"], []) if -30 <= (d - when).days <= 120]
        if near:
            pool[f["sku"]].remove(min(near))
            continue
        cost = _cost(f["sku"])
        if (f.get("amount") or 0) < 5 or (cost and f["amount"] < 0.5 * cost):   # partial / goodwill refund
            continue
        if (today - when).days < 45:
            leaks.append(_leak("Refund waiting for a return", f["sku"], None, f["qty"], cost, when, when + timedelta(days=45),
                               when + timedelta(days=105), f["order"], titles,
                               f"Order {f['order']} was refunded {amz_ops.spapi_money(f.get('amount'))} on {_fmt(when)} and the item hasn't "
                               f"come back. Amazon should pay automatically after 45 days; if it doesn't, it becomes a claim.",
                               "Wait: it moves to Claims by itself on the date shown."))
            continue
        add("Not returned", f["sku"], f["qty"], when, f["order"], {}, note=f"refunded {amz_ops.spapi_money(f.get('amount'))}")

    # 4. Returns that came back as a different item (switcheroo) or carrier-damaged, not reimbursed
    for r in returns:
        # SWITCHEROO is only the customer's reason: never a claim by itself. Graded sellable = the item came back fine; graded
        # customer-damaged / defective = a grading question at most (leak below). Only Amazon-fault grading is a claim here.
        if r.get("detailed-disposition") != "CARRIER_DAMAGED" or r.get("order-id") in paid_orders or r.get("status") == "Reimbursed":
            continue
        back = _day(r.get("return-date"))
        when = refund_day.get(r.get("order-id")) or back
        kind = "Carrier-damaged return"   # Amazon's own grading says carrier damage: Amazon's fault whatever the customer said
        add(kind, r.get("sku"), _int(r.get("quantity")) or 1, when, r.get("order-id"),
            {"returned": back, "fc": r.get("fulfillment-center-id"), "lpn": r.get("license-plate-number")}, asin=r.get("asin"),
            note=("SWITCHEROO is the customer's reason: Amazon graded the unit " + (r.get("detailed-disposition") or "").lower().replace("_", " ")
                  + ", so check the LPN before filing. " if kind == "Wrong item returned" else "")
            + ("" if r.get("order-id") in refund_day else "Refund date not in the 125-day refund feed: window counted from the return date."))

    # 5. Reimbursements paid below cost: pre-order ones are claims; customer-order ones are valued at refund minus fees (leak)
    reversed_ids = {r.get("original-reimbursement-id") for r in reimb if r.get("reason") == "Reimbursement_Reversal"}
    topups = defaultdict(float)   # a re-evaluation pays a GeneralAdjustment whose original-reimbursement-id is the disputed one
    for r in reimb:
        if r.get("original-reimbursement-id") and r.get("reason") != "Reimbursement_Reversal" and _money(r.get("amount-total")) > 0:
            topups[r["original-reimbursement-id"]] += _money(r.get("amount-total"))
    for r in reimb:
        reason = r.get("reason")
        if reason not in ("Lost_Warehouse", "Damaged_Warehouse", "Lost_Inbound", "Lost_Outbound", "CustomerReturn"):
            continue
        per, qty = _money(r.get("amount-per-unit")), _int(r.get("quantity-reimbursed-cash"))
        cost, when = _cost(r.get("sku")), _day(r.get("approval-date"))
        if not qty or not cost or per >= cost - 0.25 or not when or r.get("reimbursement-id") in reversed_ids:
            continue
        gap = round((cost - per) * qty - topups.get(r.get("reimbursement-id"), 0), 2)
        if gap <= 0.25:
            continue   # already topped up by a re-evaluation (it shows as paid from the claim book)
        if reason in ("CustomerReturn", "Lost_Outbound"):
            leaks.append(_leak("Paid below cost (customer order)", r.get("sku"), r.get("asin"), qty, cost, when, None,
                               when + timedelta(days=60), r.get("reimbursement-id"), titles,
                               f"Reimbursement {r.get('reimbursement-id')} ({reason}) paid £{per:.2f}/unit vs your cost £{cost:.2f} ex VAT ({per / cost:.0%} of cost). "
                               f"For customer orders Amazon values the unit at the refund minus fees and VAT, not your cost, so a cost "
                               f"dispute doesn't fit the policy.", "Usually not worth a case. Ask Claude if the refund itself looks wrong.",
                               value=gap, policy="postorder"))
            continue
        add("Underpaid", r.get("sku"), qty, when, r.get("reimbursement-id"),
            {"paid": per, "reason": reason, "fnsku": r.get("fnsku")}, asin=r.get("asin"), value=gap,
            note=f"paid £{per:.2f}/unit = {per / cost:.0%} of your £{cost:.2f} cost ex VAT")

    # 6. Units Amazon disposed of although the Automated unfulfillable setting is "Return" (user, 23 Oct 2026)
    for r in ledger:
        if r.get("Event Type") != "Adjustments" or r.get("Reason") != "D":
            continue
        units, when, sku = abs(_int(r.get("Quantity"))), _day(r.get("Date")), r.get("MSKU")
        if not units or not when or r.get("Disposition") in ("WAREHOUSE_DAMAGED", "CARRIER_DAMAGED"):
            continue   # Amazon-owned (already reimbursed) units
        later = sum(_int(x.get("quantity-reimbursed-total")) for x in reimb if x.get("sku") == sku
                    and x.get("reason") in PAY_REASONS["Disposed against your settings"] and (_day(x.get("approval-date")) or when) >= when)
        units -= min(units, max(0, later))
        if units:
            title = titles.get(sku) or r.get("Title") or ""
            add("Disposed against your settings", sku, units, when, r.get("Reference ID"),
                {"fc": r.get("Fulfillment Center"), "disp": r.get("Disposition") or "unsellable"}, asin=r.get("ASIN"),
                note="personal care / consumable: Amazon may say it was a safety disposal, so stress the units were unopened"
                if CONSUMABLE.search(title) else "")

    # 7. Removal orders: units never shipped, or fewer arrived than shipped (the user's arrival tick)
    for o in removals(ext, removal_ticks, titles, today):
        for ln in o["lines"]:
            missing = ln["requested"] - ln["cancelled"] - ln["shipped"] - ln["disposed"]
            if o["status"] == "Completed" and o["type"] == "Return" and missing > 0:
                add("Removal not shipped", ln["sku"], missing, _day(o["updated"]), o["id"],
                    {"requested": ln["requested"], "shipped": ln["shipped"], "cancelled": ln["cancelled"], "disposed": ln["disposed"]})
            if o["type"] == "Return" and ln["disposed"] > 0:
                add("Disposed against your settings", ln["sku"], ln["disposed"], _day(o["updated"]), o["id"],
                    {"fc": "the fulfilment centre", "disp": ln.get("disposition") or "unsellable"},
                    note="a Return removal order came back with units disposed")
            got = ln.get("arrived")
            if got is not None and ln["shipped"] > got:
                sh = next((s for s in o["ships"] if s["sku"] == ln["sku"]), {})
                add("Removal not delivered" if got == 0 else "Removal short", ln["sku"], ln["shipped"] - got, _day(sh.get("date")) or _day(o["updated"]), o["id"],
                    {"shipped": ln["shipped"], "got": got, "carrier": sh.get("carrier") or "", "tracking": sh.get("tracking") or ""})

    # 8. Leaks that need a step first, or a check
    for s in ships:   # still receiving long after the last receipt: claimable once Amazon closes it
        if s.get("status") in ("RECEIVING", "CHECKED_IN", "DELIVERED") and s.get("toCome") and s.get("lastReceived"):
            last = _day(s["lastReceived"])
            if last and (today - last).days >= 14:
                v = sum((_cost(i["sku"]) or 0) * i["toCome"] for i in s["items"])
                leaks.append(_leak("Shipment stuck receiving", None, None, s["toCome"], None, last, None, last + timedelta(days=183),
                                   s["id"], titles, f"{s['toCome']} unit(s) of {s.get('name') or s['id']} still not received {(today - last).days} "
                                   f"days after the last receipt.", "Amazon must close it (or mark it eligible for investigation) "
                                   "before a lost-inbound claim; check the shipment's Contents tab.", value=round(v, 2), title=s.get("name")))
    removed = defaultdict(list)   # SKU -> removal shipments (date, order, tracking), to find the one that brought a return back
    for x in ext.get("removalShips") or []:
        d = _day(x.get("shipment-date"))
        if d:
            removed[x.get("sku")].append((d, x.get("order-id"), x.get("tracking-number")))
    for r in returns:   # a grading question: customer-damaged / defective although the reason is Amazon's, the carrier's or a switch
        grade, why = r.get("detailed-disposition"), r.get("reason") or ""
        if grade not in ("CUSTOMER_DAMAGED", "DEFECTIVE") or r.get("order-id") in paid_orders or not (
                why in ("SWITCHEROO", "DAMAGED_BY_FC", "DAMAGED_BY_CARRIER", "UNDELIVERABLE_REFUSED", "UNDELIVERABLE_UNKNOWN",
                        "UNDELIVERABLE_CARRIER_MISS_SORTED")):
            continue
        when = _day(r.get("return-date"))
        back_on = min((x for x in removed.get(r.get("sku"), []) if when and x[0] >= when), default=None)
        closes = back_on[0] + timedelta(days=60) if back_on else None   # Amazon counts 60 days from the removal's delivery
        if closes and closes < today:
            continue   # the grading window has passed
        said = "a different item came back (switcheroo)" if why == "SWITCHEROO" else why.replace("_", " ").lower()
        leaks.append(_leak("Grading dispute possible", r.get("sku"), r.get("asin"), _int(r.get("quantity")) or 1, _cost(r.get("sku")), when,
                           None, closes, r.get("order-id"), titles,
                           f"Order {r.get('order-id')}: the customer said {said} but Amazon graded the unit {grade.lower().replace('_', ' ')} "
                           f"(LPN {r.get('license-plate-number')}), which counts as your fault.",
                           (f"It came back on removal {back_on[1]} ({back_on[2]}) shipped {_fmt(back_on[0])}: check the unit. Only if it's a "
                            f"different item or Amazon-damaged, dispute the grading within 60 days of that parcel's delivery."
                            if back_on else "A grading dispute needs the unit back first: create a removal order, check it, then claim "
                            "within 60 days of the removal arriving.")))
    back = defaultdict(list)   # FNSKU -> dates a unit came back: found (F), ownership returned (N) or received late
    for r in ledger:
        if (r.get("Event Type") == "Adjustments" and r.get("Reason") in ("F", "N") and _int(r.get("Quantity")) > 0) or r.get("Event Type") == "Receipts":
            back[r.get("FNSKU")].append(_day(r.get("Date")))
    for r in reimb:   # Amazon took a reimbursement back: the unit should be back in stock
        if r.get("reason") != "Reimbursement_Reversal":
            continue
        when = _day(r.get("approval-date"))
        if when and not any(f and -60 <= (f - when).days <= 7 for f in back.get(r.get("fnsku"), [])):
            leaks.append(_leak("Reversal with no found unit", r.get("sku"), r.get("asin"), abs(_int(r.get("quantity-reimbursed-cash"))) or 1,
                               _cost(r.get("sku")), when, None, when + timedelta(days=60), r.get("reimbursement-id"), titles,
                               f"Amazon reversed reimbursement {r.get('original-reimbursement-id')} on {_fmt(when)} (£{abs(_money(r.get('amount-total'))):.2f}) "
                               f"but the ledger shows no 'found' unit for this SKU around then.",
                               "Check the SKU's stock; if the unit isn't there, ask Amazon to restore the reimbursement.",
                               value=abs(_money(r.get("amount-total")))))
    return claims, leaks


def _leak(kind, sku, asin, units, cost, when, opens, closes, ref, titles, why, todo, value=None, policy=None, title=None):
    today = date.today()
    v = value if value is not None else (round(cost * units, 2) if cost else None)
    return {"kind": kind, "sku": sku, "asin": asin or _asin(sku), "title": title or titles.get(sku) or "", "units": units, "value": v,
            "date": str(when) if when else None, "opens": str(opens) if opens else None, "closes": str(closes) if closes else None,
            "opensIn": (opens - today).days if opens else None, "daysLeft": (closes - today).days if closes else None,
            "ref": ref, "why": why, "todo": todo, "key": f"{kind}|{ref}|{sku}",
            "policy": {"name": POLICY[policy][0], "url": POLICY[policy][1], "quote": POLICY[policy][2]} if policy else None}


# ---------- Removal orders ----------
def removals(ext, ticks, titles, today=None):
    today = today or date.today()
    orders = {}
    for r in ext.get("removalOrders") or []:
        o = orders.setdefault(r.get("order-id"), {"id": r.get("order-id"), "type": r.get("order-type"), "source": r.get("order-source"),
                                                 "status": r.get("order-status"), "created": str(_day(r.get("request-date")) or ""),
                                                 "updated": str(_day(r.get("last-updated-date")) or ""), "lines": [], "ships": []})
        o["lines"].append({"sku": r.get("sku"), "fnsku": r.get("fnsku"), "title": titles.get(r.get("sku")) or "", "asin": _asin(r.get("sku")),
                           "disposition": r.get("disposition"), "requested": _int(r.get("requested-quantity")),
                           "cancelled": _int(r.get("cancelled-quantity")), "disposed": _int(r.get("disposed-quantity")),
                           "shipped": _int(r.get("shipped-quantity")), "inProcess": _int(r.get("in-process-quantity")),
                           "fee": _money(r.get("removal-fee"))})
    for s in ext.get("removalShips") or []:
        o = orders.get(s.get("order-id"))
        if not o:
            continue
        o["ships"].append({"sku": s.get("sku"), "qty": _int(s.get("shipped-quantity")), "carrier": s.get("carrier"),
                           "tracking": s.get("tracking-number"), "date": str(_day(s.get("shipment-date")) or ""),
                           "url": track_url(s.get("carrier"), s.get("tracking-number"))})
    out = []
    for o in orders.values():
        t = ticks.get(o["id"]) or {}
        for ln in o["lines"]:
            ln["arrived"] = (t.get("counts") or {}).get(ln["sku"]) if t else None
            if t and ln["arrived"] is None:
                ln["arrived"] = ln["shipped"]   # ticked without counts: everything shipped arrived
        o["arrived"] = t.get("arrived")
        o["tickNote"] = t.get("note")
        for k in ("requested", "shipped", "disposed", "cancelled", "inProcess"):
            o[k] = sum(ln[k] for ln in o["lines"])
        o["value"] = round(sum((_cost(ln["sku"]) or 0) * ln["shipped"] for ln in o["lines"]), 2) or None
        last_ship = max((_day(s["date"]) for s in o["ships"] if s["date"]), default=None)
        o["shippedOn"] = str(last_ship) if last_ship else None
        # a parcel that never came is a lost-in-transit claim: 74 days from the shipment (Removals claims policy)
        o["deadline"] = str(last_ship + timedelta(days=74)) if last_ship else None
        o["daysLeft"] = (last_ship + timedelta(days=74) - today).days if last_ship else None
        o["needsTick"] = bool(o["type"] == "Return" and o["shipped"] and not o["arrived"] and last_ship
                              and 3 <= (today - last_ship).days <= 74)
        o["automated"] = "Automated" in (o["source"] or "")
        out.append(o)
    out.sort(key=lambda o: o["created"] or "", reverse=True)
    return out


# ---------- Stock per SKU ----------
def stock(ext, rep, stock_raw, ship_items, titles, claims):
    ledger = ext.get("ledger") or rep.get("ledger") or []
    reimb = ext.get("reimb") or rep.get("reimb") or []
    rows = defaultdict(lambda: defaultdict(int))
    meta = {}
    for r in ledger:
        sku, q, ev, why = r.get("MSKU"), _int(r.get("Quantity")), r.get("Event Type"), r.get("Reason")
        if not sku:
            continue
        x = rows[sku]
        meta.setdefault(sku, (r.get("ASIN"), r.get("FNSKU"), r.get("Title")))
        if ev == "Receipts":
            x["received"] += q
        elif ev == "Shipments":
            x["sold"] -= q
        elif ev == "CustomerReturns":
            x["returned"] += q
        elif ev == "VendorReturns":
            x["removed"] -= q
        elif ev == "Adjustments":
            if why == "M":
                x["lost"] -= q
            elif why == "F":
                x["lost"] -= q          # found units cancel losses
            elif why == "E":
                x["damaged"] -= q
            elif why == "D":
                x["disposed"] -= q
            elif why in ("P", "Q") and q > 0 and r.get("Disposition") != "SELLABLE":
                x["unsellable"] += q    # moved to an unsellable grade (defective, distributor / customer damaged...)
    for shipment in ship_items.values() if isinstance(ship_items, dict) else []:
        if isinstance(shipment, list):
            for i in shipment:
                if i.get("sku"):
                    rows[i["sku"]]["sent"] += _int(i.get("sent"))
    for r in reimb:
        if r.get("sku") and r.get("reason") != "Reimbursement_Reversal":
            rows[r["sku"]]["reimbursed"] += _int(r.get("quantity-reimbursed-total"))
    now = {s["sku"]: s for s in stock_raw or []}
    flagged = defaultdict(list)
    for c in claims:
        if c["stage"] in ("found", "filed") and c.get("sku"):
            flagged[c["sku"]].append(c["type"])
    out = []
    for sku, x in rows.items():
        asin, fn, title = meta.get(sku, (None, None, None))
        n = now.get(sku) or {}
        out.append({"sku": sku, "asin": asin or _asin(sku), "title": titles.get(sku) or title or n.get("title") or "",
                    **{k: x.get(k, 0) for k in ("sent", "received", "sold", "returned", "lost", "damaged", "unsellable", "disposed",
                                                "removed", "reimbursed")},
                    "available": n.get("available"), "unfulfillable": n.get("unfulfillable"), "inbound": n.get("inbound"),
                    "cost": _cost(sku), "flags": sorted(set(flagged.get(sku, [])))})
    out.sort(key=lambda r: (-len(r["flags"]), -(r["disposed"] + max(0, r["lost"]) + r["damaged"]), -r["sold"]))
    return out


# ---------- Stages: found -> filed -> paid / refused ----------
def _match_reimb(c, reimb, used, since):
    got = []
    for r in reimb:
        rid = r.get("reimbursement-id")
        if rid in used or r.get("reason") == "Reimbursement_Reversal" or _money(r.get("amount-total")) <= 0:
            continue
        when = _day(r.get("approval-date"))
        if not when or (since and when < since):
            continue
        if c["type"] == "Underpaid":   # only a top-up of the disputed reimbursement counts, never the disputed one itself
            ok = r.get("original-reimbursement-id") == c["ref"] and rid != c["ref"]
        elif c["type"] in ORDER_TYPES:   # returns claims: only that order (or the case) counts, not other orders of the SKU
            ok = r.get("amazon-order-id") == c["ref"] or (c.get("caseId") and r.get("case-id") == c["caseId"])
        else:
            ok = (c.get("caseId") and r.get("case-id") == c["caseId"]) \
                or (r.get("sku") == c["sku"] and r.get("reason") in PAY_REASONS.get(c["type"], ()))
        if ok:
            got.append(r)
            used.add(rid)
    if not got:
        return None
    return {"amount": round(sum(_money(r.get("amount-total")) for r in got), 2), "date": str(max(_day(r.get("approval-date")) for r in got)),
            "ids": [r.get("reimbursement-id") for r in got], "cases": sorted({r.get("case-id") for r in got if r.get("case-id")})}


def _emails_for(c, msgs, case_id):
    """Case emails for one claim: same case ID, or the claim's own reference (order / shipment / reimbursement ID).
    The FNSKU only counts for claims without an order or shipment (warehouse, disposal) and only after the event."""
    ref = c.get("ref") if c.get("ref") and len(c["ref"]) > 5 else None
    fn = c.get("fnsku") if c.get("type") in ("Lost in warehouse", "Damaged in warehouse", "Disposed against your settings") else None
    out = []
    for mid, m in msgs.items():
        blob = (m.get("subject") or "") + " " + (m.get("body") or "")
        # a reimbursement ID or FNSKU mentioned before the event can't be about this claim (shipments / orders: any date)
        after = (m.get("date") or "")[:10] >= (c.get("date") or "")
        by_ref = ref and ref in blob and (after or c.get("type") != "Underpaid")
        if (case_id and m.get("caseId") == case_id) or by_ref or (fn and fn in blob and after):
            out.append({"id": mid, "subject": m.get("subject"), "date": m.get("date"), "caseId": m.get("caseId"),
                        "verdict": m.get("verdict"), "account": m.get("account"), "snippet": (m.get("body") or "")[:400],
                        "proactive": "proactive" in blob.lower()})
    out.sort(key=lambda m: m.get("date") or "")
    return out


# ---------- One build for the page ----------
_cache = {}


def _cached(path, default):
    try:
        mt = path.stat().st_mtime
    except OSError:
        return default
    hit = _cache.get(path)
    if hit and hit[0] == mt:
        return hit[1]
    data = _load(path, default)
    _cache[path] = (mt, data)
    return data


def build(reclaim=None):
    today = date.today()
    ops = _cached(ROOT / "amzops_last.json", {})
    rep = _cached(ROOT / "amz_reports.json", {})
    ext = _cached(REPORTS, {})
    mail = _cached(MAIL, {"msgs": {}})
    amz = _cached(ROOT / "amz_state.json", {})
    ship_items = _cached(ROOT / "amz_ship_items.json", {})
    images = _cached(IMAGES, {})
    pack = {c["key"]: c for c in (_cached(ROOT / "claims_pack.json", {}) or {}).get("claims") or []}
    stock_raw = amz.get("stockRaw") or []
    titles = {r["sku"]: r["title"] for r in stock_raw if r.get("title")}
    for r in ext.get("ledger") or []:
        titles.setdefault(r.get("MSKU"), r.get("Title"))
    for r in ext.get("reimb") or rep.get("reimb") or []:
        titles.setdefault(r.get("sku"), r.get("product-name"))
    reimb = ext.get("reimb") or rep.get("reimb") or []
    vat_orders = (_cached(ROOT / "vat_invoices_state.json", {}) or {}).get("orders") or {}
    card_order = {}   # SKU -> (store, order number) from the Purchases page
    for card in (_cached(ROOT / "purchases_last.json", {}) or {}).get("cards") or []:
        sku = (card.get("inv") or {}).get("sku")
        if sku and card.get("order"):
            card_order.setdefault(sku, (card.get("source") or "", card["order"]))
    skus_asin = {r.get("MSKU"): r.get("ASIN") for r in ext.get("ledger") or []}
    skus_asin.update({r.get("sku"): r.get("asin") for r in reimb})
    skus_asin.update({r["sku"]: r.get("asin") for r in stock_raw if r.get("sku")})
    _COSTS.clear()
    _COSTS.update(_load_costs(skus_asin))
    with lock:
        st = load_state()
        filed = _filed_map()
        found, leaks = find(today, ops, rep, ext, st["removals"], titles)
        # every claim ever seen stays in the book, so filed claims that Amazon pays (and so drop out of the finder) show as paid
        for k, c in found.items():
            b = st["book"].setdefault(k, {"first": today.isoformat()})
            b["last"] = today.isoformat()
            b["snap"] = {x: c[x] for x in ("type", "sku", "asin", "fnsku", "title", "units", "unitCost", "value", "date", "ref", "note",
                                           "opens", "closes", "event", "where", "policy", "needsInvoice", "case")}
        all_claims = dict(found)
        for k, b in st["book"].items():
            if k not in all_claims and b.get("snap"):
                c = {"key": k, **b["snap"]}
                cl = _day(c.get("closes"))
                c.update({"daysLeft": (cl - today).days if cl else None, "opensIn": 0, "window": "past" if cl and cl < today else "open",
                          "gone": True})
                all_claims[k] = c
        ops_claims = {c["key"]: c for c in ops.get("claims") or []}
        for k in filed:   # filed through the old Claims page / file-claims skill (amz_ops found it; this finder may not)
            if k not in all_claims:
                kind, ref, sku = (k.split("|", 2) + ["", ""])[:3]
                o = ops_claims.get(k) or {}
                when = _day(o.get("date"))
                pol, _, closes, event, where = TYPES.get(kind, ("lost", 0, 60, "", "Get help"))
                cl = when + timedelta(days=closes) if when else None
                all_claims[k] = {"key": k, "type": kind, "ref": ref, "sku": sku, "asin": o.get("asin") or _asin(sku),
                                 "fnsku": "", "title": o.get("title") or titles.get(sku) or "", "units": o.get("units"),
                                 "unitCost": _cost(sku), "value": o.get("value"), "date": o.get("date"), "note": o.get("note") or "",
                                 "opens": o.get("date"), "closes": str(cl) if cl else None, "event": event, "where": where,
                                 "daysLeft": (cl - today).days if cl else None, "opensIn": 0,
                                 "window": "past" if cl and cl < today else "open", "gone": True,
                                 "policy": {"name": POLICY[pol][0], "url": POLICY[pol][1], "quote": POLICY[pol][2]},
                                 "case": o.get("case") or "", "needsInvoice": kind in NEEDS_INVOICE}
        filed_refs = {all_claims[k].get("ref") for k in filed if k in all_claims}
        leaks = [l for l in leaks if l.get("ref") not in filed_refs]
        used = set()
        msgs = mail.get("msgs") or {}
        reimb_case = {r.get("reimbursement-id"): r.get("case-id") for r in reimb if r.get("case-id")}
        out = []
        for k, c in all_claims.items():
            s = st["claims"].get(k, {})
            c["firstSeen"] = (st["book"].get(k) or {}).get("first")
            c["caseId"] = s.get("caseId")
            c["userNote"] = s.get("note")
            emails = _emails_for(c, msgs, c["caseId"])
            if c["type"] == "Underpaid":   # the disputed reimbursement's own case is the original claim, not a dispute
                orig_case = reimb_case.get(c.get("ref"))
                emails = [m for m in emails if not orig_case or m.get("caseId") != orig_case]
            if not c["caseId"]:
                ids = [m["caseId"] for m in emails if m.get("caseId")]
                if ids:
                    c["caseId"], c["caseFrom"] = ids[-1], "email"
            c["emails"] = emails
            c["proactive"] = any(m["proactive"] for m in emails)
            if c["type"] == "Lost inbound" and c.get("caseId"):   # Amazon allows ONE claim per shipment
                c["note"] = (f"Shipment {c['ref']} already has case {c['caseId']}: reply on that case, never open a new one. "
                             + (c.get("note") or "")).strip()
            filed_on = s.get("filedAt") or (k in filed and filed[k])
            c["filedAt"] = s.get("filedAt") or (filed.get(k) if k in filed else None)
            stage = "filed" if (filed_on or c.get("caseId")) else "found"
            since = _day(s.get("filedAt")) or _day(c.get("date"))
            paid = _match_reimb(c, reimb, used, since) if stage == "filed" or c.get("gone") else None
            if paid:
                stage = "paid"
                c["paid"] = paid
            elif s.get("dismissedAt"):
                stage = "closed"
                c["dismissed"] = True
                c["closedWhy"] = f"You marked this not a claim on {_fmt(_day(s['dismissedAt']))}: {s.get('dismissReason')}"
            elif c.get("gone"):
                stage = "closed"      # Amazon's data no longer shows it as owed: returned, found, reversed or credited back
                c["closedWhy"] = ("Checked against Amazon's reports: nothing is owed (the unit came back, was found, the reimbursement "
                                  "was reversed or the policy values it differently). Don't file it.")
            elif s.get("refusedAt"):
                stage, c["refusedAt"] = "refused", s["refusedAt"]
            elif stage == "filed" and emails and emails[-1]["verdict"] in ("refused", "part paid"):
                c["amazonSays"] = emails[-1]["verdict"]
            c["stage"] = stage
            seen = set(s.get("seenReplies") or [])
            c["unread"] = [m["id"] for m in emails if m["id"] not in seen and stage in ("filed", "refused")]
            c["image"] = images.get(c.get("asin") or "") or None
            chat = st["chats"].get(k) or []
            c["chatCount"] = len(chat)
            c["chatLast"] = {"text": chat[-1]["text"][:140], "at": chat[-1].get("at"), "role": chat[-1]["role"]} if chat else None
            pk = pack.get(k) or {}
            c["invoice"] = pk.get("invoice")
            c["findInvoice"] = pk.get("findInvoice")
            c["purchase"] = pk.get("purchase")
            c["cost"] = cost_info(c.get("fnsku"), c)
            if c.get("needsInvoice"):
                c["vatInvoice"] = _vat_status(c, vat_orders, card_order)
                if (c["vatInvoice"] or {}).get("invoicePath") and not c["invoice"]:
                    c["invoice"] = c["vatInvoice"]["invoicePath"]
            if c["window"] == "past" and stage == "found" and (c.get("daysLeft") or 0) < -PAST_KEEP:
                continue
            if stage == "closed" and (c.get("daysLeft") or 0) < -30:
                continue
            out.append(c)
        save_state(st)
    for l in leaks:
        l["image"] = images.get(l.get("asin") or "") or None
    leaks.sort(key=lambda l: (l["opensIn"] if l["opensIn"] is not None else 999, -(l["value"] or 0)))
    order = {"found": 0, "filed": 1, "refused": 2, "paid": 3, "closed": 4}
    out.sort(key=lambda c: (order.get(c["stage"], 9), c["window"] == "past", c["window"] == "soon",
                            c["daysLeft"] if c["daysLeft"] is not None else 9999, -(c["value"] or 0)))
    rem = removals(ext, st["removals"], titles, today)
    for o in rem:
        for ln in o["lines"]:
            ln["image"] = images.get(ln.get("asin") or "") or None
    stk = stock(ext, rep, stock_raw, ship_items, titles, out)
    for r in stk[:400]:
        r["image"] = images.get(r.get("asin") or "") or None
    data = {"configured": bool(ops or rep), "updated": spapi.uk_now().strftime("%H:%M"),
            "reportsAt": datetime.fromtimestamp(ext["at"]).strftime("%d %b %H:%M") if ext.get("at") else None,
            "mailAt": datetime.fromtimestamp(mail["at"]).strftime("%d %b %H:%M") if mail.get("at") else None,
            "errors": (ext.get("errors") or []) + (mail.get("errors") or []),
            "claims": out, "leaks": leaks, "removals": rem, "stock": stk[:1500], "stockCount": len(stk)}
    data["overview"] = overview(today, out, leaks, reimb, ext, rem)
    data["todo"] = todo(today, out, leaks, rem)
    want = [{"key": c["key"], "sku": c["sku"], "type": c["type"]} for c in out
            if c.get("needsInvoice") and c["stage"] in ("found", "filed", "refused") and c["window"] != "past" and not c.get("invoice")]
    try:
        if _load(NEED_INVOICE, None) != want:
            _save(NEED_INVOICE, want)
    except OSError:
        pass
    data["scorecard"] = scorecard(today, out, leaks, reimb, st, reclaim)
    return data


def overview(today, claims, leaks, reimb, ext, rem):
    def tot(cs):
        return {"count": len(cs), "value": round(sum(c.get("value") or 0 for c in cs), 2)}
    paid_rows = [(_day(r.get("approval-date")), _money(r.get("amount-total"))) for r in reimb]
    paid_rows = [(d, v) for d, v in paid_rows if d]
    months = []
    for i in range(11, -1, -1):
        y, m = today.year, today.month - i
        while m <= 0:
            y, m = y - 1, m + 12
        months.append({"m": f"{y}-{m:02d}", "label": date(y, m, 1).strftime("%b"),
                       "v": round(sum(v for d, v in paid_rows if d.year == y and d.month == m), 2)})
    to_file = [c for c in claims if c["stage"] == "found" and c["window"] == "open"]
    risk = [c for c in to_file if c.get("daysLeft") is not None and c["daysLeft"] <= 14]
    soon_leaks = [l for l in leaks if l.get("opensIn") is not None and 0 <= l["opensIn"] <= 7]
    return {
        "recovered30": round(sum(v for d, v in paid_rows if (today - d).days <= 30), 2),
        "recoveredAll": round(sum(v for d, v in paid_rows), 2),
        "recoveredSince": str(min(d for d, v in paid_rows)) if paid_rows else None,
        "months": months,
        "fromClaims": round(sum((c.get("paid") or {}).get("amount") or 0 for c in claims if c["stage"] == "paid" and c.get("filedAt")), 2),
        "atRisk14": tot(risk), "toFile": tot(to_file),
        "soon": tot([c for c in claims if c["stage"] == "found" and c["window"] == "soon"]),
        "filed": tot([c for c in claims if c["stage"] == "filed"]),
        "paid": {"count": sum(1 for c in claims if c["stage"] == "paid"),
                 "value": round(sum((c.get("paid") or {}).get("amount") or 0 for c in claims if c["stage"] == "paid"), 2)},
        "refused": tot([c for c in claims if c["stage"] == "refused"]),
        "past": tot([c for c in claims if c["stage"] == "found" and c["window"] == "past"]),
        "leaks": tot(leaks), "leaksSoon": tot(soon_leaks),
        "removalsToTick": sum(1 for o in rem if o["needsTick"]),
        "disposed": tot([c for c in claims if c["type"] == "Disposed against your settings" and c["stage"] in ("found", "filed")]),
    }


def todo(today, claims, leaks, rem):
    out = []
    for c in claims:
        if c["stage"] == "found" and c["window"] == "open":
            out.append({"verb": "File claim", "kind": "file", "key": c["key"], "title": c.get("title") or c.get("sku"), "type": c["type"],
                        "sub": f"{c['type']} · {c.get('ref') or ''}", "value": c.get("value"), "days": c.get("daysLeft"), "image": c.get("image")})
        elif c.get("unread"):
            out.append({"verb": "Read Amazon's reply", "kind": "reply", "key": c["key"], "title": c.get("title") or c.get("sku"),
                        "type": c["type"], "sub": f"Case {c.get('caseId') or '—'} · Amazon: {(c['emails'][-1].get('verdict') or 'reply')}",
                        "value": c.get("value"), "days": None, "image": c.get("image")})
        elif c["stage"] == "filed" and c.get("amazonSays"):
            out.append({"verb": "Rebut the refusal", "kind": "reply", "key": c["key"], "title": c.get("title") or c.get("sku"),
                        "type": c["type"], "sub": f"Case {c.get('caseId') or '—'} · Amazon {'said no' if c['amazonSays'] == 'refused' else 'paid only part'}", "value": c.get("value"),
                        "days": None, "image": c.get("image")})
    for o in rem:
        if o["needsTick"]:
            out.append({"verb": "Tick removal arrival", "kind": "removal", "key": o["id"], "title": f"Removal order {o['id']}",
                        "type": "Removal", "sub": f"{o['shipped']} unit(s) shipped {o['shippedOn']} · count what arrived",
                        "value": o.get("value"), "days": o.get("daysLeft"), "image": None})
    for l in leaks:
        if l.get("opensIn") is not None and 0 <= l["opensIn"] <= 7:
            out.append({"verb": "Becomes claimable", "kind": "leak", "key": l["key"], "title": l.get("title") or l.get("sku") or l.get("ref"),
                        "type": l["kind"], "sub": f"{l['kind']} · claimable {l['opens']}", "value": l.get("value"), "days": l["opensIn"],
                        "image": l.get("image")})
    # replies to read come right after anything due within 3 days
    out.sort(key=lambda a: (a["days"] if a["days"] is not None else 3.5 if a["kind"] == "reply" else 999, -(a["value"] or 0)))
    return out


def scorecard(today, claims, leaks, reimb, st, reclaim):
    """ReclaimHQ vs the Command Centre during the trial. ReclaimHQ cases Amazon had already paid before the trial started
    are history, not new findings, so they're listed apart and kept out of the keep-or-cancel sums."""
    start, end = TRIAL
    mine_found = [c for c in claims if c["stage"] != "closed"] + [dict(l, type=l["kind"], stage="leak") for l in leaks]
    mine_filed = [c for c in claims if c.get("filedAt") and (_day(c["filedAt"]) or today) >= start]
    mine_paid = [c for c in claims if c["stage"] == "paid" and (_day((c.get("paid") or {}).get("date")) or today) >= start]
    paid_on = defaultdict(list)   # case ID -> dates Amazon paid on it
    for r in reimb:
        if r.get("case-id"):
            paid_on[r["case-id"]].append(_day(r.get("approval-date")))
    history, items = [], []
    for it in (st["reclaim"].get("items") or {}).values():
        dates = [d for d in paid_on.get(it.get("caseId") or "", []) if d]
        (history if dates and max(dates) < start else items).append(it)
    keys = {}
    for c in mine_found:
        for x in (c.get("ref"), c.get("asin"), c.get("caseId")):
            if x:
                keys.setdefault(x, c)

    def match(it):
        for x in (it.get("order"), it.get("reimbursementId"), it.get("asin"), it.get("caseId")):
            if x and x in keys:
                return keys[x]
        return None
    both, only_rhq = [], []
    for it in items:
        m = match(it)
        (both if m else only_rhq).append({**it, "ours": m["key"] if m else None})
    matched = {b["ours"] for b in both}
    only_us = [{"key": c["key"], "type": c["type"], "title": c.get("title"), "value": c.get("value"), "stage": c["stage"]}
               for c in mine_found if c["key"] not in matched]
    rhq_paid = [it for it in items if re.search(r"won|paid|reimbursed|recovered", it.get("status") or "", re.I)]
    rhq_filed = [it for it in items if it.get("caseId")]
    s = lambda xs: round(sum(x.get("value") or 0 for x in xs), 2)
    rc = reclaim or {}
    return {"trialStart": str(start), "trialEnd": str(end), "daysLeft": (end - today).days, "cost": RECLAIM_COST,
            "reclaimStatus": "past due" if rc.get("pastDue") else "needs login" if rc.get("needsLogin") else "live" if rc.get("configured") else "loading",
            "reclaimNote": (rc.get("errors") or [None])[0],
            "reclaimCounts": st["reclaim"].get("counts"), "reclaimDash": st["reclaim"].get("dashboard"),
            "ours": {"found": len(mine_found), "foundValue": s(mine_found), "filed": len(mine_filed), "filedValue": s(mine_filed),
                     "paid": len(mine_paid), "paidValue": round(sum((c.get("paid") or {}).get("amount") or 0 for c in mine_paid), 2)},
            "rhq": {"found": len(items), "foundValue": s(items), "filed": len(rhq_filed), "filedValue": s(rhq_filed),
                    "paid": len(rhq_paid), "paidValue": s(rhq_paid)},
            "both": both[:200], "onlyRhq": only_rhq[:200], "onlyUs": sorted(only_us, key=lambda x: -(x["value"] or 0))[:200],
            "history": history[:100], "historyValue": s(history),
            "onlyRhqValue": s(only_rhq), "onlyUsValue": s(only_us)}


def _vat_status(c, vat_orders, card_order):
    """Where the claim's purchase invoice stands with the VAT chaser (every non-Amazon order is chased)."""
    store, order = card_order.get(c.get("sku")) or ("", None)
    o = None
    if order:
        o = vat_orders.get(re.sub(r"[^A-Z0-9]", "", order.upper()))
    if not o:
        o = next((x for x in vat_orders.values() if c.get("sku") in (x.get("claimSkus") or [])), None)
    if o:
        return {k: o.get(k) for k in ("supplier", "order", "status", "requestedAt", "remindedAt", "invoicePath", "contact", "account")}
    if re.match(r"^amazon", store, re.I):
        return {"supplier": store, "order": order, "status": "amazon"}
    return {"supplier": store or None, "order": order, "status": "queued" if order else "unknown"}


# ---------- Sourcing cost (user, 23 Oct 2026: "ensure my sourcing cost is updated and accepted before we start any claim,
# like ReclaimHQ"; "give me an option to change and confirm sourcing cost so I know how much I'll be reimbursed") ----------
def load_costs():
    return _load(COSTS, {})


def cost_set(fnsku, **fields):
    with lock:
        costs = load_costs()
        row = costs.setdefault(fnsku, {})
        row.update({k: v for k, v in fields.items() if v is not None})
        for k, v in fields.items():
            if v is None:
                row.pop(k, None)
        _save(COSTS, costs)
        return row


def cost_info(fnsku, c):
    """Amazon's cost on file, whether it's accepted, the user's own cost and the payout to expect for this claim."""
    row = (load_costs().get(fnsku) or {}) if fnsku else {}
    yours = c.get("unitCost")
    amazon = row.get("amazonCost")
    accepted = bool(amazon is not None and (ACCEPTED.search(row.get("source") or "") or (yours and amazon >= yours - 0.5)))
    units = c.get("units") or 0
    kind = c.get("type")
    if kind in COST_TYPES:
        unit = amazon if amazon is not None else None
        basis = "Amazon's sourcing cost on file" if amazon is not None else "Amazon's cost isn't read yet"
    elif kind == "Underpaid":
        unit = row.get("userCost") or yours
        basis = "the full unit value you enter in the dispute (it replaces the cost on file)"
    else:
        unit, basis = None, "customer-order claims pay the refund minus fees and VAT, not your cost"
    paid_already = (c.get("unitCost") or 0) * units - (c.get("value") or 0) if kind == "Underpaid" else 0
    payout = round(unit * units - paid_already, 2) if unit is not None and units else None
    need = kind in COST_TYPES and not accepted
    return {"fnsku": fnsku, "amazonCost": amazon, "source": row.get("source"), "readAt": row.get("readAt"), "submitted": row.get("submitted"),
            "proofNeeded": row.get("proofNeeded"), "eligible": row.get("eligible"), "userCost": row.get("userCost"), "confirmedAt": row.get("confirmedAt"),
            "sentAt": row.get("sentAt"), "yourCost": yours, "accepted": accepted, "payout": payout, "payoutBasis": basis,
            "blocksFiling": need or (kind == "Underpaid" and not row.get("confirmedAt")),
            "why": ("Confirm the unit value first: the dispute replaces the cost on file." if kind == "Underpaid" and not row.get("confirmedAt")
                    else f"Amazon would pay £{amazon:.2f} a unit ({(row.get('source') or 'its estimate').lower()}) against your £{yours:.2f}: update and get the cost accepted first."
                    if need and amazon is not None and yours else "Read Amazon's sourcing cost for this FNSKU first." if need else "")}


# ---------- Case file for the assistant ----------
def dossier(key, data):
    """Everything about one claim as text: the claim, Amazon's rows behind it, case emails and the user's notes."""
    c = next((x for x in data.get("claims") or [] if x["key"] == key), None)
    if not c:
        l = next((x for x in data.get("leaks") or [] if x["key"] == key), None)
        return json.dumps(l, ensure_ascii=False, indent=1) if l else "(no claim selected)"
    rows, emails = evidence(c)
    claim = {k: c.get(k) for k in ("type", "title", "sku", "fnsku", "asin", "units", "unitCost", "value", "date", "event", "ref", "note",
                                   "opens", "closes", "daysLeft", "window", "stage", "filedAt", "caseId", "caseFrom", "proactive",
                                   "refusedAt", "paid", "where", "needsInvoice", "invoice", "findInvoice", "purchase", "userNote", "case")}
    parts = [f"# The claim\n{json.dumps(claim, ensure_ascii=False, indent=1, default=str)}"]
    for name, r in rows.items():
        if r:
            parts.append(f"# Amazon data: {name}\n{json.dumps(r, ensure_ascii=False, default=str)}")
    parts.append("# Amazon's emails about this claim (Seller Support)\n" + (json.dumps(emails, ensure_ascii=False, indent=1) if emails else "none found in the inboxes"))
    return "\n\n".join(parts)


def _iso(d):
    x = _day(d)
    return str(x) if x else d


def evidence(c):
    """Amazon's own rows behind one claim, plus the full case emails. Everything for the product (FNSKU and SKU), oldest
    first with ISO dates, so the assistant can answer from the data instead of asking (user, 23 Oct 2026). The ledger is
    stored newest-first: never slice it before sorting."""
    ext, rep = _cached(REPORTS, {}), _cached(ROOT / "amz_reports.json", {})
    ledger = ext.get("ledger") or rep.get("ledger") or []
    reimb = ext.get("reimb") or rep.get("reimb") or []
    sku, fn, ref = c.get("sku"), c.get("fnsku"), c.get("ref")
    mine = [r for r in ledger if (fn and r.get("FNSKU") == fn) or r.get("MSKU") == sku or (ref and r.get("Reference ID") == ref)]
    mine = sorted(({**{k: r.get(k) for k in ("Event Type", "Quantity", "Disposition", "Reason", "Fulfillment Center", "Reference ID",
                                                 "Unreconciled Quantity", "MSKU", "FNSKU")}, "Date": _iso(r.get("Date"))} for r in mine),
                  key=lambda r: r["Date"] or "")
    totals = defaultdict(int)
    for r in mine:
        totals[f"{r['Event Type']}{' ' + r['Reason'] if r.get('Reason') else ''}{' ' + r['Disposition'] if r['Event Type'] in ('CustomerReturns', 'VendorReturns', 'Adjustments') else ''}"] += _int(r["Quantity"])
    rem = []
    for o in removals(ext, load_state()["removals"], {}):
        lines = [ln for ln in o["lines"] if ln["sku"] == sku or (fn and ln["fnsku"] == fn)]
        if lines:
            rem.append({k: o.get(k) for k in ("id", "type", "source", "status", "created", "updated", "arrived", "tickNote")}
                       | {"lines": [{k: ln.get(k) for k in ("sku", "fnsku", "disposition", "requested", "cancelled", "shipped", "disposed", "arrived")} for ln in lines],
                          "shipments": [s for s in o["ships"] if s["sku"] == sku or not s["sku"]]})
    ships = []
    for s in _cached(ROOT / "amzops_last.json", {}).get("shipments") or []:
        for i in s.get("items") or []:
            if i.get("sku") == sku or (fn and i.get("fnsku") == fn):
                ships.append({"shipment": s["id"], "name": s.get("name"), "status": s.get("status"), "fc": s.get("fc"), "sent": i["sent"],
                              "received": i["got"], "short": i["short"], "firstReceived": s.get("firstReceived"), "lastReceived": s.get("lastReceived")})
    asin = c.get("asin")
    rows = {
        "stock ledger totals for this product (units)": dict(totals),
        "stock ledger rows for this product, oldest first": mine[-250:],
        "removal orders with this product (shipments, tracking, the user's arrival tick)": rem,
        "inbound shipments with this product": ships,
        "reimbursements (this product / order / case), oldest first": sorted(
            [{k: r.get(k) for k in ("approval-date", "reimbursement-id", "case-id", "amazon-order-id", "reason", "sku", "fnsku", "amount-per-unit",
                                    "amount-total", "quantity-reimbursed-cash", "quantity-reimbursed-inventory", "original-reimbursement-id")}
             for r in reimb if r.get("sku") == sku or (fn and r.get("fnsku") == fn) or (asin and r.get("asin") == asin)
             or (ref and r.get("amazon-order-id") == ref) or (c.get("caseId") and r.get("case-id") == c.get("caseId"))],
            key=lambda r: r.get("approval-date") or ""),
        "customer returns (this order / product)": [r for r in rep.get("returns") or [] if r.get("order-id") == ref or r.get("sku") == sku
                                                    or (fn and r.get("fnsku") == fn)],
        "refunds (this order / product)": [r for r in rep.get("refunds") or [] if r.get("order") == ref or r.get("sku") == sku],
        "sourcing cost on Amazon for this FNSKU": cost_info(fn, c),
    }
    mail = _cached(MAIL, {"msgs": {}}).get("msgs") or {}
    emails = [{"id": m["id"], "date": m.get("date"), "subject": mail.get(m["id"], {}).get("subject"), "verdict": m.get("verdict"),
               "account": m.get("account"), "body": mail.get(m["id"], {}).get("body", "")[:6000]} for m in c.get("emails") or []]
    return rows, emails


def general_dossier(data):
    """For questions that aren't about one claim: the open list, leaks and totals."""
    cs = [{k: c.get(k) for k in ("key", "type", "title", "sku", "value", "daysLeft", "window", "stage", "caseId")} for c in data.get("claims") or []]
    ls = [{k: l.get(k) for k in ("kind", "title", "sku", "value", "opens", "closes", "why")} for l in data.get("leaks") or []]
    return (f"# Totals\n{json.dumps(data.get('overview'), default=str)}\n\n# Claims (all stages)\n{json.dumps(cs[:120], ensure_ascii=False, default=str)}"
            f"\n\n# Leaks\n{json.dumps(ls[:60], ensure_ascii=False, default=str)}")


if __name__ == "__main__":
    import sys
    if "--reports" in sys.argv:
        refresh_reports(force=True)
    if "--mail" in sys.argv:
        m = scan_mail()
        print(len(m["msgs"]), "case emails", m.get("errors"))
    d = build()
    print(json.dumps(d["overview"], indent=1, default=str))
    print("todo", len(d["todo"]))
    for a in d["todo"][:12]:
        print(" ", a["verb"], "|", a["title"][:50], "|", a["sub"], "|", a["value"], "|", a["days"])
    print("claims", len(d["claims"]))
    for c in d["claims"][:40]:
        print(f"  {c['stage']:<7} {c['window']:<5} {str(c.get('daysLeft')):>5}d  £{c.get('value')}  {c['type']:<30} {c.get('sku')}  {c.get('caseId') or ''}")
    print("leaks", len(d["leaks"]))
    for l in d["leaks"][:20]:
        print(f"  {l['kind']:<32} £{l.get('value')}  opens {l.get('opens')}  {l.get('sku') or l.get('ref')}")
    print("removals", len(d["removals"]), "to tick", sum(o["needsTick"] for o in d["removals"]))
    print("stock rows", d["stockCount"], [ (r["sku"], r["flags"], r["disposed"]) for r in d["stock"][:5]])
    print(json.dumps({k: v for k, v in d["scorecard"].items() if k not in ("both", "onlyRhq", "onlyUs")}, default=str))
