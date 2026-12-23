"""Command Centre - demo mode.

Serves the dashboard from ./app at http://127.0.0.1:8799 and answers every /api/* endpoint
with realistic but entirely FAKE data, generated relative to today's date so the charts look alive.

    python demo_server.py

No accounts, API keys, browser sessions or third-party packages are needed (standard library only).
Nothing here is real: products, companies, people, order numbers and amounts are all invented.

The older pages (Calendar, ISA, Job hunt, Deals, Important, delivery codes) are generated below. The newer pages
(Purchases, Sales, Money, Shipments, Claims, money at stake, the must-action list ...) read demo_data/*.json: fake
records in the exact shape the real API returns, with every name, order, email and amount invented. Dates in them are
moved forward to today when served, so the pages always look current.
"""
import hashlib
import json
import math
import random
import re
import sys
import threading
from datetime import date, datetime, timedelta
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

HOST, PORT = "127.0.0.1", 8799
APP_DIR = Path(__file__).parent / "app"
DATA_DIR = Path(__file__).parent / "demo_data"
STARTED = datetime.now() - timedelta(hours=6, minutes=12)


# ---------- helpers ----------
def now():
    return datetime.now()


def today():
    return date.today()


def iso(dt):
    return dt.isoformat(timespec="minutes")


def hm():
    return now().strftime("%H:%M")


def seeded(*parts):
    """A random generator that gives the same numbers for the same key (stable across reloads)."""
    h = hashlib.md5("|".join(map(str, parts)).encode()).hexdigest()
    return random.Random(int(h[:12], 16))


def label(d):
    return f"{d.day} {d.strftime('%b')}"


# ---------- demo_data fixtures (newer pages) ----------
_ISO = re.compile(r"^(\d{4}-\d{2}-\d{2})(.*)$")
_DM = re.compile(r"^((?:Mon|Tue|Wed|Thu|Fri|Sat|Sun),? )?(\d{1,2}) (Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)( \d{4})?( \d{1,2}:\d{2})?$")
_fixtures = {}


def _shift(o, days, year):
    """Move every date in a fixture forward by `days` (ISO dates, datetimes and "18 Nov" style labels)."""
    if isinstance(o, dict):
        return {_shift(k, days, year) if isinstance(k, str) and _ISO.match(k) else k: _shift(v, days, year) for k, v in o.items()}
    if isinstance(o, list):
        return [_shift(v, days, year) for v in o]
    if isinstance(o, str):
        m = _ISO.match(o)
        if m:
            try:
                return str(date.fromisoformat(m.group(1)) + timedelta(days=days)) + m.group(2)
            except ValueError:
                return o
        m = _DM.match(o)
        if m:
            try:
                d = datetime.strptime(f"{m.group(2)} {m.group(3)} {(m.group(4) or str(year)).strip()}", "%d %b %Y").date()
            except ValueError:
                return o
            d += timedelta(days=days)
            return (d.strftime("%a ") if m.group(1) else "") + f"{d.day} {d.strftime('%b')}" + (f" {d.year}" if m.group(4) else "") + (m.group(5) or "")
    return o


def fixture(name):
    """demo_data/<name>.json with its dates moved to today (cached per day)."""
    key = (name, today())
    if key not in _fixtures:
        raw = json.loads((DATA_DIR / f"{name}.json").read_text(encoding="utf-8"))
        snap = date.fromisoformat(raw["_snapshot"])
        _fixtures[key] = _shift(raw["data"], (today() - snap).days, snap.year)
    return _fixtures[key]


