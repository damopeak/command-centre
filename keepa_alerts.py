"""Keepa price alerts (26 Oct 2026): trackings made on the user's Keepa API account only notify the API channel,
so nothing reached the user until this polled it.

Every 10 minutes (keepa_worker in server.py), using no Keepa tokens (never /product):
  * GET /tracking?type=notification since the last check -> each new notification is saved in keepa_alerts.json
    then announced once by a Windows popup plus a post to the user's own Discord (KEEPA_WEBHOOK_URL in .env, else
    URGENT_WEBHOOK_URL)
  * GET /tracking?type=list -> the active trackings (ASIN, note, price limits) for the Deal Monitors page
The dashboard shows each alert as a banner on Home and Deal Monitors until it's dismissed.

Out-of-stock leads (18 Nov 2026, user: "when i click oos, ensure they get added to the keepa tracker, for 10% increase
of their buy price"): queue_oos() keeps the lead; the next poll adds a tracking (1 token) for Amazon or New <= buy + 10%
in £ on UK/DE/FR/IT/ES. An ASIN that's already tracked is left as it is, so a limit set by hand is never replaced.

Test without calling Keepa:  python keepa_alerts.py test [ASIN]   (feeds a made-up notification through the same code path)
"""
import gzip
import json
import re
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

from spapi import load_env

ROOT = Path(__file__).parent
STATE = ROOT / "keepa_alerts.json"
POLL_MINUTES = 10
KEEPA_EPOCH = 21564000        # Keepa time = unix minutes - 21564000
FIRST_LOOKBACK = 3 * 24 * 60  # first run: anything from the last 3 days (none of it has reached the user)
OVERLAP = 30                  # re-ask for the last 30 minutes each time; ids stop repeats
# Alerts for these ASINs post to their own Discord channel: ASIN -> .env name of that channel's webhook (the default if unset)
ASIN_WEBHOOKS = {"B0CGHMPFHY": "DISTILL_WEBHOOK_URL"}   # Kärcher WV 2 Plus N on Amazon.de -> #distill (user, 4 Nov 2026)
_lock = threading.Lock()

# domain id -> (amazon.<tld>, site name, currency symbol)
DOMAINS = {1: ("com", "US", "$"), 2: ("co.uk", "UK", "£"), 3: ("de", "Germany", "€"), 4: ("fr", "France", "€"),
           5: ("co.jp", "Japan", "¥"), 6: ("ca", "Canada", "C$"), 8: ("it", "Italy", "€"), 9: ("es", "Spain", "€"),
           10: ("in", "India", "₹"), 11: ("com.mx", "Mexico", "MX$")}
FLAGS = {1: "🇺🇸", 2: "🇬🇧", 3: "🇩🇪", 4: "🇫🇷", 5: "🇯🇵", 6: "🇨🇦", 8: "🇮🇹", 9: "🇪🇸", 10: "🇮🇳", 11: "🇲🇽"}
PRICE_TYPES = {0: "Amazon", 1: "New (any seller)", 2: "Used", 7: "New FBM", 10: "New FBA", 18: "Buy Box"}
CAUSES = {0: "tracking expired", 1: "at or under your target price", 2: "price changed",
          3: "price changed again after hitting your target", 4: "out of stock", 5: "back in stock",
          6: "at or under your target price again"}


def keepa_now():
    return int(time.time() // 60) - KEEPA_EPOCH


def from_keepa(km):
    try:
        return datetime.fromtimestamp((int(km) + KEEPA_EPOCH) * 60).isoformat(timespec="minutes")
    except Exception:
        return None


def _load():
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except Exception:
        return {"alerts": [], "seen": [], "trackings": []}


def _save(st):
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, indent=1, ensure_ascii=False), encoding="utf-8")
    tmp.replace(STATE)


