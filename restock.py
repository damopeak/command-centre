"""Restock watcher for Deals leads marked Bought or OOS (asked for 14 Oct 2026).

Every hour (every 2 hours until 15 Nov 2026), for 30 days after a lead is marked, re-check:
  * the supplier price/stock - Amazon EU via SP-API (Buy Box, else lowest new), UK shops via the product
    page's schema.org JSON-LD (price + availability)
  * today's Amazon UK sell price via SP-API (Buy Box, else lowest new)
and alert (dashboard + Discord urgent channel + Windows popup) when the item is in stock AND still passes the user's
rules at today's prices: profit >= £2 and ROI >= 20%. Alerts once per restock: if it drops out (OOS or no longer
profitable) and comes back later, it alerts again. Declined leads are never watched (e.g. EU-plug items).

Fees are estimated from the original lead: fees = sell - buy - profit, scaled with the new sell price.

Moved off Keepa 1 Nov 2026: a round needed ~342 tokens against Keepa's cap of ~60, so every round skipped from 14 Oct.
Where a shop's page shows a stock count, every change is kept per lead (stock, stockAt, stockHistory).

Back in Profit leads (user, 15 Nov 2026): an OOS lead we've seen out since the user's mark that then passes again becomes
"restocked" in leads_status.json (and only then pops up), so the
dashboard lists it as an open profit lead at today's prices. If it sells out or stops passing it goes back to OOS
(still watched, from the first OOS mark). A Keepa price alert on an OOS lead's ASIN starts a check straight away.
"""
import gzip
import json
import re
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

import urgent
from monitors import RESTOCKED, load_statuses, update_statuses
from spapi import Client, load_env

ROOT = Path(__file__).parent
STATE = ROOT / "restock_state.json"
WATCH_DAYS, MIN_PROFIT, MIN_ROI = 30, 2.0, 20.0   # ROI lowered from 25% to 20% on 14 Oct 2026
MIN_ROI_OVER_70 = 18.0   # buys over £70 need only 18% (user, 29 Oct 2026)
MARKETPLACE = {"co.uk": "A1F83G8C2ARO7P", "de": "A1PA6795UKMFR9", "fr": "A13V1IB3VIYZZH", "it": "APJ6JRA9NG5V4", "es": "A1RKKUPIHCS9HS"}
STOCK_HISTORY = 200   # changes kept per lead
ALERT_BURST = 3       # more restocks than this in one round become one message
SUSPECT_PRICE = 0.6   # a shop price under this share of the lead's buy price needs a look before it counts
EU_DELIVERY = 3.0     # € added to every Amazon EU price for delivery to the UK (user, 15 Nov 2026: "do 3 euro")
UA ="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0 Safari/537.36"


def _load():
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except Exception:
        return {"items": {}}


def _get(url, headers=None, timeout=40):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Encoding": "gzip", **(headers or {})})
    b = urllib.request.urlopen(req, timeout=timeout).read()
    return gzip.decompress(b) if b[:2] == b"\x1f\x8b" else b


def eur_gbp():
    try:
        return float(json.loads(_get("https://api.frankfurter.app/latest?from=EUR&to=GBP"))["rates"]["GBP"])
    except Exception:
        return 0.85


def offers(client, marketplace, asins, need_buybox=False):
    """Buy Box price (else lowest new) per ASIN in the marketplace's currency. None = no new offers; missing = couldn't read.
    need_buybox (Amazon EU suppliers, 15 Nov 2026): no Buy Box counts as out of stock. Amazon.fr's T-Rex had offers
    but no featured offer for a UK address ("see all offers"), so it wasn't really back in stock."""
    out, pending = {}, sorted(set(asins))
    for _ in range(4):                           # requests throttled inside a batch come back 429: retry those
        failed = []
        for n in range(0, len(pending), 20):
            part = pending[n:n + 20]
            r = client.post("/batches/products/pricing/v0/itemOffers", {"requests": [
                {"uri": f"/products/pricing/v0/items/{a}/offers", "method": "GET", "MarketplaceId": marketplace, "ItemCondition": "New",
                 "CustomerType": "Consumer"} for a in part]})
            for a, x in zip(part, r.get("responses", [])):
                code = (x.get("status") or {}).get("statusCode")
                if code == 429 or (code or 500) >= 500:
                    failed.append(a)
                elif code != 200:                # not listed on this marketplace
                    out[a] = None
                else:
                    s = ((x.get("body") or {}).get("payload") or {}).get("Summary") or {}
                    bb = [p["LandedPrice"]["Amount"] for p in s.get("BuyBoxPrices", []) if p.get("condition", "").lower() == "new"]
                    low = [p["LandedPrice"]["Amount"] for p in s.get("LowestPrices", []) if p.get("condition", "").lower() == "new"]
                    out[a] = bb[0] if bb else (None if need_buybox else min(low) if low else None)
            time.sleep(10.5)                     # batch offers: one call per 10 seconds
        if not failed:
            break
        pending = failed
    return out


