"""Command Centre - local dashboard server.

Serves the app from ./app at http://127.0.0.1:8765
    /api/health   server is up
    /api/fba      SellerFuse profit figures (cached, refreshed every 15 minutes; Invenno until 10 Nov 2026)
    /api/fba/range?from=YYYY-MM-DD&to=YYYY-MM-DD   live figures for any date range
    /api/amzops   Amazon inbound shipments + claim finder (every 30 minutes, reports every 6 hours)
    /api/amz      live Amazon UK sales, today's orders and FBA stock from SP-API (every 5 minutes, stock every 15)
    /api/isa      Vanguard ISA valued at live prices (refreshed every 10 minutes)
    POST /api/isa/holdings   save edited units / average cost / cash
    /api/monitors deal monitor status + leads from oa-bot logs (every 2 minutes)
    POST /api/monitors/start?id=argos   relaunch a stopped monitor via its Startup shortcut
    /api/otp      delivery codes (Amazon/DPD OTPs) -> dashboard + your Discord webhook (every 90 seconds)
    /api/keepa    Keepa price alerts (keepa_alerts.py, 0 tokens): new notifications -> Windows popup + your Discord + a banner
                  (every 10 minutes); POST /api/keepa/dismiss {id} or {all}, /api/keepa/test (a made-up alert)
    /api/important important emails from Gmail (IMAP, read-only, every 10 minutes); pinned emails always on top
    /api/important/search?q=   read-only sender / subject search of every inbox; POST /api/important/pin, /api/important/unpin
    /api/calendar Google Calendar via secret iCal addresses (every 10 minutes)
    /api/jobs     job scraper matches + application tracker (refreshed every 15 minutes)
    /api/reclaim  ReclaimHQ claims, deadlines and leaks (refreshed every 30 minutes)
    /api/claims   the Claims dashboard (claims_hub.py): claims found -> filed -> paid, leaks, stock + removals, ReclaimHQ scorecard
                  (every 30 minutes; Amazon reports every 6 hours; case emails from every inbox). POST /api/claims/action,
                  /api/claims/removal, /api/claims/chat (the "Claude" case assistant, claims_ai.py), /api/claims/file (form fill-in)
    /api/vat-invoices   VAT invoice chaser (every 6 hours); /api/vat-invoices/file?path=  serves a saved invoice PDF
    /api/cash     Cash position for the Money page (cash.py): cards owed, bank cash, stock at cost, Amazon's next payout,
                  refunds due, net position, cash per product, true profit. PC only (never pushed to the web copy).
                  POST /api/cash/typed {metro} or {amex: {statement, due}}: what you type in
    /api/purchases also carries "s2sGap": Send to S2S sheet rows not in the Source2Store portal yet (s2s_gap.py)
    (no endpoint) autolist_worker: every new Send to S2S row -> Amazon FBA offer + Source2Store parcel (autolist.py, 15 min),
                  then cancelled orders off the portal and Seller Central (cancel_cleanup.py)
    /api/nag      Must-action list (nag.py): deadlines + emails waiting on you, shown big on every page until Done
                  (every 10 minutes; popups at 9am, 1pm, 6pm, 9pm). POST /api/nag/done {keys, why}, /api/nag/snooze, /api/nag/undo
    /api/stake    Money at stake for Home (stake.py): every open item with money attached, largest first. PC only.
                  POST /api/stake/done {key, amount, done}, /api/stake/cleared, /api/stake/add {title, amount, action}
"""
import json
from datetime import datetime
import mimetypes
import sys
import threading
import time
import traceback
import webbrowser
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import sellerfuse
import spapi
import amz_ops
import reclaim
import claims_hub
import claims_ai
import jobs
import isa
import monitors
import calendar_feed
import important
import otp_watch
import purchases
import bank
import deadlines
import urgent
import restock
import vat_invoices
import keepa_alerts
import nag

mimetypes.add_type("application/manifest+json", ".webmanifest")

HOST, PORT = "127.0.0.1", 8765
ROOT = Path(__file__).parent
APP_DIR = ROOT / "app"
FBA_REFRESH_SECONDS = 15 * 60
RECLAIM_REFRESH_SECONDS = 30 * 60

class StampedCache(dict):
    """Remembers when each data source last finished a check (for the dashboard's system HUD)."""
    checked = {}

    def __setitem__(self, key, value):
        StampedCache.checked[key] = time.strftime("%Y-%m-%dT%H:%M:%S")
        super().__setitem__(key, value)


STARTED = time.strftime("%Y-%m-%dT%H:%M:%S")
def _last(name):
    try:
        return json.loads((ROOT / name).read_text(encoding="utf-8"))
    except Exception:
        return None


cache = StampedCache({"fba": {"configured": None, "loading": True}, "reclaim": {"configured": None, "loading": True},
         "claims": {"configured": None, "loading": True},
         "jobs": {"configured": None, "loading": True},
         "isa": {"configured": None, "loading": True},
         "monitors": {"configured": None, "loading": True},
         "calendar": {"configured": None, "loading": True},
         "important": _last("important_last.json") or {"configured": None, "loading": True},
         "otp": {"configured": None, "loading": True},
         "keepa": keepa_alerts.view(),
         # after a restart show the last saved orders straight away (the first rebuild takes ~6 minutes)
         "amzops": dict(_last("amzops_last.json") or {"configured": None, "loading": True}, refreshing=True),
         "amz": dict(_last("amz_last.json") or {"configured": None, "loading": True}, refreshing=True),
         "purchases": dict(_last("purchases_last.json") or {"configured": None, "loading": True}, refreshing=True)})
cache_lock = threading.Lock()
refresh_now = threading.Event()
refresh_reclaim = threading.Event()
refresh_amz = threading.Event()
refresh_amzops = threading.Event()
refresh_claims = threading.Event()
refresh_jobs = threading.Event()
refresh_isa = threading.Event()
refresh_monitors = threading.Event()
refresh_calendar = threading.Event()
refresh_important = threading.Event()
refresh_otp = threading.Event()
refresh_keepa = threading.Event()
refresh_prep = threading.Event()
refresh_nag = threading.Event()


def log(msg):
    with (ROOT / "server.log").open("a", encoding="utf-8") as f:
        f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}\n")