def _api(key, query, body=None):
    req = urllib.request.Request(f"https://api.keepa.com/tracking?key={key}&{query}",
                                 data=None if body is None else json.dumps(body).encode(),
                                 headers={"Accept-Encoding": "gzip", "User-Agent": "CommandCentre/1.0",
                                          **({} if body is None else {"Content-Type": "application/json"})})
    try:
        b = urllib.request.urlopen(req, timeout=40).read()
    except urllib.error.HTTPError as e:   # never let the URL (it holds the key) into an error message
        body = e.read()
        body = gzip.decompress(body) if body[:2] == b"\x1f\x8b" else body
        raise RuntimeError(f"Keepa HTTP {e.code}: {body.decode('utf-8', 'replace')[:200]}") from None
    b = gzip.decompress(b) if b[:2] == b"\x1f\x8b" else b
    return json.loads(b)


def _money(cents, sym):
    return None if cents is None or cents < 0 else f"{sym}{cents / 100:,.2f}"


def _name(meta, title, asin):
    meta = (meta or "").strip()
    return meta.split(":")[0].strip() if ":" in meta else meta or (title or "")[:60] or asin


# ---------- Trackings (what's being watched) ----------
def _tracking_view(t):
    main = DOMAINS.get(t.get("mainDomainId") or 2, DOMAINS[2])
    groups = {}
    for th in t.get("thresholdValues") or []:
        vals = th.get("thresholdValueCSV") or []
        limit = vals[-1] if vals else th.get("thresholdValue")   # [time, value, time, value...]: the last pair is current
        g = groups.setdefault((limit, bool(th.get("isDrop"))), {"types": [], "domains": []})
        if th.get("csvType") not in g["types"]:
            g["types"].append(th.get("csvType"))
        if th.get("domain") not in g["domains"]:
            g["domains"].append(th.get("domain"))
    rules = []
    for (limit, drop), g in groups.items():
        # the limits were set in the main currency (desiredPricesInMainCurrency): Keepa converts them for the EU sites
        rules.append({"limit": _money(limit, main[2]), "drop": drop,
                      "types": [PRICE_TYPES.get(c, f"price type {c}") for c in g["types"]],
                      "sites": [{"id": d, "site": DOMAINS.get(d, ("?", f"site {d}", ""))[1], "tld": DOMAINS.get(d, ("?",))[0],
                                 "url": f"https://www.amazon.{DOMAINS.get(d, ('co.uk',))[0]}/dp/{t.get('asin')}",
                                 "keepa": f"https://keepa.com/#!product/{d}-{t.get('asin')}"} for d in g["domains"]]})
    hours = t.get("ttl") or 0
    return {"asin": t.get("asin"), "name": _name(t.get("metaData"), "", t.get("asin")), "metaData": t.get("metaData") or "",
            "active": bool(t.get("isActive")), "created": from_keepa(t.get("createDate")),
            "expires": from_keepa(t.get("createDate") + hours * 60) if hours and t.get("createDate") else None,
            "checkHours": t.get("updateInterval"), "rules": rules,
            "limit": rules[0]["limit"] if len({r["limit"] for r in rules}) == 1 and rules else None}