def keepa_tokens():
    key = load_env().get("KEEPA_API_KEY", "")
    try:
        return json.loads(_get(f"https://api.keepa.com/token?key={key}")).get("tokensLeft", 0)
    except Exception:
        return 0


def _page(url):
    try:
        return _get(url).decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        if e.code not in (403, 429, 503):
            raise
    # some shops (Currys) refuse plain HTTP clients: load the page in headless Chromium instead
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True)
        try:
            pg = b.new_page(user_agent=UA, locale="en-GB")
            pg.goto(url, wait_until="domcontentloaded", timeout=45000)
            pg.wait_for_timeout(2500)
            return pg.content()
        finally:
            b.close()


def shop_price(url):
    """Price, in stock or not + stock count (None if the page shows none) from a UK shop's product page (schema.org
    Product/Offer JSON-LD). BigCommerce shops (ITS) put the count in the page: "stock":142,"instock":true."""
    html = _page(url)
    c = re.search(r'"stock"\s*:\s*(\d+)\s*,\s*"instock"\s*:', html)
    count = int(c.group(1)) if c else None
    for block in re.findall(r'<script[^>]+application/ld\+json[^>]*>(.*?)</script>', html, re.S | re.I):
        try:
            data = json.loads(block.strip())
        except Exception:
            continue
        for node in (data if isinstance(data, list) else data.get("@graph", [data])):
            if not isinstance(node, dict) or "offers" not in node:
                continue
            offers = node["offers"]
            offers = offers[0] if isinstance(offers, list) else offers
            if offers.get("@type") == "AggregateOffer":
                price = offers.get("lowPrice") or offers.get("price")
            else:
                price = offers.get("price")
            avail = str(offers.get("availability", "")).lower()
            in_stock = ("instock" in avail or "limitedavailability" in avail) if avail else True
            if price not in (None, ""):
                return float(str(price).replace(",", "")), in_stock, count
    # Magento shops (Hamleys) have no JSON-LD offer: the price is in a meta tag and the "notify me" link only shows while out of stock
    m = re.search(r'product:price:amount"\s+content="([\d.,]+)"', html)
    if m:
        return float(m.group(1).replace(",", "")), "productalert/add/stock" not in html, count
    raise RuntimeError("no price on page")


def watchlist():
    cutoff = (datetime.now() - timedelta(days=WATCH_DAYS)).isoformat()
    out = []
    for key, st in load_statuses().items():
        if st.get("status") not in ("bought", "oos", RESTOCKED) or (st.get("watchFrom") or st.get("at") or "") < cutoff:
            continue
        lead = st.get("lead") or {}
        if not lead.get("asin") or not lead.get("buy") or not lead.get("sell"):
            continue
        out.append((key, st, lead))
    return out


def _note_stock(rec, count, now):
    """Latest stock count + every change of it, oldest first, so "what was it before" can be answered."""
    if count is None:
        return
    hist = rec.setdefault("stockHistory", [])
    if not hist or hist[-1]["count"] != count:
        hist.append({"at": now, "count": count})
        del hist[:-STOCK_HISTORY]
    rec["stock"], rec["stockAt"] = count, now


