"""Deal monitors connector: status + leads from the oa-bot services' logs and state files.

Reads (never writes) the oa-bot folder (OA_BOT_DIR in .env). Can start a stopped service via its Startup shortcut.
Test:  python monitors.py
"""
import json
import os
import re
import subprocess
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

from spapi import load_env, uk_now

OA = Path(load_env().get("OA_BOT_DIR") or Path(__file__).parent.parent / "oa-bot")
STARTUP = Path(os.environ.get("APPDATA", "")) / r"Microsoft\Windows\Start Menu\Programs\Startup"

MONITORS = [
    # Argos / TK Maxx (Sourcing tool) and Currys removed at the user's request, 11 Oct 2026
    {"id": "hukd", "name": "HUKD new deals", "store": "HUKD", "script": "hukd_monitor.py", "log": "hukd_monitor.log",
     "kind": "hukd", "lnk": "HUKD Monitor.lnk", "staleMin": 20, "desc": "Every 5 min · every new deal (not waiting for hot), resale filter"},
    {"id": "leadsite", "name": "LeadSite Deals", "store": "LeadSite", "script": "leadsite_leads_monitor.py", "log": "leadsite_leads_monitor.log",
     "kind": "leadsite", "lnk": "LeadSite Deals Notifier.lnk", "staleMin": 20, "desc": "New leads on leadsite.example.com/leads"},
]

TS = re.compile(r"^(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2}:\d{2})")
ARBI = re.compile(r"DEAL \[(\w+) (\d+)\] (.+?) \| £([\d.]+) -> £([\d.]+) \| £(-?[\d.]+) (-?\d+)% \| (.+)$")
CURRYS = re.compile(r"DEAL '(.+?)' \| (new|£[\d.]+ -> £[\d.]+) \| ROI (-?[\d.]+)% \| £(-?[\d.]+) \| (.+)$")
HUKD = re.compile(r"INFO post\s+(\d+) (.+?)\s+— £([\d.,]+) @ (.+)$")
LeadSite = re.compile(r"(\d+) new deal\(s\) posted: (.+)$")


def _tail_lines(path, max_bytes=3_000_000):
    try:
        size = path.stat().st_size
        with path.open("rb") as f:
            f.seek(max(0, size - max_bytes))
            data = f.read().decode("utf-8", "ignore")
        return data.splitlines()
    except FileNotFoundError:
        return []


def _ts(line):
    m = TS.match(line)
    return datetime.fromisoformat(f"{m.group(1)} {m.group(2)}") if m else None


def running_scripts():
    """Script names of oa-bot Python processes currently running."""
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "Get-CimInstance Win32_Process -Filter \"Name='python.exe' or Name='pythonw.exe'\" | ForEach-Object { $_.CommandLine }"],
            capture_output=True, text=True, timeout=20, creationflags=0x08000000).stdout
    except Exception:
        return set()
    return {m["script"] for m in MONITORS if m["script"] in out}


def _asin_lookup(state_file):
    """alerted ASINs by (price, epoch) so log lines can be linked to Amazon."""
    try:
        alerted = json.loads((OA / state_file).read_text(encoding="utf-8")).get("alerted", {})
    except Exception:
        return []
    return [(asin, float(v.get("price", 0)), float(v.get("at", 0))) for asin, v in alerted.items()]


def _money(v):
    m = re.search(r"-?[\d,]+(?:\.\d+)?", str(v or "").replace("£", ""))
    return float(m.group(0).replace(",", "")) if m else None


def leadsite_posted():
    """Deals the LeadSite notifier posted, each with its own leadsite.example.com/leads/<id> page."""
    try:
        rows = json.loads((OA / "leadsite_posted.json").read_text(encoding="utf-8"))
    except Exception:
        return None
    leads = []
    for d in rows:
        try:
            t = datetime.fromisoformat(d["posted_at"])
        except Exception:
            continue
        leads.append({"t": t, "title": d.get("title") or "LeadSite deal", "buy": _money(d.get("buy")), "sell": _money(d.get("sell")),
                      "profit": _money(d.get("profit")), "roi": round(_money(d.get("roi"))) if _money(d.get("roi")) is not None else None,
                      "tag": d.get("store") or d.get("buy_label") or "new lead", "via": "LeadSite",
                      "url": d.get("url"), "asin": d.get("asin"), "buyUrl": d.get("buy_url")})
    return leads