def fba_worker():
    while True:
        try:
            data = sellerfuse.build_fba()
        except Exception as e:  # keep the dashboard alive whatever Amazon returns
            log("FBA refresh failed:\n" + traceback.format_exc())
            data = {"configured": True, "errors": [f"Refresh failed: {e}"]}
        last = ROOT / "fba_last.json"
        if data.get("sales30"):
            last.write_text(json.dumps(data), encoding="utf-8")
        elif data.get("needsLogin") and last.exists():
            # Login expired: keep showing the last real figures, flagged as stale
            data = {**json.loads(last.read_text(encoding="utf-8")), "needsLogin": True, "stale": True}
        elif data.get("down") and last.exists():
            # SellerFuse down: same, but it isn't a login problem
            data = {**json.loads(last.read_text(encoding="utf-8")), "stale": True, "errors": data.get("errors") or []}
        with cache_lock:
            cache["fba"] = data
        for err in data.get("errors", []):
            log("FBA: " + err)
        refresh_now.wait(FBA_REFRESH_SECONDS)
        refresh_now.clear()


AMZ_REFRESH_SECONDS = 5 * 60


def amz_worker():
    """Amazon SP-API: sales and orders every 5 minutes, stock every 15, 30-day units every 3 hours."""
    state, raw = ROOT / "amz_state.json", None
    try:
        raw = json.loads(state.read_text(encoding="utf-8"))
    except Exception:
        pass
    stock_now = False
    while True:
        try:
            raw = spapi.refresh(raw, stock_now=stock_now)
            if raw.get("configured"):
                state.write_text(json.dumps(raw), encoding="utf-8")
                (ROOT / "amz_last.json").write_text(json.dumps(spapi.public(raw)), encoding="utf-8")
            data = spapi.public(raw)
        except Exception as e:  # keep the dashboard alive whatever Amazon returns
            log("Amazon refresh failed:\n" + traceback.format_exc())
            data = dict(spapi.public(raw or {}), errors=[f"Amazon refresh failed: {e}"])
        with cache_lock:
            cache["amz"] = data
        for err in data.get("errors", []):
            log("Amazon: " + err)
        stock_now = refresh_amz.wait(AMZ_REFRESH_SECONDS)
        refresh_amz.clear()


def amzops_worker():
    """Amazon inbound shipments every 30 minutes plus the claim finder (its reports refresh every 6 hours)."""
    time.sleep(120)  # let the live sales feed go first after a restart
    prev = None
    while True:
        try:
            st = _last("amz_state.json") or {}
            titles = {r["sku"]: r["title"] for r in st.get("stockRaw") or []}
            with cache_lock:
                rc = cache.get("reclaim")
            prev = amz_ops.refresh(prev, titles, rc if isinstance(rc, dict) and rc.get("configured") else None)
            data = amz_ops.public(prev)
            if data.get("configured"):
                (ROOT / "amzops_last.json").write_text(json.dumps(data), encoding="utf-8")
        except Exception as e:  # keep the dashboard alive whatever Amazon returns
            log("Amazon shipments/claims failed:\n" + traceback.format_exc())
            data = dict(amz_ops.public(prev or {}), errors=[f"Amazon shipments/claims failed: {e}"])
        with cache_lock:
            cache["amzops"] = data
        for err in data.get("errors", []):
            log("Amazon ops: " + err)
        refresh_amzops.wait(30 * 60)
        refresh_amzops.clear()