# ---------- important emails + delivery codes ----------
def important():
    n = now()
    gcal = lambda title, when: "https://calendar.google.com/calendar/render?action=TEMPLATE&text=" + quote(title) + "&dates=" + when.strftime("%Y%m%dT%H%M00") + "/" + (when + timedelta(hours=1)).strftime("%Y%m%dT%H%M00")
    interview = (n + timedelta(days=2)).replace(hour=10, minute=30, second=0, microsecond=0)
    dentist = (n + timedelta(days=5)).replace(hour=15, minute=0, second=0, microsecond=0)
    items = [
        {"id": "demo-m1", "from": "Example Bank", "subject": "Unusual sign-in attempt on your business account", "category": "Security", "priority": 1,
         "reason": "Security alert", "unread": True, "received": iso(n - timedelta(minutes=48)),
         "snippet": "We noticed a sign-in from a new device. If this was you, no action is needed. If not, please secure your account now."},
        {"id": "demo-m2", "from": "Northwind Analytics Recruiting", "subject": "Interview invitation: Graduate Data Analyst", "category": "Job", "priority": 1,
         "reason": "Interview", "unread": True, "received": iso(n - timedelta(hours=3)),
         "snippet": "Thanks for applying. We'd like to invite you to a 45-minute video interview with the analytics team.",
         "eventDate": iso(interview), "eventTimed": True, "calendarUrl": gcal("Interview: Northwind Analytics", interview)},
        {"id": "demo-m3", "from": "Marketplace Seller Support", "subject": "Action needed: verify invoice for listing DEMO4N9P0Q", "category": "Business", "priority": 1,
         "reason": "Account health", "unread": False, "received": iso(n - timedelta(hours=9)),
         "snippet": "To keep this listing active, please upload a supplier invoice within 7 days."},
        {"id": "demo-m4", "from": "Courier Co", "subject": "We missed you: parcel held at your local depot", "category": "Life", "priority": 2,
         "reason": "Missed delivery", "unread": True, "received": iso(n - timedelta(hours=20)), "count": 2,
         "snippet": "Your parcel is being held for collection until Saturday. Bring photo ID and your collection code."},
        {"id": "demo-m5", "from": "Example Energy", "subject": "Your bill is ready: £84.20 due on the 28th", "category": "Money", "priority": 2,
         "reason": "Bill due", "unread": False, "received": iso(n - timedelta(days=1, hours=4)),
         "snippet": "Your latest statement is now available. The Direct Debit will be collected on the 28th."},
        {"id": "demo-m6", "from": "High Street Dental", "subject": "Appointment reminder", "category": "Life", "priority": 2,
         "reason": "Appointment", "unread": False, "received": iso(n - timedelta(days=1, hours=9)),
         "snippet": "This is a reminder of your check-up appointment. Reply C to confirm.",
         "eventDate": iso(dentist), "eventTimed": True, "calendarUrl": gcal("Dentist check-up", dentist)},
        {"id": "demo-m7", "from": "Sam (supplier)", "subject": "Re: pallet pricing for next month", "category": "People", "priority": 3,
         "reason": "Real person", "unread": False, "received": iso(n - timedelta(days=2, hours=2)),
         "snippet": "Hi, happy to hold last month's price if you can confirm the order by Friday. Cheers, Sam"},
        {"id": "demo-m8", "from": "Tax Office (demo)", "subject": "Your VAT return is due in 12 days", "category": "Money", "priority": 2,
         "reason": "Tax deadline", "unread": True, "received": iso(n - timedelta(days=3)),
         "snippet": "This is a reminder that your next VAT return and payment are due soon."},
    ]
    for x in items:
        x.setdefault("count", 1)
        x.update({"account": "demo@example.com", "to": "demo@example.com", "fromAddr": "noreply@example.com", "url": "https://mail.google.com/",
                  "groupKey": x["id"], "done": False})
    counts = {p: sum(1 for x in items if x["priority"] == p) for p in (1, 2, 3)}
    return {"configured": True, "updated": hm(), "errors": [], "accounts": ["demo@example.com", "orders@example.com"], "days": 7,
            "counts": counts, "unreadHigh": sum(1 for x in items if x["priority"] == 1 and x["unread"]), "items": items}


def otp():
    n = now()
    codes = [
        {"id": "demo-otp1", "code": "482913", "carrier": "Courier Co", "subject": "Your parcel arrives today: one-time code inside", "window": "today 10am - 2pm",
         "order": "DEMO-302-1184-55", "parcel": None, "item": "Noise Cancelling Wireless Headphones", "town": "Prep Town", "dest": "Prep",
         "to": "orders@example.com", "account": "orders@example.com", "received": iso(n - timedelta(hours=2)), "today": True, "posted": True},
        {"id": "demo-otp2", "code": "7351", "carrier": "Parcel Express", "subject": "Your delivery PIN", "window": "today 1pm - 2pm",
         "order": None, "parcel": "DEMO 4410 2277 91", "item": "Building Bricks Space Shuttle Set", "town": "Home Town", "dest": "Me",
         "to": "demo@example.com", "account": "demo@example.com", "received": iso(n - timedelta(minutes=35)), "today": True, "posted": True},
    ]
    return {"configured": True, "updated": hm(), "webhook": True, "errors": [], "postedNow": [], "codes": codes}