def parse(mon):
    lines = _tail_lines(OA / mon["log"])
    leads, warnings, last_ts, last_event = [], 0, None, ""
    day_ago = datetime.now() - timedelta(hours=24)
    asins = _asin_lookup(mon["state"]) if mon.get("state") else []
    posted = leadsite_posted() if mon["kind"] == "leadsite" else None
    if posted is not None:
        leads.extend(posted)
    for line in lines:
        t = _ts(line)
        if t:
            last_ts = t
        if not t:
            continue
        if (" WARNING " in line or " ERROR " in line or "[ERROR]" in line or "[WARNING]" in line) and t >= day_ago:
            warnings += 1
        k = mon["kind"]
        if k == "arbi":
            if "finished:" in line or "started full" in line or "Service started" in line:
                last_event = line[24:].replace("INFO ", "").strip()
            m = ARBI.search(line)
            if m:
                tier, score, title, buy, sell, profit, roi, via = m.groups()
                asin = None
                for a, price, at in asins:
                    if abs(price - float(buy)) < 0.01 and abs(at - t.timestamp()) < 120:
                        asin = a
                        break
                leads.append({"t": t, "title": title.strip(), "buy": float(buy), "sell": float(sell), "profit": float(profit),
                              "roi": int(roi), "tag": f"{tier} {score}", "via": via.strip(),
                              "url": f"https://www.amazon.co.uk/dp/{asin}" if asin else None})
        elif k == "currys":
            if "Cycle done" in line:
                last_event = line[20:].replace("[INFO] ", "").strip()
            m = CURRYS.search(line)
            if m:
                title, kind, roi, profit, via = m.groups()
                was = now_price = None
                if kind != "new":
                    was, now_price = (float(x) for x in re.findall(r"£([\d.]+)", kind))
                leads.append({"t": t, "title": title, "buy": now_price, "was": was, "sell": None, "profit": float(profit),
                              "roi": round(float(roi)), "tag": "price drop" if was else "new line", "via": via.strip(), "url": None})
        elif k == "hukd":
            m = HUKD.search(line)
            if m and t > _hukd_cleared():   # user: "clear hukd leads on dashboard" (22 Oct 2026)
                did, title, price, shop = m.groups()
                leads.append({"t": t, "title": title.strip(), "buy": float(price.replace(",", "")), "sell": None, "profit": None,
                              "roi": None, "tag": shop.strip(), "via": "hot deal",
                              "url": f"https://www.hotukdeals.com/deals/x-{did}"})
            if " post " in line or " skip " in line:
                last_event = "checked HUKD"
        elif k == "leadsite":
            if "No new deals" in line or "posted" in line:
                last_event = "checked leadsite.example.com/leads"
            m = LeadSite.search(line) if posted is None else None
            if m:
                for title in m.group(2).split("; "):
                    leads.append({"t": t, "title": title.replace("&quot", '"').strip(), "buy": None, "sell": None, "profit": None,
                                  "roi": None, "tag": "new lead", "via": "LeadSite", "url": "https://www.leadsite.example.com/leads"})
    return leads, warnings, last_ts, last_event


# Posts older than this are hidden from the dashboard (the log itself is kept). Delete the file to show them again.
HUKD_CLEARED = Path(__file__).parent / "hukd_cleared.json"


def _hukd_cleared():
    try:
        return datetime.fromisoformat(json.loads(HUKD_CLEARED.read_text(encoding="utf-8"))["at"])
    except Exception:
        return datetime.min


DISCORD_FILE = Path(__file__).parent / "discord_leads.json"