def _send_alerts(alerts):
    """One pop-up + Discord message per restock; a bigger batch (e.g. the first round after an outage) becomes one pop-up + a list, split across messages if it's long."""
    if len(alerts) <= ALERT_BURST:
        for lead, buy, sell, profit, roi in alerts:
            title = f"🔁 Back in stock: {(lead.get('title') or lead['asin'])[:60]}"
            body = f"{lead.get('store')} £{buy:.2f} → Amazon £{sell:.2f} · ~£{profit:.2f} profit · {roi:.0f}% ROI (was £{lead['buy']})"
            urgent._toast(title, body, lead.get("supplierUrl"))   # a click opens the shop's page
            urgent._discord(f"**{title}**\n{body}\nBuy: <{lead.get('supplierUrl')}>\nAmazon: <https://www.amazon.co.uk/dp/{lead['asin']}>")
        return
    alerts = sorted(alerts, key=lambda a: -a[3])
    title = f"🔁 {len(alerts)} watched leads back in stock"
    urgent._toast(title, f"Best: {(alerts[0][0].get('title') or alerts[0][0]['asin'])[:50]} · ~£{alerts[0][3]:.2f} profit. See Deals.",
                  "http://127.0.0.1:8765/#deals")
    text = f"**{title}**"
    for lead, buy, sell, profit, roi in alerts:
        line = (f"\n• {(lead.get('title') or lead['asin'])[:50]}: {lead.get('store')} £{buy:.2f} → £{sell:.2f} · ~£{profit:.2f} · {roi:.0f}%"
                f"\nBuy: <{lead.get('supplierUrl')}>\nAmazon: <https://www.amazon.co.uk/dp/{lead['asin']}>")
        if len(text) + len(line) > 1800:   # the links take room: carry on in another message so every lead keeps its Buy link
            urgent._discord(text)
            time.sleep(1)
            text = ""
        text += line
    urgent._discord(text)