# ---------- calendar ----------
def calendar():
    t = datetime.combine(today(), datetime.min.time())
    ev = lambda d, h, m, mins, title, kind, cal, loc="": {
        "title": title, "start": iso(t + timedelta(days=d, hours=h, minutes=m)), "end": iso(t + timedelta(days=d, hours=h, minutes=m + mins)),
        "allDay": False, "location": loc, "calendar": cal, "kind": kind}
    allday = lambda d, title, kind, cal: {"title": title, "start": str(today() + timedelta(days=d)) + "T00:00", "end": str(today() + timedelta(days=d + 1)) + "T00:00",
                                         "allDay": True, "location": "", "calendar": cal, "kind": kind}
    events = [
        ev(0, 9, 0, 30, "Book inbound shipment with prep centre", "fba", "Business"),
        ev(0, 13, 0, 60, "Collect parcel from depot", "life", "Personal", "Courier Co depot"),
        ev(0, 16, 30, 45, "Supplier call: pallet pricing", "fba", "Business"),
        ev(1, 11, 0, 60, "Online assessment: Business Analyst (Lakeside Group)", "job", "Job hunt"),
        ev(2, 10, 30, 45, "Interview: Northwind Analytics", "job", "Job hunt", "Video call"),
        allday(3, "VAT return prep", "fba", "Business"),
        ev(4, 18, 0, 90, "Five-a-side football", "life", "Personal", "Leisure centre"),
        ev(5, 15, 0, 30, "Dentist check-up", "life", "Personal", "High Street Dental"),
        ev(6, 10, 0, 60, "Weekly stock review", "fba", "Business"),
        ev(8, 9, 30, 30, "Card repayment due", "fba", "Business"),
        ev(10, 14, 0, 60, "Assessment centre: Graduate SDR (Brightwave)", "job", "Job hunt", "Central London"),
        ev(12, 19, 0, 120, "Dinner with friends", "life", "Personal"),
    ]
    return {"configured": True, "updated": hm(), "errors": [], "calendars": ["Business", "Job hunt", "Personal"], "today": str(today()), "events": events}


# ---------- ISA ----------
FUNDS = [
    ("GLBL", "Global All Cap Index Fund (demo)", 38.2, 152.40, 0.23, 0.00031),
    ("USEQ", "US Equity Index Fund (demo)", 9.85, 612.10, 0.10, 0.00042),
    ("DEVX", "Developed World ex-UK Index Fund (demo)", 21.4, 498.75, 0.14, 0.00035),
    ("UKEQ", "UK Equity Index Fund (demo)", 14.6, 231.90, 0.06, 0.00012),
    ("EMKT", "Emerging Markets Index Fund (demo)", 31.0, 104.20, 0.22, 0.00018),
]
ISA_CASH = 142.37
ISA_NET = 16850.0


def isa():
    t0 = today()
    dates = [t0 - timedelta(days=i) for i in range(182, 0, -1)]
    dates = [d for d in dates if d.weekday() < 5]
    rows, series = [], [ISA_CASH] * len(dates)
    for k, (tic, name, units, price_now, ocf, drift) in enumerate(FUNDS):
        r = seeded("isa", tic, t0.isoformat())
        # walk backwards from today's price so the history ends where the live price is
        prices, p = [], price_now
        for _ in dates:
            prices.append(p)
            p = p / (1 + drift + r.gauss(0, 0.007))
        prices.reverse()
        prev = prices[-1]
        cost = units * price_now * r.uniform(0.84, 0.95)
        value = units * price_now
        for i, pp in enumerate(prices):
            series[i] += units * pp
        rows.append({"ticker": tic, "name": name, "units": units, "avgCost": round(cost / units, 2), "price": round(price_now, 4),
                     "value": round(value, 2), "cost": round(cost, 2), "gain": round(value - cost, 2),
                     "gainPct": round((value - cost) / cost * 100, 2), "day": round(units * (price_now - prev), 2),
                     "dayPct": round((price_now - prev) / prev * 100, 2), "ocf": ocf, "priced": "live" if k < 2 else "daily NAV"})
    total = sum(r["value"] for r in rows) + ISA_CASH
    invested = sum(r["cost"] for r in rows) + ISA_CASH
    day = sum(r["day"] for r in rows)
    for r in rows:
        r["weight"] = round(r["value"] / total * 100, 2)
    rows.sort(key=lambda r: -r["value"])
    series = [round(v, 2) for v in series] + [round(total, 2)]
    hdates = [str(d) for d in dates] + [str(t0)]
    w_ocf = sum(r["ocf"] * r["value"] for r in rows) / (total - ISA_CASH)
    return {"configured": True, "updated": hm(), "errors": [], "account": "Stocks & Shares ISA (demo)", "holdingsAsOf": str(t0 - timedelta(days=4)),
            "value": round(total, 2), "invested": round(invested, 2), "gain": round(total - invested, 2),
            "gainPct": round((total - invested) / invested * 100, 2), "day": round(day, 2), "dayPct": round(day / (total - day) * 100, 2),
            "netContributions": ISA_NET, "return": round(total - ISA_NET, 2), "cash": ISA_CASH, "ocf": round(w_ocf, 3),
            "annualFees": round(w_ocf / 100 * (total - ISA_CASH), 2), "holdings": rows, "historyDates": hdates, "history": series}