# A2A from Amazon DE/FR/IT/ES: mains-powered electricals (or anything with a charger/plug) usually ship with an EU plug.
# The user never sells those (14 Oct 2026), so they're flagged and never marked Top pick. Titles are often German,
# French, Italian or Spanish, hence the foreign words.
EU_PLUG = re.compile(
    r"kettle|toaster|\boven\b|microwave|air ?fryer|deep fryer|vacuum|hoover|steam ?(cleaner|mop)|"
    r"hair ?dryer|straightener|curling|hot ?brush|\biron\b|coffee machine|espresso machine|bean[- ]to[- ]cup|coffee grinder|"
    r"blender|food processor|stand ?mixer|hand ?mixer|slow cooker|waffle|sandwich maker|juicer|frother|heater|\bfan\b|"
    r"dehumidifier|humidifier|air purifier|\bmonitor\b|printer|homebase|home ?base|base station|\brouter\b|mesh wi-?fi|"
    r"\btv\b|television|soundbar|projector|power supply|\bpsu\b|charger|charging (station|dock)|smart plug|\bsocket\b|"
    r"extension lead|power strip|pressure washer|lawn ?mower|strimmer|shaver|epilator|electric toothbrush|massage gun|"
    r"wasserkocher|backofen|mikrowelle|hei(ß|ss)luftfritteuse|staubsauger|haartrockner|f(ö|oe)hn|"
    r"gl(ä|ae)tteisen|b(ü|ue)geleisen|kaffee(maschine|vollautomat|m(ü|ue)hle)|handmixer|k(ü|ue)chenmaschine|"
    r"heizl(ü|ue)fter|ventilator|luftentfeuchter|drucker|ladeger(ä|ae)t|netzteil|steckdose|\bstecker\b|rasierer|"
    r"elektrische zahnb(ü|ue)rste|hochdruckreiniger|"
    r"bouilloire|grille-pain|\bfour\b|micro-ondes|friteuse|aspirateur|s(è|e)che-cheveux|"
    r"lisseur|fer (à|a) repasser|machine (à|a) caf(é|e)|moulin (à|a) caf(é|e)|radiateur|ventilateur|imprimante|chargeur|"
    r"\bprise\b|rasoir|"
    r"bollitore|tostapane|\bforno\b|microonde|friggitrice|aspirapolvere|asciugacapelli|piastra|"
    r"ferro da stiro|macchina (da|per il) caff(è|e)|macinacaff(è|e)|\bstufa\b|ventilatore|stampante|caricatore|"
    r"alimentatore|\bpresa\b|rasoio|"
    r"hervidor|tostadora|\bhorno\b|microondas|freidora|aspiradora|secador|plancha|"
    r"cafetera el(é|e)ctrica|molinillo el(é|e)ctrico|calefactor|ventilador|impresora|cargador|enchufe|afeitadora|"
    r"nespresso|kapselmaschine|power mixer|turntable|plattenspieler|giradischi|tourne-disques?|home ?cinema|heimkino|cine en casa|"
    r"digital piano|e-?piano|piano (à|a) clavier",
    re.I)
NOT_MAINS = re.compile(r"\bAA\b|\bAAA\b|usb[- ]?(powered|betrieben)|battery[- ]powered|batteriebetrieben|(à|a) piles|a pile|a pilas|"
                       r"replacement|ersatz|recambio|ricambi|\bfilter|cable only|\bcase\b|\bcover\b|\bbag\b|\bhead\b|"
                       r"trigger|\bbeans?\b|\btap\b|\blabel\b|\bpods?\b|capsules?|bracket|\bmount\b|cutter|\bbits?\b|cast iron|casserole", re.I)


def eu_plug_likely(lead):
    if not re.search(r"amazon\.(de|fr|it|es)/", lead.get("supplierUrl") or ""):
        return False
    t = lead.get("title") or ""
    return bool(EU_PLUG.search(t)) and not NOT_MAINS.search(t)


# Drinks never go on the dashboard (user, 31 Oct 2026: "never put drinks on here"). Accessories such as glasses,
# racks, openers or a spirit level are not drinks.
DRINK = re.compile(r"\b(gin|vodka|whisk(e)?y|rum|tequila|liqueur|prosecco|champagne|cognac|brandy|bourbon|vermouth|"
                   r"aperitif|lager|beer|cider|wine|\d+(\.\d+)? ?% ?vol|abv|cola|soft drink|energy drink|lemonade|squash)\b", re.I)
NOT_DRINK = re.compile(r"glass(es)?|rack|cooler|fridge|chiller|opener|decanter|stopper|aerator|spirit level|\blevel\b|vinegar|"
                       r"tumbler|shaker|\bkit\b|marzipan|chocolate|truffle|candle|soap|holder|bucket|cabinet|\bbook\b", re.I)


def is_drink(lead):
    t = lead.get("title") or ""
    return bool(DRINK.search(t)) and not NOT_DRINK.search(t)


# When each Discord-check lead first reached the dashboard (user, 7 Nov 2026: a TK Maxx slow cooker saved at 11:29
# carried its 02:00 price-sheet post time, so it read "10h ago" and sat under newer posts). Leads now sort and age by
# this; the Posted line under the age still shows the post time. Rows can carry "foundAt" themselves; otherwise the
# first build that sees a row stamps it (builds run every ~2 min). Rows that were there before this file existed keep
# their post time, so nothing old jumps to the top.
FOUND_FILE = Path(__file__).parent / "discord_found.json"
_found_lock = threading.Lock()