# ---------- Notifications -> alerts ----------
def _alert(n, st, test=False):
    asin = n.get("asin") or "?"
    dom = n.get("notificationDomainId") or n.get("domainId") or 2
    tld, site, sym = DOMAINS.get(dom, ("co.uk", f"site {dom}", ""))
    csv, cause = n.get("csvType"), n.get("trackingNotificationCause")
    prices = n.get("currentPrices") or []
    cents = prices[csv] if isinstance(csv, int) and 0 <= csv < len(prices) else None
    tr = next((t for t in st.get("trackings") or [] if t.get("asin") == asin), {})
    image = (n.get("image") or "").split(",")[0]
    return {"id": f"{asin}-{dom}-{csv}-{n.get('createDate')}-{cause}" + ("-test" if test else ""),
            "asin": asin, "name": _name(n.get("metaData") or tr.get("metaData"), n.get("title"), asin),
            "title": n.get("title") or tr.get("name") or asin, "domain": dom, "site": site, "tld": tld, "flag": FLAGS.get(dom, ""),
            "price": cents, "currency": sym, "priceText": _money(cents, sym) or "no offer",
            "priceType": PRICE_TYPES.get(csv, f"price type {csv}"), "cause": cause, "causeText": CAUSES.get(cause, f"Keepa alert {cause}"),
            "limit": tr.get("limit"), "created": from_keepa(n.get("createDate")),
            "received": datetime.now().isoformat(timespec="seconds"),
            "url": f"https://www.amazon.{tld}/dp/{asin}", "keepa": f"https://keepa.com/#!product/{dom}-{asin}",
            "image": image if not image or image.startswith("http") else "https://m.media-amazon.com/images/I/" + image,
            "test": test, "dismissed": None}


def _webhook(asin=None):
    env = load_env()
    url = (env.get(ASIN_WEBHOOKS.get(asin, "")) or env.get("KEEPA_WEBHOOK_URL") or env.get("URGENT_WEBHOOK_URL") or "").strip()
    return url if url.startswith(("https://discord.com/api/webhooks/", "https://discordapp.com/api/webhooks/")) else ""


def _headline(a):
    gbp = f" (about £{a['gbp']:,.2f})" if a.get("gbp") else ""
    return f"{a['priceText']}{gbp} on amazon.{a['tld']}"


def _toast(a):
    try:
        import discord_reminder
        clean = lambda s: s.replace("<", "").replace(">", "").replace("&", "and")
        # a click opens the Amazon page; buttons for the Keepa chart and the Deal Monitors page
        return discord_reminder.toast(clean(f"🔔 Keepa{' TEST' if a['test'] else ''}: {a['name'][:70]}"),
                                      clean(f"{_headline(a)} · {a['priceType']} price {a['causeText']}"), a["url"],
                                      [("Keepa", a["keepa"]), ("Dashboard", discord_reminder.DASHBOARD + "#deals")])
    except Exception:
        return False


def _discord(a):
    url = _webhook(a["asin"])
    if not url:
        return False
    lines = [f"🔔 **Keepa alert{' (TEST, not a real alert)' if a['test'] else ''}: {a['name']}**",
             f"{a['flag']} **{_headline(a)}** ({a['site']}) · {a['priceType']} price {a['causeText']}"
             + (f" · your limit {a['limit']}" if a.get("limit") else ""),
             f"Amazon: <{a['url']}>", f"Keepa: <{a['keepa']}>"]
    embed = {"title": a["title"][:250], "url": a["url"], "color": 0x4FD1FF,
             "fields": [{"name": "Site", "value": f"{a['flag']} amazon.{a['tld']}", "inline": True},
                        {"name": "Price", "value": a["priceText"] + (f" (≈ £{a['gbp']:,.2f})" if a.get("gbp") else ""), "inline": True},
                        {"name": "Price type", "value": a["priceType"], "inline": True}],
             "footer": {"text": "Command Centre · Keepa alerts"}}
    if a.get("image"):
        embed["thumbnail"] = {"url": a["image"]}
    body = {"content": "\n".join(lines)[:1900], "embeds": [embed], "allowed_mentions": {"parse": []}}
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "User-Agent": "CommandCentre/1.0"})
    try:
        urllib.request.urlopen(req, timeout=20).read()
        return True
    except Exception:
        return False