def isa_holdings():
    return {"account": "Stocks & Shares ISA (demo)", "asOf": str(today() - timedelta(days=4)), "cash": ISA_CASH, "netContributions": ISA_NET,
            "holdings": [{"ticker": t, "name": n, "units": u, "totalCost": round(u * p * 0.9, 2), "ocf": o} for t, n, u, p, o, _ in FUNDS]}


# ---------- deal monitors ----------
LEADS = [
    # title, source, buy, was, sell, hours ago, spm, store
    ("Cordless Stick Vacuum, 2-in-1 Lightweight, Grey", "LeadSite", 99.0, 149.0, 179.99, 1.5, 40, "Currys"),
    ("Air Fryer 5.5L Digital, Black", "Discord", 59.99, 79.99, 109.99, 3, 120, "Argos"),
    ("Building Bricks Space Shuttle Set (1,200 pieces)", "Currys", 64.99, 89.99, 104.0, 5, 65, "Currys"),
    ("Noise Cancelling Wireless Headphones, Midnight", "LeadSite", 129.0, 199.0, 189.0, 8, 30, "Amazon DE"),
    ("Electric Toothbrush Twin Pack with Travel Case", "Discord", 44.99, 69.99, 79.95, 22, 210, "B&Q"),
    ("Robot Window Cleaner, Compact", "Currys", 89.0, None, 139.0, 27, 18, "Currys"),
    ("Smart Plug Mini 4-Pack, Wi-Fi", "LeadSite", 24.0, 34.99, 39.99, 30, 300, "Argos"),
    ("Family Board Game: Island Explorers", "Discord", 17.5, 29.99, 32.99, 50, 90, "B&Q"),
    ("Hair Styler Multi-Attachment Set", "HUKD", 149.99, 199.99, None, 2, None, "Argos"),
    ("LED Desk Lamp with Wireless Charger", "HUKD", 27.99, 44.99, None, 6, None, "B&Q"),
]