def _found_key(l):
    return f"{l.get('asin') or (l.get('title') or '')[:50]}|{l.get('postedAt') or l.get('time')}|{l.get('channel') or ''}"


def found_times(rows):
    with _found_lock:
        try:
            m = json.loads(FOUND_FILE.read_text(encoding="utf-8"))
            first = False
        except FileNotFoundError:
            m, first = {}, True
        except Exception:
            return {}   # unreadable: fall back to post times this build, never re-stamp everything as new
        now = datetime.now().replace(microsecond=0).isoformat()
        changed = False
        for l in rows:
            k = _found_key(l)
            if k not in m:
                m[k] = l.get("foundAt") or (l.get("time") if first else now)
                changed = True
        if changed:
            tmp = FOUND_FILE.with_suffix(".tmp")
            tmp.write_text(json.dumps(m, ensure_ascii=False, indent=0), encoding="utf-8")
            tmp.replace(FOUND_FILE)
        return m


def discord_source():
    """Leads picked from Discord monitor channels during on-demand checks (no automation of the Discord account)."""
    try:
        d = json.loads(DISCORD_FILE.read_text(encoding="utf-8"))
    except Exception:
        return None, []
    found = found_times(d.get("leads", []))
    leads = []
    for l in d.get("leads", []):
        if is_drink(l):
            continue
        try:
            posted = datetime.fromisoformat(l["time"])
        except Exception:
            continue
        try:
            t = datetime.fromisoformat(l.get("foundAt") or found.get(_found_key(l)) or l["time"])
        except Exception:
            t = posted
        leads.append({"t": t, "keyT": posted, "title": l.get("title", ""), "buy": l.get("buy"), "sell": l.get("sell"), "profit": l.get("profit"),
                      "roi": l.get("roi"), "tag": l.get("channel", "Discord"), "via": l.get("why", ""),
                      "url": l.get("url") or (f"https://www.amazon.co.uk/dp/{l['asin']}" if l.get("asin") else None),
                      "spm": l.get("spm"), "store": l.get("store"), "asin": l.get("asin"),
                      "supplierUrl": l.get("supplierUrl"), "sasUrl": l.get("sasUrl"), "discordUrl": l.get("discordUrl"),
                      "keepa": l.get("keepa"), "postedAt": l.get("postedAt") or l.get("time"), "channel": l.get("channel"),
                      "topPick": bool(l.get("topPick")), "pickWhy": l.get("pickWhy")})
        if eu_plug_likely(l):
            leads[-1].update(euPlug=True, topPick=False, pickWhy=None)
        if l.get("gated"):   # needs Amazon approval to sell: still a lead, marked in the title so every page shows it (user, 2 Nov 2026)
            leads[-1].update(title="🔒 GATED: " + leads[-1]["title"], gated=True, gatedWhy=l.get("gatedWhy"), topPick=False, pickWhy=None)
    return d, leads