def _ingest(st, notes, test=False):
    """Save + announce the notifications not seen before (the one path for real and test alerts)."""
    seen = st.setdefault("seen", [])
    known = set(seen)
    new = []
    for n in notes:
        a = _alert(n, st, test)
        if a["id"] in known:
            continue
        known.add(a["id"])
        seen.append(a["id"])
        new.append(a)
    if any(a["currency"] == "€" and a["price"] for a in new):
        try:
            from restock import eur_gbp
            rate = eur_gbp()
        except Exception:
            rate = 0.85
        for a in new:
            if a["currency"] == "€" and a["price"]:
                a["gbp"] = round(a["price"] / 100 * rate, 2)
    for a in new:
        a["toast"] = _toast(a)
        a["discord"] = _discord(a)
        st.setdefault("alerts", []).insert(0, a)
    st["alerts"] = (st.get("alerts") or [])[:200]
    st["seen"] = seen[-2000:]
    return new


# ---------- Leads marked out of stock -> trackings ----------
OOS_MARKUP = 1.10                  # alert at the lead's buy price + 10%
OOS_DOMAINS = (2, 3, 4, 8, 9)      # UK, Germany, France, Italy, Spain


def queue_oos(lead):
    """The user clicked OOS on a lead: keep it for the next poll, which adds the Keepa tracking. False if it has no ASIN or buy price."""
    lead = lead or {}
    asin = str(lead.get("asin") or "").strip().upper()
    try:
        buy = float(lead.get("buy"))
    except (TypeError, ValueError):
        return False
    if len(asin) != 10 or not asin.isalnum() or buy <= 0:
        return False
    with _lock:
        st = _load()
        pending = st.setdefault("pending", [])
        if not any(x["asin"] == asin for x in pending):
            pending.append({"asin": asin, "buy": round(buy, 2), "limit": round(buy * OOS_MARKUP, 2), "title": lead.get("title") or "",
                            "key": lead.get("key"), "queued": datetime.now().isoformat(timespec="minutes")})
            _save(st)
    return True


def _add_pending(key, st, errors):
    """Add the queued OOS trackings (1 token each). One that fails (tokens run out) waits for the next poll."""
    tracked = {t.get("asin") for t in st.get("trackings") or []}
    left, added = [], 0
    for x in st.get("pending") or []:
        log = st.setdefault("autoTracked", [])
        if x["asin"] in tracked:   # already watched (maybe a limit the user set by hand): leave it alone
            log.insert(0, dict(x, result="already tracked", at=datetime.now().isoformat(timespec="minutes")))
            continue
        name = " ".join(x["title"].replace(":", " ").split())[:60] or x["asin"]
        tracking = {"asin": x["asin"], "ttl": 0, "expireNotify": True, "desiredPricesInMainCurrency": True, "mainDomainId": 2,
                    "updateInterval": 1, "individualNotificationInterval": -1, "notifyIf": [],
                    "notificationType": [False, False, False, False, False, True, False, False],   # index 5 = API
                    "metaData": f"{name}: OOS lead, under GBP {x['limit']:.2f} (buy £{x['buy']:.2f} + 10%) on UK/DE/FR/IT/ES "
                                f"(auto from the OOS click {x['queued'][:10]})",
                    "thresholdValues": [{"thresholdValue": int(round(x["limit"] * 100)), "domain": d, "csvType": c, "isDrop": True}
                                        for d in OOS_DOMAINS for c in (0, 1)]}
        try:
            try:
                r = _api(key, "type=add", [tracking])
            except RuntimeError as e:   # out of tokens (the oa-bot monitors share them): wait for the next one, then try once more
                wait = re.search(r'"refillIn":(\d+)', str(e))
                if "HTTP 429" not in str(e) or not wait or int(wait.group(1)) > 65000:
                    raise
                time.sleep(int(wait.group(1)) / 1000 + 2)
                r = _api(key, "type=add", [tracking])
            if not r.get("trackings"):
                raise RuntimeError(str(r.get("error") or "Keepa added nothing")[:150])
            st["tokensLeft"] = r.get("tokensLeft")
            log.insert(0, dict(x, result="tracked", at=datetime.now().isoformat(timespec="minutes")))
            tracked.add(x["asin"])
            added += 1
        except Exception as e:
            errors.append(f"Keepa couldn't track OOS lead {x['asin']} yet (tries again in {POLL_MINUTES} min): {e}")
            left.append(x)
    st["pending"] = left
    st["autoTracked"] = (st.get("autoTracked") or [])[:200]
    return added