def monitors():
    n = now()
    leads = []
    for i, (title, src, buy, was, sell, hrs, spm, store) in enumerate(LEADS):
        t = n - timedelta(hours=hrs)
        profit = round(sell * 0.85 - buy - 4.2, 2) if sell else None
        roi = round(profit / buy * 100) if profit is not None else None
        lead = {"title": title, "source": src, "monitor": src.lower(), "buy": buy, "was": was, "sell": sell, "profit": profit, "roi": roi,
                "store": store, "spm": spm, "tag": "Price drop" if was else "", "via": src, "time": iso(t),
                "url": "https://www.example.com/deals/demo-" + str(i), "supplierUrl": "https://www.example.com/shop/demo-" + str(i),
                "key": f"{src}|demo-{i}|{t.date()}"}
        if i == 0:
            lead["topPick"], lead["pickWhy"] = True, "Matches the brands you usually buy"
        if i == 7:
            lead["status"], lead["statusAt"] = "bought", iso(n - timedelta(hours=20))
        leads.append(lead)
    t0 = today()
    days = [t0 - timedelta(days=k) for k in range(6, -1, -1)]
    per_day = {}
    for st in ("HUKD", "LeadSite", "Currys", "Discord"):
        r = seeded("perday", st, t0.isoformat())
        base = {"HUKD": 9, "LeadSite": 3, "Currys": 2, "Discord": 4}[st]
        per_day[st] = [max(0, base + r.randint(-2, 3)) for _ in days]
    for l in leads:
        if l["time"][:10] == str(t0):
            per_day[l["source"]][-1] = max(per_day[l["source"]][-1], sum(1 for x in leads if x["source"] == l["source"] and x["time"][:10] == str(t0)))
    mon = lambda mid, name, store, desc, status, mins, event, med, best: {
        "id": mid, "name": name, "store": store, "desc": desc, "status": status, "running": status != "err", "canStart": status == "err",
        "lastActivity": iso(n - timedelta(minutes=mins)), "lastActivityMin": mins, "lastEvent": event, "warnings24h": 0,
        "leadsToday": per_day[store][-1], "leadsWeek": sum(per_day[store]), "medianRoi": med, "bestProfit": best,
        "lastLead": leads[0]["time"]}
    monitors_ = [
        mon("hukd", "HUKD Hot Deals", "HUKD", "Every 5 min · resale filter · posts to Discord", "ok", 2, "checked 40 hot deals, 1 new post", None, None),
        mon("leadsite", "LeadSite new-lead notifier", "LeadSite", "Every 10 min · new deal → Discord embed", "ok", 6, "no new leads", 24, 41.8),
        mon("currys", "Currys price drops", "Currys", "Every 15 min · price drop + profit check", "ok", 11, "scanned 312 products, 2 drops", 19, 18.4),
        {**mon("discord", "Discord picks", "Discord", "On-demand checks of #deals-uk, #deals-eu (demo)", "ok", 140, "ask Claude: “check my Discord leads”", 31, 22.6),
         "manual": True, "running": True, "canStart": False},
    ]
    return {"configured": True, "updated": hm(), "errors": [], "monitors": monitors_, "leads": leads,
            "days": [d.strftime("%a") if d != t0 else "Today" for d in days], "perDay": per_day,
            "totals": {"today": sum(m["leadsToday"] for m in monitors_), "week": sum(m["leadsWeek"] for m in monitors_),
                       "running": sum(1 for m in monitors_ if m["running"] and not m.get("manual")),
                       "count": sum(1 for m in monitors_ if not m.get("manual"))}}