def build():
    now = datetime.now()
    today = now.date()
    week_ago = today - timedelta(days=6)
    running = running_scripts()
    monitors, all_leads = [], []
    for mon in MONITORS:
        leads, warnings, last_ts, last_event = parse(mon)
        is_running = mon["script"] in running
        age_min = (now - last_ts).total_seconds() / 60 if last_ts else None
        status = "err" if not is_running else ("warn" if age_min is None or age_min > mon["staleMin"] else "ok")
        today_leads = [l for l in leads if l["t"].date() == today]
        week_leads = [l for l in leads if l["t"].date() >= week_ago]
        rois = [l["roi"] for l in week_leads if l["roi"] is not None]
        profits = [l["profit"] for l in week_leads if l["profit"] is not None]
        monitors.append({
            "id": mon["id"], "name": mon["name"], "store": mon["store"], "desc": mon["desc"], "status": status,
            "running": is_running, "canStart": bool(mon["lnk"]) and not is_running,
            "lastActivity": last_ts.isoformat() if last_ts else None, "lastActivityMin": round(age_min) if age_min is not None else None,
            "lastEvent": last_event[:120], "warnings24h": warnings,
            "leadsToday": len(today_leads), "leadsWeek": len(week_leads),
            "medianRoi": sorted(rois)[len(rois) // 2] if rois else None,  # median: bad Keepa matches can show 10,000%
            "bestProfit": max(profits) if profits else None,
            "lastLead": leads[-1]["t"].isoformat() if leads else None,
        })
        for l in leads:
            all_leads.append({**l, "source": mon["store"], "monitor": mon["id"]})

    # Discord picks (on-demand checks)
    ddata, dleads = discord_source()
    if ddata is not None:
        last = ddata.get("lastCheck")
        last_dt = datetime.fromisoformat(last) if last else None
        week = [l for l in dleads if l["t"].date() >= week_ago]
        rois = [l["roi"] for l in week if l["roi"] is not None]
        monitors.append({
            "id": "discord", "name": "Discord picks", "store": "Discord", "manual": True,
            "desc": "On-demand checks of " + (", ".join("#" + c for c in ddata.get("checkedChannels", [])) or "your Discord monitor channels"),
            "status": "ok" if last_dt and (now - last_dt).total_seconds() < 86400 else "idle",
            "running": True, "canStart": False,
            "lastActivity": last_dt.isoformat() if last_dt else None,
            "lastActivityMin": round((now - last_dt).total_seconds() / 60) if last_dt else None,
            "lastEvent": "ask Claude: “check my Discord leads”", "warnings24h": 0,
            "leadsToday": sum(1 for l in dleads if l["t"].date() == today), "leadsWeek": len(week),
            "medianRoi": sorted(rois)[len(rois) // 2] if rois else None, "bestProfit": max((l["profit"] for l in week if l["profit"] is not None), default=None),
            "lastLead": max((l["t"] for l in dleads), default=None).isoformat() if dleads else None,
        })
        for l in dleads:
            all_leads.append({**l, "source": "Discord", "monitor": "discord"})

    all_leads.sort(key=lambda l: l["t"], reverse=True)
    days = [today - timedelta(days=n) for n in range(6, -1, -1)]
    stores = [m["store"] for m in MONITORS] + (["Discord"] if ddata is not None else [])
    per_day = {st: [sum(1 for l in all_leads if l["source"] == st and l["t"].date() == d) for d in days] for st in stores}
    out_leads = []
    # keep profit-checked leads from today and yesterday only, plus the newest HUKD posts (user, 15 Nov 2026: "remove all
    # leads from 2+ days ago in profit leads"; was 14 days). Restocked leads still come back below with today's prices.
    recent = [l for l in all_leads if l["source"] != "HUKD" and l["t"].date() >= today - timedelta(days=1)]
    recent += [l for l in all_leads if l["source"] == "HUKD"][:80]
    recent.sort(key=lambda l: l["t"], reverse=True)
    statuses = load_statuses()
    seen_keys = set()
    for l in recent:
        o = {k: v for k, v in l.items() if k not in ("t", "keyT")}
        o["time"] = l["t"].isoformat()
        o["key"] = lead_key(l)
        if o["key"] in seen_keys:
            continue
        seen_keys.add(o["key"])
        st = statuses.get(o["key"])
        if st and st.get("status") == RESTOCKED:
            o.update(_restocked(st))
        elif st:
            o["status"], o["statusAt"] = st.get("status"), st.get("at")
        out_leads.append(o)
    # leads marked bought/declined/out of stock stay visible in their section even after they age out
    for k, st in statuses.items():
        if k not in seen_keys and st.get("lead"):
            if st.get("status") == RESTOCKED:
                out_leads.append({**st["lead"], "key": k, **_restocked(st)})
            else:
                out_leads.append({**st["lead"], "key": k, "status": st.get("status"), "statusAt": st.get("at")})
    # One row per product in Profit leads, at its most recent price (user, 15 Nov 2026: "remove all duplicates from profit
    # leads, only have the most recent price there"). Leads key on source|ASIN|day, so a product posted on several days
    # showed several times. Older open copies are hidden here (discord_leads.json keeps them); marked leads keep their sections.
    newest = {}
    for o in out_leads:
        if o.get("status") or o.get("source") == "HUKD":
            continue
        ident = o.get("asin") or o.get("url") or (o.get("title") or "").replace("🔒 GATED: ", "")[:60]
        when = max(o.get("time") or "", o.get("restockedAt") or "")
        if ident not in newest or when > newest[ident][0]:
            newest[ident] = (when, o["key"])
    keep = {k for _, k in newest.values()}
    out_leads = [o for o in out_leads if o.get("status") or o.get("source") == "HUKD" or o["key"] in keep]
    return {
        "configured": True, "updated": uk_now().strftime("%H:%M"),
        "monitors": monitors, "leads": out_leads,
        "days": [d.strftime("%a") if d != today else "Today" for d in days], "perDay": per_day,
        "totals": {"today": sum(m["leadsToday"] for m in monitors), "week": sum(m["leadsWeek"] for m in monitors),
                   "running": sum(1 for m in monitors if m["running"] and not m.get("manual")),
                   "count": sum(1 for m in monitors if not m.get("manual"))},
    }


STATUS_FILE = Path(__file__).parent / "leads_status.json"
STATUSES = ("bought", "declined", "oos")
# An OOS lead the restock watcher found back in stock and still profitable (user, 15 Nov 2026: "put all the back in
# stock leads back in the profit leads section as soon as they become available"). It shows as an open profit lead
# at today's prices; restock.py moves it back to OOS if it sells out or stops passing the rules.
RESTOCKED = "restocked"


def _restocked(st):
    """Fields that turn a restocked mark into an open lead: today's prices + when it came back (no status)."""
    now = st.get("now") or {}
    out = {k: now[k] for k in ("buy", "sell", "profit", "roi") if now.get(k) is not None}
    lead = st.get("lead") or {}
    if out.get("buy") is not None and lead.get("buy") is not None and abs(float(out["buy"]) - float(lead["buy"])) >= 0.01:
        out["was"] = lead["buy"]
    return dict(out, restockedAt=st.get("at"))


def lead_key(l):
    ident = l.get("asin") or l.get("url") or l.get("title", "")[:60]
    # Discord leads key on the post date (keyT), not the found date, so marks made before 7 Nov 2026 still match
    when = l.get("keyT") or l.get("t")
    return f"{l.get('source', '')}|{ident}|{when.date() if when else l.get('time', '')[:10]}"


# The web copy sends several marks at once (one thread each). Without the lock they all read the same file and the
# last write won; a read during a write saw half a file, came back {} and wiped every mark (27 Oct 2026).
_status_lock = threading.Lock()


def _read_statuses(strict=False):
    if not STATUS_FILE.exists():
        return {}
    try:
        return json.loads(STATUS_FILE.read_text(encoding="utf-8"))
    except Exception:
        if strict:
            raise
        return {}


def load_statuses():
    with _status_lock:
        return _read_statuses()


def _write_statuses(data):
    tmp = STATUS_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    for attempt in range(5):
        try:
            os.replace(tmp, STATUS_FILE)  # whole-file swap, so a reader never sees half a file
            break
        except PermissionError:
            if attempt == 4:
                raise
            time.sleep(0.2)


def set_status(key, status, lead=None):
    with _status_lock:
        data = _read_statuses(strict=True)  # never save over marks we couldn't read
        if status in STATUSES:
            data[key] = {"status": status, "at": datetime.now().isoformat(timespec="minutes"), "lead": lead}
        else:  # "active" / anything else -> back to the leads list
            data.pop(key, None)
        _write_statuses(data)
    return {"ok": True}


def update_statuses(changes):
    """Restock watcher moves: {key: (expected status, expected at, new record)}. A mark the user changed while the
    check ran (status or time differs) is left alone. Returns the keys that changed."""
    done = []
    with _status_lock:
        data = _read_statuses(strict=True)
        for key, (status, at, rec) in changes.items():
            cur = data.get(key) or {}
            if cur.get("status") == status and cur.get("at") == at:
                data[key] = rec
                done.append(key)
        if done:
            _write_statuses(data)
    return done


def start(monitor_id):
    mon = next((m for m in MONITORS if m["id"] == monitor_id), None)
    if not mon or not mon["lnk"]:
        return {"ok": False, "error": "This monitor has no Startup shortcut to launch."}
    if mon["script"] in running_scripts():
        return {"ok": True, "already": True}
    os.startfile(str(STARTUP / mon["lnk"]))
    time.sleep(3)
    return {"ok": mon["script"] in running_scripts()}


if __name__ == "__main__":
    d = build()
    for m in d["monitors"]:
        print(m)
    print(d["totals"], d["perDay"])
    for l in d["leads"][:8]:
        print(l["time"][:16], l["source"], l["title"][:50], l["buy"], l["profit"], l["roi"], l["url"])