def reclaim_worker():
    while True:
        try:
            data = reclaim.build()
            if data.get("claims") is not None and not data.get("pastDue"):
                (ROOT / "reclaim_last.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
                claims_hub.record_reclaim(data)   # the trial Scorecard keeps everything ReclaimHQ showed
        except Exception as e:
            log("ReclaimHQ refresh failed:\n" + traceback.format_exc())
            with cache_lock:
                old = cache["reclaim"]
            data = dict(old) if old.get("configured") else {"configured": True}
            data["errors"] = [f"ReclaimHQ refresh failed: {e}"]
        with cache_lock:
            cache["reclaim"] = data
        try:   # the Claims Scorecard shows ReclaimHQ's side straight away
            _claims_rebuild()
        except Exception:
            log("Claims rebuild after ReclaimHQ failed:" + chr(10) + traceback.format_exc())
        refresh_reclaim.wait(RECLAIM_REFRESH_SECONDS)
        refresh_reclaim.clear()


refresh_purchases = threading.Event()


def _claims_rebuild():
    """Quick rebuild from the saved reports (under a second): after the user ticks, files or marks something."""
    with cache_lock:
        rc = cache.get("reclaim")
    data = claims_hub.build(rc if isinstance(rc, dict) else None)
    with cache_lock:
        cache["claims"] = data
    return data


def claims_worker():
    """Claims dashboard: Amazon's removal / ledger / reimbursement reports every 6 hours, case emails every 30 minutes."""
    try:
        _claims_rebuild()   # straight away from the saved files
    except Exception:
        log("Claims dashboard first build failed:" + chr(10) + traceback.format_exc())
    time.sleep(180)          # let the live sales feed and shipments go first after a restart
    while True:
        errs = []
        try:
            claims_hub.refresh_reports()
        except Exception as e:
            errs.append(f"Amazon reports: {e}")
            log("Claims reports failed:" + chr(10) + traceback.format_exc())
        try:
            claims_hub.scan_mail()
        except Exception as e:
            errs.append(f"Case emails: {e}")
            log("Claims case emails failed:" + chr(10) + traceback.format_exc())
        try:
            data = _claims_rebuild()
            if errs:
                with cache_lock:
                    cache["claims"] = dict(data, errors=(data.get("errors") or []) + errs)
        except Exception:
            log("Claims dashboard build failed:" + chr(10) + traceback.format_exc())
        refresh_claims.wait(30 * 60)
        refresh_claims.clear()


refresh_bank = threading.Event()
refresh_deadlines = threading.Event()
refresh_restock = threading.Event()
refresh_vat = threading.Event()


def vat_worker():
    time.sleep(480)  # after the other mail workers have had their turn
    while True:
        try:
            s = vat_invoices.run()
            for e in s.get("errors", []):
                log("VAT invoices: " + e)
        except Exception:
            log("VAT invoice check failed:" + chr(10) + traceback.format_exc())
        refresh_vat.wait(6 * 3600)
        refresh_vat.clear()


def restock_worker():
    time.sleep(420)  # after the other startup work
    while True:
        try:
            moved = restock.run().get("moved") or {}
            if moved.get("backInLeads") or moved.get("backToOos"):
                log(f"Restock: {len(moved.get('backInLeads') or [])} back in Profit leads, {len(moved.get('backToOos') or [])} back to OOS")
                refresh_monitors.set()   # show the moves on the dashboard now, not at the next 2-minute rebuild
        except Exception:
            log("Restock check failed:" + chr(10) + traceback.format_exc())
        refresh_restock.wait(3600)   # hourly since 15 Nov 2026 (was 2 hours): restocked leads go back in Profit leads sooner
        refresh_restock.clear()


def taxcode_worker():
    """Listings on the wrong VAT code (food 22 Oct, non-food 26 Oct 2026): flagged on the FBA page with a Fix button, never changed by itself."""
    import taxcodes
    time.sleep(600)
    while True:
        try:
            taxcodes.build()
        except Exception:
            log("Tax-code check failed:" + chr(10) + traceback.format_exc())
        time.sleep(12 * 3600)


def deadlines_worker():
    time.sleep(300)  # let the other mail workers go first after a restart
    while True:
        try:
            if deadlines._load().get("enabled"):   # switched on after the v6 sheet script is deployed and tested
                errs = (deadlines.run().get("lastResult") or {}).get("errors") or []
                with cache_lock:   # the HUD turns red when it can't read emails (e.g. the Claude CLI is signed out)
                    cache["deadlines"] = {"configured": True, "errors": errs}
                for e in errs:
                    log("Deadlines: " + e)
        except Exception:
            log("Deadlines -> calendar failed:" + chr(10) + traceback.format_exc())
        refresh_deadlines.wait(30 * 60)
        refresh_deadlines.clear()
def stock_report_worker():
    time.sleep(240)  # after the FBA worker has read SellerFuse (the stock report uses its monthly figures)
    while True:
        ok = True
        try:   # month-by-month stock report for the Money page (22 Oct 2026), same stock figures as Cash position (30 Oct 2026)
            import stock_report
            import cash
            with cache_lock:
                fba = cache.get("fba")
                cards = list(cache["purchases"].get("cards") or [])
            tot = cash.stock(cards, _last("amz_state.json"))["totals"]
            stock_report.build(fba if (fba or {}).get("inventory") else json.loads((ROOT / "fba_last.json").read_text(encoding="utf-8")),
                               pipeline_cost=tot["inbound"] + tot["prep"] + tot["transit"], at_amazon=tot["amazon"])
        except Exception:
            ok = False
            log("Stock report failed:" + chr(10) + traceback.format_exc())
        time.sleep(6 * 3600 if ok else 30 * 60)   # failed: try again in 30 minutes


def prep_worker():
    """Prep page: Source2Store open parcels (saved login, every 3 h) vs Purchases, plus email evidence for problem orders."""
    import prep
    import source2store
    time.sleep(90)   # let the purchases cache load first
    try:   # show the last portal read straight away; the live read takes about a minute
        with cache_lock:
            cards = list(cache["purchases"].get("cards") or [])
        last = source2store.last()
        if last:
            with cache_lock:
                cache["prep"] = dict(prep.build(cards, last), configured=True, refreshing=True)
    except Exception:
        log("Prep quick build failed:" + chr(10) + traceback.format_exc())
    while True:
        needs_login, err = False, None
        try:
            s2s = source2store.fetch()
        except source2store.NeedsLogin:
            needs_login, s2s = True, source2store.last()
        except Exception as e:
            err, s2s = str(e)[:200], source2store.last()
            log("Source2Store read failed:" + chr(10) + traceback.format_exc())
        try:
            with cache_lock:
                cards = list(cache["purchases"].get("cards") or [])
            res = prep.build(cards, s2s)
            todo = prep.orders_to_check(res, prep.load_email_cache())
            if todo:
                email_cache, errs = prep.refresh_emails(todo)
                res = prep.build(cards, s2s, email_cache)
                res["emailErrors"] = errs
            res.update({"needsLogin": needs_login, "error": err, "configured": bool(s2s)})
            with cache_lock:
                cache["prep"] = res
        except Exception:
            log("Prep check failed:" + chr(10) + traceback.format_exc())
        refresh_prep.wait(3 * 3600)
        refresh_prep.clear()


def cash_worker():
    """Cash position inputs: Capital on Tap emails (6 h), Amazon payouts (30 min), Amazon storage fees (12 h)."""
    import cash
    time.sleep(200)   # after the mail and Amazon workers have had their first turn
    while True:
        try:
            for e in cash.refresh().get("errors") or []:
                log("Cash position: " + e)
        except Exception:
            log("Cash position refresh failed:" + chr(10) + traceback.format_exc())
        cash_view.clear()
        time.sleep(30 * 60)


cash_view = {}   # kept apart from cache: /api/health and the web sync never see money figures


def _cash_view(max_age=60):
    """Cash position + Money at stake, rebuilt from the caches at most once a minute (they share the refunds)."""
    import cash
    import stake
    v = cash_view.get("v")
    if v and time.time() - v["t"] < max_age:
        return v
    with cache_lock:
        cards = list(cache["purchases"].get("cards") or [])
        claims = list((cache.get("claims") or {}).get("claims") or [])
    c = cash.build(cards, amz_state=_last("amz_state.json"))
    st = stake.build(cards, claims, vat_invoices.summary(), c, purchases.load_history())
    c["stakeTotal"] = st["total"]
    v = {"t": time.time(), "cash": c, "stake": st}
    cash_view["v"] = v
    return v


def bank_worker():
    while True:
        try:
            if bank._cfg()["ok"] and bank._load()["connections"]:
                data = bank.sync()
                for e in data.get("errors", []):
                    log("Bank: " + e)
        except Exception:
            log("Bank sync failed:" + chr(10) + traceback.format_exc())
        refresh_bank.wait(6 * 3600)
        refresh_bank.clear()


def purchases_worker():
    time.sleep(90)  # let the FBA worker go first after a restart
    while True:
        try:
            data = purchases.build()
            if data.get("posted"):
                log(f"Purchases: posted {data['posted']} alert(s) to Discord")
        except Exception as e:
            log("Purchases refresh failed:" + chr(10) + traceback.format_exc())
            with cache_lock:
                old = cache["purchases"]
            data = dict(old) if old.get("cards") else {"configured": True, "cards": [], "summary": {}}
            data["errors"] = [f"Purchases refresh failed: {e}"]
        with cache_lock:
            cache["purchases"] = data
        if data.get("cards"):
            try:
                (ROOT / "purchases_last.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            except Exception:
                pass
        refresh_purchases.wait(20 * 60)
        refresh_purchases.clear()


def chase_worker():
    """Replies to chases sent from the Purchases page (read-only inbox search every 30 min)."""
    import chase
    time.sleep(120)
    while True:
        try:
            if chase.load() and chase.watch():
                log("Chase: a shop replied to a chase")
        except Exception:
            log("Chase reply check failed:" + chr(10) + traceback.format_exc())
        time.sleep(30 * 60)


def otp_worker():
    while True:
        try:
            data = otp_watch.build()
            for code in data.get("postedNow", []):
                log(f"OTP posted to Discord ({len(code)} digits)")
        except Exception as e:
            log("OTP check failed:" + chr(10) + traceback.format_exc())
            with cache_lock:
                old = cache["otp"]
            data = dict(old) if old.get("configured") else {"configured": True, "codes": []}
            data["errors"] = [f"Delivery code check failed: {e}"]
        with cache_lock:
            cache["otp"] = data
        refresh_otp.wait(90)
        refresh_otp.clear()


def keepa_worker():
    """Keepa price alerts: notification + tracking list calls only (0 tokens), so polling often costs nothing."""
    time.sleep(20)
    while True:
        try:
            new = keepa_alerts.poll()
            for a in new:
                log(f"Keepa alert: {a['name']} {a['priceText']} on amazon.{a['tld']} (popup {a['toast']}, Discord {a['discord']})")
            # a price alert on a lead marked out of stock: re-check it now so it goes back in Profit leads straight away
            asins = {a["asin"] for a in new if not a.get("test")}
            if asins and any(st.get("status") == "oos" and (st.get("lead") or {}).get("asin") in asins
                             for st in monitors.load_statuses().values()):
                log("Keepa alert on an OOS lead: restock check now")
                refresh_restock.set()
        except Exception:
            log("Keepa alert check failed:" + chr(10) + traceback.format_exc())
        data = keepa_alerts.view()
        for e in data.get("errors", []):
            log("Keepa: " + e)
        with cache_lock:
            cache["keepa"] = data
        refresh_keepa.wait(keepa_alerts.POLL_MINUTES * 60)
        refresh_keepa.clear()


def important_worker():
    while True:
        try:
            data = important.build()
        except Exception as e:
            log("Important refresh failed:" + chr(10) + traceback.format_exc())
            data = {"configured": True, "errors": [f"Email check failed: {e}"], "items": []}
        with cache_lock:
            cache["important"] = data
        if data.get("items"):   # shown instantly after a restart while the next scan runs
            try:
                (ROOT / "important_last.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            except Exception:
                pass
        try:
            for t in urgent.check(important_data=data, deadline_events=list(deadlines._load().get("events", {}).values())):
                log("Urgent alert: " + t)
        except Exception:
            log("Urgent alert failed:" + chr(10) + traceback.format_exc())
        refresh_important.wait(10 * 60)
        refresh_important.clear()


def nag_worker():
    """Must-action list (nag.py, user 8 Nov 2026): rebuilt every 10 minutes; popups at 9am, 1pm, 6pm and 9pm."""
    time.sleep(120)   # the Important and calendar caches fill first
    while True:
        try:
            with cache_lock:
                imp, cal = cache.get("important"), cache.get("calendar")
            if not (imp or {}).get("items"):
                imp = _last("important_last.json") or imp
            try:   # Send to S2S -> Source2Store watch (s2s_gap.py, 10 Nov 2026): fresh sheet rows, one Discord post per gap
                import s2s_gap
                gap = s2s_gap.run()
                with cache_lock:
                    cache["s2sGap"] = gap
            except Exception:
                log("Send to S2S -> Source2Store check failed:" + chr(10) + traceback.format_exc())
            nag.build(imp, cal)
            errs = nag.view().get("errors") or []
            with cache_lock:
                cache["nag"] = {"configured": True, "errors": errs}
            nag.alerts()
        except Exception:
            log("Must-action list failed:" + chr(10) + traceback.format_exc())
        refresh_nag.wait(10 * 60)
        refresh_nag.clear()


def autolist_worker():
    """Send to S2S -> Amazon FBA offer + Source2Store parcel for every new row, what Invenno did until 10 Nov 2026
    (autolist.py). Every 15 minutes while autolist_state.json has "live": true."""
    import autolist
    time.sleep(180)   # after the nag worker's first sheet read
    while True:
        try:
            for line in autolist.run().get("log") or []:
                log("Autolist: " + line)
        except Exception:
            log("Autolist failed:" + chr(10) + traceback.format_exc())
        try:   # cancelled stock orders: off the S2S portal and out of Seller Central (user, 17 Nov 2026)
            import cancel_cleanup
            if autolist.load_state().get("live"):
                for line in cancel_cleanup.run().get("log") or []:
                    log("Cancel clean-up: " + line)
        except Exception:
            log("Cancel clean-up failed:" + chr(10) + traceback.format_exc())
        time.sleep(autolist.EVERY_MIN * 60)


def calendar_worker():
    while True:
        try:
            data = calendar_feed.build()
        except Exception as e:
            log("Calendar refresh failed:" + chr(10) + traceback.format_exc())
            data = {"configured": True, "errors": [f"Calendar refresh failed: {e}"], "events": []}
        with cache_lock:
            cache["calendar"] = data
        refresh_calendar.wait(10 * 60)
        refresh_calendar.clear()


# Bought / Declined / OOS marks from the last 10 minutes, laid over the cached leads. The rebuild takes a few
# seconds and the web copy reads /api/monitors as soon as its job is done, so without this a lead you'd just
# marked came back (27 Oct 2026).
recent_marks = {}


def overlay_marks(data):
    now = time.time()
    for k in [k for k, m in recent_marks.items() if now - m["t"] > 600]:
        del recent_marks[k]
    if not recent_marks or "leads" not in data:
        return data
    leads, seen = [], set()
    for l in data["leads"]:
        m = recent_marks.get(l.get("key"))
        if m:
            seen.add(l["key"])
            l = {k: v for k, v in l.items() if k not in ("status", "statusAt")}
            if m["status"] in monitors.STATUSES:
                l.update(status=m["status"], statusAt=m["at"])
        leads.append(l)
    for k, m in recent_marks.items():
        if k not in seen and m["status"] in monitors.STATUSES and m["lead"]:
            leads.append(dict(m["lead"], key=k, status=m["status"], statusAt=m["at"]))
    return dict(data, leads=leads)


def monitors_worker():
    while True:
        try:
            data = monitors.build()
        except Exception as e:
            log("Monitors refresh failed:" + chr(10) + traceback.format_exc())
            data = {"configured": True, "errors": [f"Monitor read failed: {e}"], "monitors": [], "leads": []}
        with cache_lock:
            cache["monitors"] = data
        refresh_monitors.wait(2 * 60)
        refresh_monitors.clear()


def isa_worker():
    while True:
        try:
            data = isa.build()
        except Exception as e:
            log("ISA refresh failed:" + chr(10) + traceback.format_exc())
            with cache_lock:
                old = cache["isa"]
            data = dict(old) if old.get("configured") else {"configured": True}
            data["errors"] = [f"ISA price refresh failed: {e}"]
        with cache_lock:
            cache["isa"] = data
        refresh_isa.wait(10 * 60)
        refresh_isa.clear()


def jobs_worker():
    while True:
        try:
            data = jobs.build()
        except Exception as e:
            log("Jobs refresh failed:\n" + traceback.format_exc())
            with cache_lock:
                old = cache["jobs"]
            data = dict(old) if old.get("configured") else {"configured": True}
            data["errors"] = [f"Job dashboard refresh failed: {e}"]
        with cache_lock:
            cache["jobs"] = data
        refresh_jobs.wait(15 * 60)
        refresh_jobs.clear()


class Handler(SimpleHTTPRequestHandler):
    def send_json(self, obj):
        body = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/api/health":
            with cache_lock:
                errs = {k: bool(v.get("errors") or v.get("needsLogin")) for k, v in cache.items() if isinstance(v, dict)}
            return self.send_json({"status": "ok", "started": STARTED, "checked": StampedCache.checked, "errors": errs})
        if self.path.startswith("/api/isa/holdings"):
            return self.send_json(isa.load_holdings())
        if self.path.startswith("/api/bank/connect"):
            host = self.headers.get("Host", "127.0.0.1:8765")
            base = "http://localhost:8765" if host.startswith(("127.0.0.1", "localhost")) else "https://" + host.split(":")[0]
            self.send_response(302)
            self.send_header("Location", bank.connect_url(base + "/api/bank/callback"))
            self.end_headers()
            return
        if self.path.startswith("/api/bank/callback"):
            from urllib.parse import parse_qs, urlparse
            q = parse_qs(urlparse(self.path).query)
            if "error" in q:
                msg = "Bank connection cancelled: " + q["error"][0]
            else:
                try:
                    conn = bank.callback(q["code"][0], q.get("state", [""])[0])
                    msg = "Connected " + conn["provider"]
                    refresh_bank.set()
                except Exception as e:
                    log("Bank callback failed:" + chr(10) + traceback.format_exc())
                    msg = "Bank connection failed: " + str(e)
            from urllib.parse import quote
            self.send_response(302)
            self.send_header("Location", "/#money?msg=" + quote(msg))
            self.end_headers()
            return
        if self.path.startswith("/api/vat-invoices/file"):
            from urllib.parse import parse_qs, urlparse
            p = vat_invoices.invoice_file((parse_qs(urlparse(self.path).query).get("path") or [""])[0])
            if not p:
                return self.send_error(404)
            data = p.read_bytes()
            from urllib.parse import quote
            self.send_response(200)
            self.send_header("Content-Type", "application/pdf")
            self.send_header("Content-Disposition", "inline; filename*=UTF-8''" + quote(p.name))
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if self.path.startswith("/api/vat-invoices"):
            if "refresh=1" in self.path:
                refresh_vat.set()
            return self.send_json(vat_invoices.summary())
        if self.path.startswith("/api/nag"):
            if "refresh=1" in self.path:
                refresh_nag.set()
            return self.send_json(nag.view())
        if self.path.startswith("/api/deadlines"):
            if "refresh=1" in self.path:
                refresh_deadlines.set()
            return self.send_json(deadlines.summary())
        if self.path.startswith("/api/cash"):
            try:
                return self.send_json(_cash_view(0 if "refresh=1" in self.path else 60)["cash"])
            except Exception as e:
                log("Cash position failed:" + chr(10) + traceback.format_exc())
                return self.send_json({"error": str(e)[:300]})
        if self.path.startswith("/api/stake"):
            try:
                return self.send_json(_cash_view(0 if "refresh=1" in self.path else 60)["stake"])
            except Exception as e:
                log("Money at stake failed:" + chr(10) + traceback.format_exc())
                return self.send_json({"error": str(e)[:300]})
        if self.path.startswith("/api/taxcodes"):
            import taxcodes
            return self.send_json(taxcodes.last())
        if self.path.startswith("/api/money"):
            import copy
            import ledger
            with cache_lock:
                cards = copy.deepcopy(cache["purchases"].get("cards") or [])
            txns, files = bank.ledger_transactions()
            L = ledger.build({"transactions": txns}, cards)
            live = bank.cached()
            import stock_report
            L.update({"files": files, "sandbox": live.get("sandbox"), "connections": live.get("connections") or [],
                      "testSources": len(live.get("sources") or []) if live.get("sandbox") else 0,
                      "stockReport": stock_report.last()})
            return self.send_json(L)
        if self.path.startswith("/api/bank"):
            if "refresh=1" in self.path:
                refresh_bank.set()
            return self.send_json(bank.cached())
        if self.path.startswith("/api/purchases/older"):   # orders that left the 30-day view: kept for good (25 Oct 2026)
            with cache_lock:
                live = [c["id"] for c in cache["purchases"].get("cards") or []]
            rows = purchases.history_cards(live)
            return self.send_json({"orders": rows, "total": len(rows), "kept": len(purchases.load_history())})
        if self.path.startswith("/api/purchases"):
            if "refresh=1" in self.path:
                refresh_purchases.set()
            if "prep=1" in self.path:   # re-read the Source2Store portal and re-check the order emails (about a minute)
                refresh_prep.set()
            with cache_lock:
                data = cache["purchases"]
                try:   # the Prep check lives on this page: re-apply it with the latest portal read and email cache (fast)
                    import prep
                    import source2store
                    s2s = source2store.last()
                    if s2s and data.get("cards"):
                        res = prep.build(data["cards"], s2s)
                        worker = cache.get("prep") or {}
                        data["prep"] = dict(prep.summary(res, prep.apply(data["cards"], res)),
                                            **{k: worker.get(k) for k in ("needsLogin", "error", "emailErrors", "refreshing")})
                except Exception:
                    log("Prep re-apply failed:" + chr(10) + traceback.format_exc())
                try:   # Send to S2S -> Source2Store watch: purchases on the Send to S2S sheet missing from the portal
                    import s2s_gap
                    data["s2sGap"] = dict(s2s_gap.check(), errors=(cache.get("s2sGap") or {}).get("errors") or [])
                except Exception:
                    log("Send to S2S -> Source2Store check failed:" + chr(10) + traceback.format_exc())
                try:
                    purchases.apply_done(data.get("cards") or [])   # the user's "Done" ticks
                    import chase
                    chase.apply(data.get("cards") or [])            # chases sent from this page, replies, "chase again"
                    import tracker
                    tracker.annotate(data.get("cards") or [])       # the list's journey dots and ticks
                except Exception:
                    log("Done ticks / chases failed:" + chr(10) + traceback.format_exc())
                return self.send_json(data)
        if self.path.startswith("/api/otp"):
            if "refresh=1" in self.path:
                refresh_otp.set()
            with cache_lock:
                return self.send_json(cache["otp"])
        if self.path.startswith("/api/keepa"):
            if "refresh=1" in self.path:
                refresh_keepa.set()
            return self.send_json(keepa_alerts.view())   # read fresh so a dismiss or a test shows straight away
        if self.path.startswith("/api/important/search"):   # "Pin an older email": read-only search of every inbox
            from urllib.parse import parse_qs, urlparse
            q = (parse_qs(urlparse(self.path).query).get("q") or [""])[0]
            try:
                return self.send_json(important.search(q[:120]))
            except Exception as e:
                log("Important search failed:" + chr(10) + traceback.format_exc())
                return self.send_json({"results": [], "errors": [str(e)[:300]]})
        if self.path.startswith("/api/important"):
            if "refresh=1" in self.path:
                refresh_important.set()
            with cache_lock:
                data = cache["important"]
            if not data.get("items"):   # scan still running: show the last saved results instead of an empty page
                data = _last("important_last.json") or data
            # pins go on last so Done never hides them, and a pin or unpin shows straight away
            return self.send_json(important.with_pins(urgent.apply_done(data)) if data.get("configured") else data)
        if self.path.startswith("/api/calendar"):
            if "refresh=1" in self.path:
                refresh_calendar.set()
            with cache_lock:
                return self.send_json(cache["calendar"])
        if self.path.startswith("/api/monitors"):
            if "refresh=1" in self.path:
                refresh_monitors.set()
            with cache_lock:
                data = overlay_marks(dict(cache["monitors"]))
            items = restock.summary().get("items", {})
            if items and data.get("leads"):   # Bought/OOS leads carry their latest restock check
                data["leads"] = [dict(l, restock=items[l["key"]]) if l.get("key") in items else l for l in data["leads"]]
            return self.send_json(data)
        if self.path.startswith("/api/isa"):
            if "refresh=1" in self.path:
                refresh_isa.set()
            with cache_lock:
                return self.send_json(cache["isa"])
        if self.path.startswith("/api/jobs"):
            if "refresh=1" in self.path:
                refresh_jobs.set()
            with cache_lock:
                return self.send_json(cache["jobs"])
        if self.path.startswith("/api/claims"):
            from urllib.parse import parse_qs, urlparse
            q = {k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()}
            with cache_lock:
                data = cache["claims"]
            if self.path.startswith("/api/claims/chat"):
                return self.send_json(claims_ai.history(q.get("key", "")))
            if self.path.startswith("/api/claims/evidence"):
                c = next((x for x in data.get("claims") or [] if x["key"] == q.get("key")), None)
                if not c:
                    return self.send_json({"ok": False, "error": "claim not found"})
                rows, emails = claims_hub.evidence(c)
                return self.send_json({"ok": True, "rows": rows, "emails": emails})
            if "refresh=1" in self.path:
                refresh_claims.set()
            return self.send_json(dict(data, assistantBusy={k: v.get("kind") for k, v in claims_ai.live.items() if isinstance(v, dict) and v.get("busy")},
                                       costsRun={"busy": "_costs" in claims_ai.live, "steps": (claims_ai.live.get("_costs") or {}).get("steps", [])[-6:],
                                                 "last": claims_ai.live.get("_costs_last")}))
        if self.path.startswith("/api/reclaim"):
            if "refresh=1" in self.path:
                refresh_reclaim.set()
            with cache_lock:
                return self.send_json(cache["reclaim"])
        if self.path.startswith("/api/fba/range"):
            from urllib.parse import parse_qs, urlparse
            from datetime import date
            qs = parse_qs(urlparse(self.path).query)
            try:
                frm, to = date.fromisoformat(qs["from"][0]), date.fromisoformat(qs["to"][0])
                return self.send_json(sellerfuse.range_data(frm, to))
            except sellerfuse.NeedsLogin:
                return self.send_json({"error": "SellerFuse login expired. Double-click connect-sellerfuse.bat to log in again.", "needsLogin": True})
            except Exception as e:
                log("Range query failed:\n" + traceback.format_exc())
                return self.send_json({"error": f"Couldn't load that range: {e}"})
        if self.path.startswith("/api/amzops"):
            if "refresh=1" in self.path:
                refresh_amzops.set()
            with cache_lock:
                return self.send_json(cache["amzops"])
        if self.path.startswith("/api/amz"):
            if "refresh=1" in self.path:
                refresh_amz.set()
            with cache_lock:
                return self.send_json(cache["amz"])
        if self.path.startswith("/api/fba"):
            if "refresh=1" in self.path:
                refresh_now.set()
            with cache_lock:
                return self.send_json(cache["fba"])
        super().do_GET()

    def do_POST(self):
        if self.path.startswith("/api/claims/"):   # Claims dashboard actions
            try:
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
                if self.path.startswith("/api/claims/action"):
                    claims_hub.claim_action(str(body["key"]), body["action"], body.get("value"))
                elif self.path.startswith("/api/claims/removal"):
                    claims_hub.tick_removal(str(body["orderId"]), bool(body.get("arrived")), body.get("counts"), body.get("note"))
                elif self.path.startswith("/api/claims/costs/"):   # sourcing cost: confirm, "I pressed Save", read, update
                    with cache_lock:
                        data = cache["claims"]
                    c = next((x for x in data.get("claims") or [] if x["key"] == body.get("key")), None)
                    if self.path.startswith("/api/claims/costs/read"):
                        fns = [x["fnsku"] for x in data.get("claims") or [] if x.get("fnsku") and x["stage"] in ("found", "filed", "refused")
                               and x["type"] in claims_hub.COST_TYPES | {"Underpaid"}] if not c else [c["fnsku"]]
                        claims_ai.read_costs(fns)
                        return self.send_json({"ok": True, "fnskus": len(set(fns))})
                    if not c or not c.get("fnsku"):
                        return self.send_json({"ok": False, "error": "claim or FNSKU not found"})
                    if self.path.startswith("/api/claims/costs/confirm"):
                        cost = round(float(body["cost"]), 2)
                        if not 0 < cost < 2000:
                            return self.send_json({"ok": False, "error": "enter the unit cost ex VAT (Amazon's maximum is £2,000)"})
                        claims_hub.cost_set(c["fnsku"], userCost=cost, confirmedAt=datetime.now().strftime("%Y-%m-%d"))
                    elif self.path.startswith("/api/claims/costs/unconfirm"):
                        claims_hub.cost_set(c["fnsku"], userCost=None, confirmedAt=None)
                    elif self.path.startswith("/api/claims/costs/saved"):   # the user pressed Save in Seller Central
                        row = claims_hub.load_costs().get(c["fnsku"]) or {}
                        claims_hub.cost_set(c["fnsku"], amazonCost=row.get("userCost"), source="Seller submitted (by you on the page)",
                                            sentAt=datetime.now().strftime("%Y-%m-%d"), proofNeeded=False)
                    elif self.path.startswith("/api/claims/costs/update"):
                        claims_ai.update_cost(c["key"], data)
                        log(f"Claims: sourcing cost update started for {c['fnsku']}")
                        return self.send_json({"ok": True})
                    else:
                        return self.send_error(404)
                elif self.path.startswith("/api/claims/chat/clear"):
                    claims_ai.clear(str(body["key"]))
                    return self.send_json({"ok": True})
                elif self.path.startswith("/api/claims/chat"):
                    with cache_lock:
                        data = cache["claims"]
                    claims_ai.ask(str(body["key"]), str(body.get("message") or "")[:6000], data)
                    return self.send_json({"ok": True})
                elif self.path.startswith("/api/claims/file"):
                    with cache_lock:
                        data = cache["claims"]
                    claims_ai.file_claim(str(body["key"]), data)
                    log(f"Claims: form fill-in started for {body['key']}")
                    return self.send_json({"ok": True})
                else:
                    return self.send_error(404)
                _claims_rebuild()
                return self.send_json({"ok": True})
            except Exception as e:
                log("Claims action failed:" + chr(10) + traceback.format_exc())
                return self.send_json({"ok": False, "error": str(e)[:300]})
        if self.path.startswith("/api/cash/typed"):   # Cash position: the Metro balance or the Amex statement + due date
            try:
                import cash
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
                cash.save_typed(metro=body.get("metro"), amex=body.get("amex"))
                cash_view.clear()
                return self.send_json({"ok": True})
            except Exception as e:
                return self.send_json({"ok": False, "error": "check the amount and date: " + str(e)[:200]})
        if self.path.startswith("/api/stake/"):   # Money at stake: Done ticks, "week cleared", a typed-in item
            try:
                import cash
                import stake
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
                if self.path.startswith("/api/stake/done"):
                    key, on = str(body["key"]), bool(body.get("done", True))
                    stake.set_done(key, float(body.get("amount") or 0), on)
                    if key.startswith(("refund|", "missing|")):   # refunds due on Cash position drop it too
                        cash.mark_refund(key.split("|", 1)[1], on)
                    res = {"ok": True}
                elif self.path.startswith("/api/stake/cleared"):
                    res = {"ok": True, "cleared": stake.set_cleared()}
                elif self.path.startswith("/api/stake/add"):
                    amount = float(body["amount"])
                    if not str(body.get("title") or "").strip() or not 0 < amount < 1_000_000:
                        return self.send_json({"ok": False, "error": "add a name and an amount"})
                    res = {"ok": True, "key": stake.add_manual(str(body["title"]).strip(), amount, str(body.get("action") or ""))}
                else:
                    return self.send_error(404)
                cash_view.clear()
                return self.send_json(res)
            except Exception as e:
                log("Money at stake action failed:" + chr(10) + traceback.format_exc())
                return self.send_json({"ok": False, "error": str(e)[:300]})
        if self.path.startswith("/api/vat-invoices/approve"):
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
            return self.send_json(vat_invoices.set_approval(str(body.get("key", "")), bool(body.get("ok"))))
        if self.path.startswith("/api/keepa/"):
            try:
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
                if self.path.startswith("/api/keepa/dismiss"):
                    keepa_alerts.dismiss(str(body.get("id", "")), everything=bool(body.get("all")))
                elif self.path.startswith("/api/keepa/test"):
                    for a in keepa_alerts.test(body.get("asin")):
                        log(f"Keepa test alert: popup {a['toast']}, Discord {a['discord']}")
                else:
                    return self.send_error(404)
                data = keepa_alerts.view()
                with cache_lock:
                    cache["keepa"] = data
                return self.send_json({"ok": True, "keepa": data})
            except Exception as e:
                log("Keepa action failed:" + chr(10) + traceback.format_exc())
                return self.send_json({"ok": False, "error": str(e)})
        if self.path.startswith("/api/nag/"):   # Must-action list: Done / Not needed / Snooze 2h / Undo
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
            action = self.path.split("/api/nag/", 1)[1].split("?")[0]
            if action not in ("done", "snooze", "undo"):
                return self.send_json({"ok": False, "error": "unknown action"})
            keys = [str(k) for k in (body.get("keys") or [])][:20]
            return self.send_json(nag.mark(keys, action, hours=body.get("hours", 2), why=str(body.get("why") or "done")[:40]))
        if self.path.startswith("/api/important/done"):
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
            if body.get("restore"):
                urgent.restore_done()
            else:
                urgent.mark_done(str(body.get("id", "")), str(body.get("groupKey", "")))
            return self.send_json({"ok": True})
        if self.path.startswith("/api/important/pin") or self.path.startswith("/api/important/unpin"):
            try:
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
                if self.path.startswith("/api/important/unpin"):
                    gone = important.unpin(str(body.get("key", "")))
                    log(f"Important: unpinned {body.get('key')}")
                    return self.send_json({"ok": gone, **({} if gone else {"error": "that pin wasn't found"})})
                override = {"priority": int(body["priority"]) if body.get("priority") in (1, 2, 3, "1", "2", "3") else None,
                            "category": str(body["category"])[:30] if body.get("category") else None,
                            "reason": str(body["reason"])[:60] if body.get("reason") else None}
                with cache_lock:
                    data = cache["important"]
                if not data.get("items"):
                    data = _last("important_last.json") or data
                items = (data.get("items") or []) if data.get("configured") else []
                if body.get("uid"):   # from the search: use the tab's own row when the scan already lists that email
                    it = next((x for x in items if body.get("msgid") and x.get("msgid") == body["msgid"] and not x.get("pinned")), None)
                    key = important.pin(it, **override) if it else important.pin_message(str(body.get("account", "")), body["uid"], str(body.get("msgid") or ""), **override)
                else:                 # a row already on the tab
                    it = next((x for x in items if x.get("id") == str(body.get("id", ""))), None)
                    if not it:
                        return self.send_json({"ok": False, "error": "email not found, refresh the page"})
                    key = it["pinKey"] if it.get("pinKey") in important.load_pins() else important.pin(it, **override)
                log(f"Important: pinned {key}")
                return self.send_json({"ok": True, "key": key})
            except Exception as e:
                log("Important pin failed:" + chr(10) + traceback.format_exc())
                return self.send_json({"ok": False, "error": str(e)[:300]})
        if self.path.startswith("/api/money/answer"):
            try:
                import ledger
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
                items = body.get("answers") or [body]      # one answer, or a batch from "Confirm all guesses"
                if any(it.get("category") not in ledger.CATEGORIES or not it.get("id") for it in items):
                    raise ValueError("unknown category")
                ledger.answer_many(items, body.get("remember", True))
                return self.send_json({"ok": True, "saved": len(items)})
            except Exception as e:
                return self.send_json({"ok": False, "error": str(e)})
        if self.path.startswith("/api/purchases/chase/"):   # draft (preview) or send a chase to the shop
            try:
                import chase
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
                with cache_lock:
                    card = next((c for c in cache["purchases"].get("cards") or [] if c["id"] == body["key"]), None)
                if not card:
                    return self.send_json({"ok": False, "error": "order not found"})
                if self.path.startswith("/api/purchases/chase/draft"):
                    return self.send_json({"ok": True, **chase.draft(card, followup=bool(body.get("followup")))})
                # send: only what the user saw and approved in the preview
                mid = chase.send(card, body.get("to"), body.get("from"), body.get("subject") or "", body.get("body") or "", body.get("threadId"))
                log(f"Chase sent: {card.get('source')} {card.get('order')} -> {body.get('to')} from {body.get('from')}")
                return self.send_json({"ok": True, "msgid": mid, "card": card})
            except Exception as e:
                return self.send_json({"ok": False, "error": str(e)[:300]})
        if self.path.startswith("/api/purchases/done"):   # tick / untick a flagged order as dealt with
            try:
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
                with cache_lock:
                    card = next((c for c in cache["purchases"].get("cards") or [] if c["id"] == body["key"]), None)
                    if not card:
                        return self.send_json({"ok": False, "error": "order not found"})
                    purchases.set_done(card, bool(body.get("done", True)))
                    return self.send_json({"ok": True, "card": card})
            except Exception as e:
                return self.send_json({"ok": False, "error": str(e)})
        if self.path.startswith("/api/taxcodes/fix"):   # the user clicked Fix on a flagged SKU
            try:
                import taxcodes
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
                res = taxcodes.fix(body["sku"])
                log(f"Tax code: {body['sku']} switched to {res.get('target')} ({res.get('submissionId')})")
                return self.send_json({"ok": True, **res})
            except Exception as e:
                return self.send_json({"ok": False, "error": str(e)})
        if self.path.startswith("/api/purchases/note"):
            try:
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
                saved = purchases.set_note(body["key"], body.get("text", ""))
                with cache_lock:
                    for c in cache["purchases"].get("cards") or []:
                        if c["id"] == body["key"]:
                            c["userNote"], c["userNoteAt"] = saved["text"], saved["at"]
                return self.send_json({"ok": True, **saved})
            except Exception as e:
                return self.send_json({"ok": False, "error": str(e)})
        if self.path.startswith("/api/leads/status"):
            try:
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
                res = monitors.set_status(body["key"], body.get("status"), body.get("lead"))
                # OOS click: track it on Keepa at the buy price + 10% (user, 18 Nov 2026); the Keepa worker adds it now
                if body.get("status") == "oos" and keepa_alerts.queue_oos(dict(body.get("lead") or {}, key=body["key"])):
                    refresh_keepa.set()
                with cache_lock:
                    recent_marks[body["key"]] = {"status": body.get("status"), "lead": body.get("lead"),
                                                 "at": datetime.now().isoformat(timespec="minutes"), "t": time.time()}
                refresh_monitors.set()
                return self.send_json(res)
            except Exception as e:
                return self.send_json({"ok": False, "error": str(e)})
        if self.path.startswith("/api/monitors/start"):
            from urllib.parse import parse_qs, urlparse
            mid = (parse_qs(urlparse(self.path).query).get("id") or [""])[0]
            res = monitors.start(mid)
            refresh_monitors.set()
            return self.send_json(res)
        if self.path.startswith("/api/isa/holdings"):
            try:
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
                cfg = isa.load_holdings()
                by_ticker = {h["ticker"]: h for h in cfg["holdings"]}
                for h in body.get("holdings", []):
                    if h.get("ticker") in by_ticker:
                        by_ticker[h["ticker"]]["units"] = float(h["units"])
                        by_ticker[h["ticker"]]["totalCost"] = float(h["totalCost"])
                        by_ticker[h["ticker"]].pop("avgCost", None)
                if "cash" in body:
                    cfg["cash"] = float(body["cash"])
                if body.get("netContributions") is not None:
                    cfg["netContributions"] = float(body["netContributions"])
                cfg["asOf"] = time.strftime("%Y-%m-%d")
                isa.save_holdings(cfg)
                data = isa.build()
                with cache_lock:
                    cache["isa"] = data
                return self.send_json({"ok": True, "isa": data})
            except Exception as e:
                log("Holdings save failed:" + chr(10) + traceback.format_exc())
                return self.send_json({"ok": False, "error": str(e)})
        self.send_error(404)

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def log_message(self, fmt, *args):
        pass


if __name__ == "__main__":
    threading.Thread(target=fba_worker, daemon=True).start()
    threading.Thread(target=amz_worker, daemon=True).start()
    threading.Thread(target=amzops_worker, daemon=True).start()
    threading.Thread(target=reclaim_worker, daemon=True).start()
    threading.Thread(target=claims_worker, daemon=True).start()
    threading.Thread(target=jobs_worker, daemon=True).start()
    threading.Thread(target=isa_worker, daemon=True).start()
    threading.Thread(target=monitors_worker, daemon=True).start()
    threading.Thread(target=calendar_worker, daemon=True).start()
    threading.Thread(target=important_worker, daemon=True).start()
    threading.Thread(target=nag_worker, daemon=True).start()
    threading.Thread(target=autolist_worker, daemon=True).start()
    threading.Thread(target=otp_worker, daemon=True).start()
    threading.Thread(target=keepa_worker, daemon=True).start()
    threading.Thread(target=chase_worker, daemon=True).start()
    threading.Thread(target=purchases_worker, daemon=True).start()
    threading.Thread(target=bank_worker, daemon=True).start()
    threading.Thread(target=cash_worker, daemon=True).start()
    threading.Thread(target=stock_report_worker, daemon=True).start()
    threading.Thread(target=prep_worker, daemon=True).start()
    threading.Thread(target=deadlines_worker, daemon=True).start()
    threading.Thread(target=restock_worker, daemon=True).start()
    threading.Thread(target=vat_worker, daemon=True).start()
    threading.Thread(target=taxcode_worker, daemon=True).start()
    server = ThreadingHTTPServer((HOST, PORT), partial(Handler, directory=str(APP_DIR)))
    url = f"http://{HOST}:{PORT}/"
    print(f"Command Centre running at {url}  (Ctrl+C to stop)")
    if "--no-browser" not in sys.argv:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