def run():
    state = _load()
    items = state.setdefault("items", {})
    watch = watchlist()
    now = datetime.now().isoformat(timespec="minutes")
    errors = []
    # group Amazon EU suppliers by marketplace; everything else is a shop page
    eu, shops = {}, []
    for key, st, lead in watch:
        m = re.search(r"amazon\.(de|fr|it|es)/", lead.get("supplierUrl") or "")
        if m:
            eu.setdefault(m.group(1), []).append(lead["asin"])
        elif lead.get("supplierUrl") and "hotukdeals." not in lead["supplierUrl"]:   # a HUKD post isn't a shop page
            shops.append((key, lead))
    asins = sorted({lead["asin"] for _, _, lead in watch})
    client = Client(load_env())
    rate = eur_gbp()
    supplier, counts, alerts, moves = {}, {}, [], {}
    for mk, lst in eu.items():
        try:
            for a, p in offers(client, MARKETPLACE[mk], lst, need_buybox=True).items():
                supplier[(mk, a)] = (round((p + EU_DELIVERY) * rate, 2), True) if p else (None, False)
        except Exception as e:
            errors.append(f"SP-API {mk}: {str(e)[:120]}")
    for key, lead in shops:
        try:
            p, ok, counts[key] = shop_price(lead["supplierUrl"])
            supplier[("shop", key)] = (p, ok)
        except Exception as e:
            supplier[("shop", key)] = (None, None)   # couldn't read the page - not the same as out of stock
            errors.append(f"{lead.get('store')}: {str(e)[:80]}")
        time.sleep(2)
    try:
        uk = offers(client, MARKETPLACE["co.uk"], asins)
    except Exception as e:
        uk = {}
        errors.append(f"SP-API UK: {str(e)[:120]}")

    for key, st, lead in watch:
        m = re.search(r"amazon\.(de|fr|it|es)/", lead.get("supplierUrl") or "")
        buy, in_stock = supplier.get((m.group(1), lead["asin"]) if m else ("shop", key), (None, None))
        sell = uk.get(lead["asin"])
        rec = items.setdefault(key, {"passing": False, "alerts": 0})
        rec.update({"title": lead.get("title"), "asin": lead["asin"], "store": lead.get("store"), "status": st.get("status"),
                    "supplierUrl": lead.get("supplierUrl"), "origBuy": lead["buy"], "origSell": lead["sell"],
                    "origProfit": lead.get("profit"), "checked": now})
        _note_stock(rec, counts.get(key), now)
        if in_stock is None or sell is None:
            rec.update({"note": "couldn't check this round", "inStock": None})
            continue
        fees = max(0.0, float(lead["sell"]) - float(lead["buy"]) - float(lead.get("profit") or 0))
        if buy and in_stock:
            new_fees = fees * (sell / float(lead["sell"]))
            profit = round(sell - buy - new_fees, 2)
            roi = round(profit / buy * 100, 1)
        else:
            profit = roi = None
        # a shop page far under the lead's price is usually another size (Perfumesclub £18.90 vs a £40.07 lead): shown, never alerted
        suspect = bool(not m and buy and buy < float(lead["buy"]) * SUSPECT_PRICE)
        passing = bool(not suspect and in_stock and buy and profit is not None and profit >= MIN_PROFIT and roi >= (MIN_ROI_OVER_70 if buy > 70 else MIN_ROI))
        rec.update({"inStock": in_stock, "buy": buy, "sell": sell, "profit": profit, "roi": roi,
                    "note": f"lead was £{lead['buy']}: check the size" if suspect else None})
        status, since = st.get("status"), st.get("watchFrom") or st.get("at")
        if not passing:
            rec["outSeenAt"] = now   # we saw it out of stock or failing the rules (a round we couldn't check never gets here)
        # An OOS mark counts as restocked only once we've seen it out ourselves since the mark. When Amazon's data says
        # in stock but the user marked it OOS, the user's mark wins: Amazon EU shows stock it won't deliver to the UK
        # (blades: Ninja knives, Trend saw blades, 15 Nov 2026 false pop-ups).
        restocked = status == "oos" and passing and (rec.get("outSeenAt") or "") >= (st.get("at") or "")
        if passing and not rec.get("passing") and (status != "oos" or restocked):   # alert once per restock
            rec["alerts"] = rec.get("alerts", 0) + 1
            rec["alertedAt"] = now
            alerts.append((lead, buy, sell, profit, roi))
        rec["passing"] = passing
        if restocked or status == RESTOCKED:   # OOS -> back in Profit leads, and back again if it drops out
            numbers = {"buy": buy, "sell": sell, "profit": profit, "roi": roi, "checked": now}
            moves[key] = (status, st.get("at"),
                          {"status": RESTOCKED, "at": st["at"] if status == RESTOCKED else now, "lead": lead, "watchFrom": since, "now": numbers}
                          if passing else {"status": "oos", "at": now, "lead": lead, "watchFrom": since})
    moved = update_statuses(moves) if moves else []
    state["moved"] = {"at": now, "backInLeads": [k for k in moved if moves[k][0] == "oos"],
                      "backToOos": [k for k in moved if moves[k][2]["status"] == "oos"]}
    keep = {k for k, _, _ in watch}
    state["items"] = {k: v for k, v in items.items() if k in keep}
    state["lastRun"], state["skipped"], state["errors"] = now, None, errors
    STATE.write_text(json.dumps(state, indent=1, ensure_ascii=False), encoding="utf-8")
    _send_alerts(alerts)
    return state


def summary():
    s = _load()
    return {"lastRun": s.get("lastRun"), "skipped": s.get("skipped"), "errors": s.get("errors"), "items": s.get("items", {})}


if __name__ == "__main__":
    s = run()
    print("run", s.get("lastRun"), "| skipped:", s.get("skipped"), "| errors:", s.get("errors"))
    print("moved:", s.get("moved"))
    for k, v in s.get("items", {}).items():
        print(f"{v['status']:6} {('IN ' if v.get('inStock') else 'OOS') if v.get('inStock') is not None else '?  '} "
              f"{(v.get('title') or '')[:40]:40} buy £{v.get('buy')} (was £{v['origBuy']}) sell £{v.get('sell')} "
              f"profit £{v.get('profit')} roi {v.get('roi')} {'PASS' if v.get('passing') else ''} {v.get('note') or ''}")