# ---------- jobs ----------
def jobs():
    t0 = today()
    r = seeded("jobs", t0.isoformat())
    matches_src = [
        ("Graduate Data Analyst", "Northwind Analytics", "London · Hybrid", "£30,000", 10, "LinkedIn", 0),
        ("Business Analyst", "Lakeside Group", "Manchester · Hybrid", "£32,000", 10, "Indeed", 0),
        ("Sales Development Representative", "Brightwave Software", "London", "£28,000 + OTE", 9, "Otta", 1),
        ("Junior Insights Analyst", "Contoso Retail", "Remote UK", "£29,500", 9, "Totaljobs", 1),
        ("Graduate Commercial Analyst", "Fabrikam Foods", "Leeds · Hybrid", "£31,000", 9, "Reed", 2),
        ("Business Development Representative", "Bluebird Payments", "London · Hybrid", "£30,000 + OTE", 9, "Glassdoor", 3),
        ("Operations Analyst", "Harbour Logistics", "Birmingham", "£29,000", 9, "CV-Library", 4),
        ("Graduate Data Analyst", "Tailspin Travel", "Bristol · Hybrid", "£28,500", 9, "Guardian Jobs", 5),
    ]
    matches = [{"title": t, "company": c, "location": loc, "salary": sal, "rating": rt, "source": src,
                "url": "https://www.example.com/jobs/demo-" + str(i), "found": str(t0 - timedelta(days=d))}
               for i, (t, c, loc, sal, rt, src, d) in enumerate(matches_src)]
    in_process = [
        {"company": "Northwind Analytics", "role": "Graduate Data Analyst", "status": "Interview", "deadline": str(t0 + timedelta(days=2)), "notes": "45-min video interview with the analytics lead. Prepare SQL examples."},
        {"company": "Lakeside Group", "role": "Business Analyst", "status": "Online assessment", "deadline": str(t0 + timedelta(days=1)), "notes": "Numerical and situational judgement tests."},
        {"company": "Brightwave Software", "role": "Graduate SDR", "status": "Assessment centre", "deadline": str(t0 + timedelta(days=10)), "notes": ""},
        {"company": "Contoso Retail", "role": "Junior Insights Analyst", "status": "Phone screening", "deadline": "", "notes": "Recruiter call went well, waiting on next steps."},
    ]
    recent_src = [(0, "Northwind Analytics", "Graduate Data Analyst", "Interview booked"), (0, "Harbour Logistics", "Operations Analyst", "Applied"),
                  (1, "Lakeside Group", "Business Analyst", "Online assessment received"), (1, "Tailspin Travel", "Graduate Data Analyst", "Applied"),
                  (2, "Woodgrove Bank", "Graduate Analyst", "Rejected"), (2, "Bluebird Payments", "BDR", "Applied"),
                  (3, "Contoso Retail", "Junior Insights Analyst", "Phone screening"), (4, "Fabrikam Foods", "Commercial Analyst", "Waiting for reply"),
                  (5, "Litware Media", "Marketing Analyst", "Denied")]
    recent = [{"date": str(t0 - timedelta(days=d)), "company": c, "role": ro, "change": ch} for d, c, ro, ch in recent_src]
    days30 = [t0 - timedelta(days=n) for n in range(29, -1, -1)]
    applied30 = [0 if d.weekday() == 6 else r.choice([0, 1, 1, 2, 2, 3, 4]) for d in days30]
    applied_week = sum(applied30[-7:])
    return {
        "configured": True, "updated": hm(), "site": "https://job-dashboard.example.com/",
        "counts": {"scraped": 4218, "open": 186, "foundToday": 23, "foundWeek": 141, "goodWeek": 12, "goodToday": 2, "topTotal": 37,
                   "applications": 64, "appliedWeek": applied_week},
        "pipeline": [{"label": "Top matches · 7d", "n": 12}, {"label": "Applied", "n": 64}, {"label": "Awaiting reply", "n": 31},
                     {"label": "In process", "n": 4}, {"label": "Offers", "n": 0}, {"label": "Rejected", "n": 29}],
        "matches": matches, "inProcess": in_process,
        "deadlines": [{"company": x["company"], "role": x["role"], "status": x["status"], "deadline": x["deadline"],
                       "days": (date.fromisoformat(x["deadline"]) - t0).days} for x in in_process if x["deadline"]],
        "recent": recent, "appliedLabels": [label(d) for d in days30], "applied30": applied30,
    }


def health():
    """Every source checked a few minutes ago, none failing (the source list follows the real server's)."""
    n = now()
    keys = sorted(set(fixture("health").get("checked", {})) | {"fba", "jobs", "isa", "monitors", "calendar", "important", "otp", "purchases"})
    return {"status": "ok", "demo": True, "started": STARTED.strftime("%Y-%m-%dT%H:%M:%S"),
            "checked": {k: (n - timedelta(seconds=30 + seeded("h", k).randint(0, 600))).strftime("%Y-%m-%dT%H:%M:%S") for k in keys},
            "errors": {k: False for k in keys}}


def deadlines():
    n = now()
    return {"lastRun": iso(n - timedelta(minutes=18)), "lastResult": {"added": 1, "updated": 0, "errors": []},
            "events": [{"title": "Energy bill Direct Debit", "start": str(today() + timedelta(days=14)), "type": "bill", "who": "Example Energy",
                        "account": "demo@example.com", "subject": "Your bill is ready", "link": "https://mail.google.com/"}]}


DEMO_CHAT = ("This is **demo mode**, so I'm not connected to a model or any real data. In the real Command Centre the claims "
             "assistant sends the case, its evidence and Amazon's replies to the local Claude CLI (no tools, data treated as "
             "data) and drafts the next message for you to check.")
_chats = {}
_chat_lock = threading.Lock()

# GET path prefix -> demo_data fixture (longest prefix first)
FIXTURE_ROUTES = [
    ("/api/claims/evidence", "claims_evidence"), ("/api/claims", "claims"), ("/api/purchases/older", "purchases_older"),
    ("/api/purchases", "purchases"), ("/api/fba/range", "fba_range"), ("/api/fba", "fba"), ("/api/amzops", "amzops"),
    ("/api/amz", "amz"), ("/api/money", "money"), ("/api/cash", "cash"), ("/api/stake", "stake"), ("/api/nag", "nag"),
    ("/api/keepa", "keepa"), ("/api/taxcodes", "taxcodes"), ("/api/vat-invoices", "vat_invoices"),
]