def poll():
    """One check: new notifications (each announced once) plus the tracking list. Both calls cost 0 Keepa tokens."""
    key = load_env().get("KEEPA_API_KEY", "")
    with _lock:
        st = _load()
        errors, new = [], []
        if not key:
            errors.append("KEEPA_API_KEY is missing from .env")
        else:
            try:   # the list first, so a new alert can show its price limit
                st["trackings"] = [_tracking_view(t) for t in _api(key, "type=list&asins-only=0").get("trackings") or []]
            except Exception as e:
                errors.append(f"Keepa tracking list failed: {e}")
            if st.get("pending") and _add_pending(key, st, errors):   # OOS clicks: then re-read the list so they show
                try:
                    st["trackings"] = [_tracking_view(t) for t in _api(key, "type=list&asins-only=0").get("trackings") or []]
                except Exception as e:
                    errors.append(f"Keepa tracking list failed: {e}")
            now = keepa_now()
            since = max(0, (st.get("since") or now - FIRST_LOOKBACK) - OVERLAP)
            try:
                r = _api(key, f"type=notification&since={since}&revise=0")
                new = _ingest(st, r.get("notifications") or [])
                st["since"] = now
                st["tokensLeft"] = r.get("tokensLeft")
            except Exception as e:
                errors.append(f"Keepa notification check failed: {e}")
        st["lastPoll"] = datetime.now().isoformat(timespec="seconds")
        st["errors"] = errors
        _save(st)
    return new


def test(asin=None):
    """A made-up notification for that tracked product or the first one (Amazon Germany, €27.99), sent through _ingest like a real one."""
    with _lock:
        st = _load()
        trackings = st.get("trackings") or [{}]
        t = next((x for x in trackings if x.get("asin") == asin), trackings[0])
        fake = {"asin": t.get("asin") or "B08F8BZ3DP", "title": f"TEST alert · {t.get('name') or 'Keepa tracking'}",
                "createDate": keepa_now(), "domainId": 2, "notificationDomainId": 3, "csvType": 0,
                "trackingNotificationCause": 1, "currentPrices": [2799, 2849] + [-1] * 30, "metaData": t.get("metaData") or ""}
        new = _ingest(st, [fake], test=True)
        _save(st)
    return new


def dismiss(alert_id=None, everything=False):
    with _lock:
        st = _load()
        stamp = datetime.now().isoformat(timespec="seconds")
        for a in st.get("alerts") or []:
            if not a.get("dismissed") and (everything or a["id"] == alert_id):
                a["dismissed"] = stamp
        _save(st)


def view():
    st = _load()
    alerts = st.get("alerts") or []
    return {"configured": bool(load_env().get("KEEPA_API_KEY")), "updated": st.get("lastPoll"), "every": POLL_MINUTES,
            "trackings": st.get("trackings") or [], "alerts": alerts[:60], "active": sum(1 for a in alerts if not a.get("dismissed")),
            "webhook": bool(_webhook()), "tokensLeft": st.get("tokensLeft"), "errors": st.get("errors") or [],
            "pending": st.get("pending") or [], "autoTracked": (st.get("autoTracked") or [])[:30]}


if __name__ == "__main__":
    if sys.argv[1:2] == ["test"]:
        for a in test(*sys.argv[2:3]):
            print(f"Test alert sent: {a['name']} {a['priceText']} on amazon.{a['tld']} · popup {a['toast']} · Discord {a['discord']}")
    else:
        new = poll()
        v = view()
        print(f"Checked Keepa: {len(new)} new alert(s), {len(v['trackings'])} tracking(s), errors {v['errors'] or 'none'}")