def demo_thumb(path):
    """A product tile for /demo-img/<n>.svg: a soft colour and a parcel outline (the real pages show product photos)."""
    try:
        n = int(path.rsplit("/", 1)[-1].split(".")[0])
    except ValueError:
        n = 0
    hue = (n * 47) % 360
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1">'
            f'<stop offset="0" stop-color="hsl({hue},70%,88%)"/><stop offset="1" stop-color="hsl({(hue + 40) % 360},70%,74%)"/>'
            f'</linearGradient></defs><rect width="64" height="64" rx="10" fill="url(#g)"/>'
            f'<path d="M18 25l14-7 14 7v16l-14 7-14-7z M18 25l14 7 14-7 M32 32v16" fill="none" '
            f'stroke="hsl({hue},45%,35%)" stroke-width="2.5" stroke-linejoin="round"/></svg>')


# ---------- HTTP ----------
class Handler(SimpleHTTPRequestHandler):
    def send_json(self, obj, status=200):
        body = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_svg(self, svg):
        body = svg.encode()
        self.send_response(200)
        self.send_header("Content-Type", "image/svg+xml")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def redirect(self, where):
        self.send_response(302)
        self.send_header("Location", where)
        self.end_headers()

    def do_GET(self):
        p = self.path
        if p.startswith("/demo-img/"):
            return self.send_svg(demo_thumb(p))
        if not p.startswith("/api/"):
            return super().do_GET()
        if p.startswith("/api/health"):
            return self.send_json(health())
        if p.startswith("/api/isa/holdings"):
            return self.send_json(isa_holdings())
        if p.startswith("/api/bank/connect") or p.startswith("/api/bank/callback"):
            return self.redirect("/#money?msg=" + quote("Demo mode: bank connections are switched off"))
        if p.startswith("/api/deadlines"):
            return self.send_json(deadlines())
        if p.startswith("/api/bank"):
            return self.send_json({"configured": True, "sandbox": False, "connections": [], "sources": [], "errors": []})
        if p.startswith("/api/important/search"):
            return self.send_json({"items": [], "demo": True})
        if p.startswith("/api/claims/chat"):
            key = parse_qs(urlparse(p).query).get("key", [""])[0]
            with _chat_lock:
                return self.send_json({"messages": list(_chats.get(key, [])), "live": None})
        for prefix, name in FIXTURE_ROUTES:
            if p.startswith(prefix):
                return self.send_json(fixture(name))
        if p.startswith("/api/otp"):
            return self.send_json(otp())
        if p.startswith("/api/important"):
            return self.send_json(important())
        if p.startswith("/api/calendar"):
            return self.send_json(calendar())
        if p.startswith("/api/monitors"):
            return self.send_json(monitors())
        if p.startswith("/api/isa"):
            return self.send_json(isa())
        if p.startswith("/api/jobs"):
            return self.send_json(jobs())
        return self.send_json({"error": "unknown endpoint"}, 404)

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0) or 0)
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            body = {}
        p = self.path
        if p.startswith("/api/claims/chat/clear"):
            with _chat_lock:
                _chats.pop(str(body.get("key", "")), None)
            return self.send_json({"ok": True})
        if p.startswith("/api/claims/chat"):
            with _chat_lock:
                _chats.setdefault(str(body.get("key", "")), []).extend(
                    [{"role": "user", "text": str(body.get("message", ""))[:2000]}, {"role": "assistant", "text": DEMO_CHAT}])
            return self.send_json({"ok": True})
        if p.startswith("/api/purchases/note"):
            return self.send_json({"ok": True, "text": str(body.get("text", "")).strip(), "at": iso(now())})
        if p.startswith("/api/isa/holdings"):
            return self.send_json({"ok": True, "isa": isa()})
        if p.startswith("/api/"):
            return self.send_json({"ok": True})
        self.send_error(404)

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def log_message(self, fmt, *args):
        pass


if __name__ == "__main__":
    server = ThreadingHTTPServer((HOST, PORT), partial(Handler, directory=str(APP_DIR)))
    print(f"Command Centre DEMO running at http://{HOST}:{PORT}/  (fake data, Ctrl+C to stop)")
    if "--open" in sys.argv:
        import webbrowser
        webbrowser.open(f"http://{HOST}:{PORT}/")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
