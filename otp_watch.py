"""Delivery OTP watcher: finds Amazon / DPD (and other carrier) delivery codes in your inboxes,
shows them on the dashboard and posts them to YOUR OWN Discord channel via a webhook.

Uses the same read-only Gmail IMAP logins as the Important tab (GMAIL_1, GMAIL_2 in .env),
plus iCloud (ICLOUD_1=you@icloud.com|app-specific-password), because iCloud forwarding is unreliable.
.env:  OTP_WEBHOOK_URL=https://discord.com/api/webhooks/...   (a channel in your own server)
Test:  python otp_watch.py
"""
import email
import email.utils
import imaplib
import json
import re
import threading
import urllib.request
from datetime import datetime, timedelta, timezone
from html import unescape
from pathlib import Path

import important
from spapi import load_env, uk_now, uk_offset

ROOT = Path(__file__).parent
STATE = ROOT / "otp_state.json"
LOOKBACK_DAYS = 3

CARRIER_TERMS = ["amazon", "dpd", "evri", "hermes", "royalmail", "parcelforce", "dhl", "yodel", "ups.com", "fedex", "inpost"]
# Who the parcel is for, from the delivery town in the email
_ENV = load_env()
PREP_TOWN = _ENV.get("PREP_TOWN", "Prepton")        # town of the prep centre
HOME_TOWN = _ENV.get("HOME_TOWN", "Hometown")       # town of your own delivery address
RECIPIENT_NAME = _ENV.get("RECIPIENT_NAME", "")     # name on the parcel label, used to spot other towns
DESTINATIONS = [("Prep", re.compile(rf"\b{re.escape(PREP_TOWN)}\b", re.I)), ("Me", re.compile(rf"\b{re.escape(HOME_TOWN)}\b", re.I))]
TOWN_RE = re.compile(rf"\b({re.escape(PREP_TOWN)}|{re.escape(HOME_TOWN)})\b", re.I)
CARRIER_SENDERS = re.compile(r"amazon|dpd|evri|hermes|royalmail|royal mail|parcelforce|ups\.com|dhl|yodel|fedex|inpost", re.I)
SUBJECT_HINT = re.compile(r"one[- ]time password|delivery (code|pin|password)|security code|\bpin\b|\botp\b|code (is )?required|password is required", re.I)
# Amazon EU (A2A orders delivered to prep) write in their own language: on 21 Oct 2026 an Amazon.de code ("In Zustellung",
# "Dein Einmalpasswort lautet 254101") was skipped because only English subjects and phrases were recognised
EU_DELIVERY = re.compile(r"zustellung|zugestellt|lieferung|ankunft|livraison|livr[ée]|en cours de|consegna|in arrivo|"
                         r"en reparto|reparto|entrega|llega|einmal(passwort|kennwort|code)|mot de passe|password monouso|contrase[ñn]a", re.I)
CODE_PATTERNS = [
    re.compile(r"one[- ]time password is[:\s]*([0-9]{4,8})", re.I),
    re.compile(r"einmal(?:passwort|kennwort|code)\s*(?:lautet|ist|:)?\s*([0-9]{4,8})", re.I),                    # Amazon.de
    re.compile(r"mot de passe (?:à usage unique|unique)\s*(?:est|:)?\s*([0-9]{4,8})", re.I),                    # Amazon.fr
    re.compile(r"(?:password monouso|codice (?:di consegna|otp|monouso))\s*(?:è|e|:)?\s*([0-9]{4,8})", re.I),     # Amazon.it
    re.compile(r"(?:contrase[ñn]a de un solo uso|c[óo]digo de entrega)\s*(?:es|:)?\s*([0-9]{4,8})", re.I),        # Amazon.es
    re.compile(r"(?:delivery|security|one[- ]time|parcel|safe ?place)\s*(?:code|pin|password|passcode)\s*(?:is|:)?\s*([0-9]{4,8})", re.I),
    re.compile(r"(?:give|show|provide|tell) (?:the|your) driver (?:this|the|your)? ?(?:code|pin)[^0-9]{0,30}([0-9]{4,8})", re.I),
]
TODAY_DELIVERY = re.compile(r"out for delivery|arriving today|arriving now|delivered today|due today|on its way today|driver|"
                            r"one[- ]time password|delivery (code|pin)|code (is )?required|in zustellung|zustellung heute|einmalpasswort|"
                            r"en cours de livraison|livraison en cours|livraison aujourd|ankunft heute|in consegna|consegna oggi|arriva oggi|en reparto|llega hoy|entrega hoy", re.I)
FALLBACK_CODE = re.compile(r"(?:password|passwort|kennwort|passcode|\bcode\b|\bpin\b|clave|contrase[ñn]a|codice|mot de passe|\bcodigo|\bcódigo)"
                           r"[^0-9]{0,40}?\b([0-9]{6})\b", re.I)
# Second net: emails found by a code phrase in their TEXT, whoever sent them (a courier missing from CARRIER_TERMS)
TEXT_TERMS = ["one-time password", "Einmalpasswort", "delivery pin", "delivery code", "mot de passe", "password monouso",
              "contraseña de un solo uso", "codice di consegna"]


def _text_nodes(msg):
    """Visible text of the email, built from HTML text nodes (Amazon puts the code only in the HTML)."""
    html, plain = "", ""
    for part in msg.walk():
        ct = part.get_content_type()
        if part.get_content_maintype() == "multipart":
            continue
        try:
            payload = part.get_payload(decode=True)
            if payload is None:
                continue
            text = payload.decode(part.get_content_charset() or "utf-8", "ignore")
        except Exception:
            continue
        if ct == "text/html" and not html:
            h = re.sub(r"<(style|script)[^>]*>.*?</\1>", " ", text, flags=re.S | re.I)
            nodes = [re.sub(r"[͏‌­\xa0​]+", " ", unescape(n)).strip() for n in re.findall(r">([^<]+)<", h)]
            html = " ".join(n for n in nodes if n)
        elif ct == "text/plain" and not plain:
            plain = text
    return " ".join((html + " " + plain).split())


def extract(msg, any_sender=False):
    """any_sender: the email was found by a code phrase in its text (second net), so the sender needn't be a known carrier."""
    subject = important._dec(msg.get("Subject"))
    sender_name, sender = email.utils.parseaddr(important._dec(msg.get("From")))
    if not any_sender and not (CARRIER_SENDERS.search(sender) or CARRIER_SENDERS.search(sender_name)):
        return None
    # only "on its way today / code needed" emails: order confirmations, cancellations and newsletters quote other numbers
    today_delivery = TODAY_DELIVERY.search(subject) and not re.search(r"order (confirm|cancel)|bestellbest|thanks for your order|newsletter", subject, re.I)
    if any_sender and not today_delivery:
        return None
    text = _text_nodes(msg)
    code, uncertain = None, False
    for pat in CODE_PATTERNS:
        m = pat.search(text)
        if m:
            code = m.group(1)
            break
    if not code and today_delivery:
        # Safety net (21 Oct 2026, user: "nothing can be missed"): new wording or a new language. A 6-digit number
        # shortly after a code word is posted as "check this", and a delivery that says a code is needed but shows
        # none is posted too, so the user opens the email instead of the code silently not appearing.
        m = FALLBACK_CODE.search(text)
        if m:
            code, uncertain = m.group(1), True
        elif important.OTP_NEEDED.search(f"{subject} {text[:3000]}"):
            code, uncertain = "see email", True
    if not code:
        return None
    carrier = "Amazon" if re.search(r"amazon", sender, re.I) else "DPD" if re.search(r"dpd", sender, re.I) else (sender_name or sender.split("@")[-1])
    window = re.search(r"arriving (today|tomorrow)\s+([0-9]{1,2}(?::[0-9]{2})?\s*[ap]m\s*[-–]\s*[0-9]{1,2}(?::[0-9]{2})?\s*[ap]m)", text, re.I) \
        or re.search(r"(today|tomorrow)[^.]{0,40}?between\s*([0-9:]{4,5}\s*[-–]\s*[0-9:]{4,5})", text, re.I)
    order = re.search(r"order\s*#?\s*([0-9]{3}-[0-9]{7}-[0-9]{7})", text, re.I) or re.search(r"\b([0-9]{3}-[0-9]{7}-[0-9]{7})\b", text)
    parcel = re.search(r"parcel(?: number)?:?\s*([0-9 ]{10,20})", text, re.I)
    item = re.search(r"\*\s*(.{5,90}?)\s+Quantity", text) or \
        re.search(r"(?:lautet|est|è|es)\s*[0-9]{4,8}\s+(.{5,90}?)\s+(?:Menge|Quantit[éà]|Cantidad)", text) or re.search(r"Track package\s+(?:Your one-time password is\s*[0-9]+\s*)?(.{5,90}?)\s+Quantity", text)
    town = TOWN_RE.search(text) or (RECIPIENT_NAME and re.search(rf"{re.escape(RECIPIENT_NAME)}\s*[–-]\s*([A-Z][A-Z ]{{2,30}})\b", text))
    dest = next((name for name, pat in DESTINATIONS if pat.search(text)), "Unknown")
    return {
        "code": code, "uncertain": uncertain, "carrier": carrier, "subject": subject[:160],
        "window": " ".join(x for x in (window.groups() if window else ()) if x) or None,
        "order": order.group(1) if order else None, "parcel": parcel.group(1).strip() if parcel else None,
        "item": item.group(1).strip(" *") if item else None, "town": town.group(1).strip().title() if town else None,
        "dest": dest,
        "to": email.utils.parseaddr(important._dec(msg.get("To")))[1],
    }


def _received(msg):
    try:
        d = email.utils.parsedate_to_datetime(msg.get("Date")).astimezone(timezone.utc)
        return (d + uk_offset(d)).replace(tzinfo=None)
    except Exception:
        return datetime.now()


_SEEN = {}   # addr -> {"validity": UIDVALIDITY, "items": {uid: code info or None}}: each email is downloaded once
_seen_lock = threading.Lock()


def _cached(addr):
    with _seen_lock:
        return [dict(v) for v in ((_SEEN.get(addr) or {}).get("items") or {}).values() if v]


def scan():
    """Runs every 90 s, so it only downloads emails it hasn't read before (remembered by IMAP UID). Re-downloading every
    courier email in 7 inboxes each time made Gmail throttle the main inbox (16 Oct 2026: 'The read operation timed out')."""
    since = (datetime.now() - timedelta(days=LOOKBACK_DAYS)).strftime("%d-%b-%Y")

    def one(acc):
        addr, pw, host = acc
        try:
            M = imaplib.IMAP4_SSL(host, 993, timeout=60)
        except Exception:
            return _cached(addr)
        try:
            M.login(addr, pw)
            M.select("INBOX", readonly=True)
            validity = str((M.response("UIDVALIDITY")[1] or [b""])[0])
            uids = set()
            for term in CARRIER_TERMS:  # server-side search by carrier, so busy inboxes don't hide codes
                typ, data = M.uid("search", None, f'(SINCE "{since}" FROM "{term}")')
                uids.update(u.decode() for u in ((data[0] or b"").split() if data and data[0] else []))  # iCloud answers [None] when nothing matches
            text_uids = set()
            since2 = (datetime.now() - timedelta(days=2)).strftime("%d-%b-%Y")
            for term in TEXT_TERMS:     # second net: a code phrase anywhere in the email, any sender
                try:
                    typ, data = M.uid("search", "UTF-8", "SINCE", since2, "TEXT", term.encode("utf-8")) if not term.isascii() \
                        else M.uid("search", None, f'(SINCE "{since2}" TEXT "{term}")')
                    text_uids.update(u.decode() for u in ((data[0] or b"").split() if data and data[0] else []))
                except Exception:
                    pass
            uids |= text_uids
            with _seen_lock:
                cache = _SEEN.get(addr) or {}
                if cache.get("validity") != validity:
                    cache = {"validity": validity, "items": {}}
                known = dict(cache["items"])
            for u in sorted(uids - known.keys(), key=int):
                typ, hdr = M.uid("fetch", u, "(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT)])")
                h = next((p[1] for p in (hdr or []) if isinstance(p, tuple)), b"").decode("utf-8", "ignore")
                h = important._dec(h)
                if u not in text_uids and (not CARRIER_SENDERS.search(h) or not (SUBJECT_HINT.search(h) or EU_DELIVERY.search(h) or re.search(r"arriving|out for delivery|deliver", h, re.I))):
                    known[u] = None
                    continue
                typ, md = M.uid("fetch", u, "(BODY.PEEK[])")
                raw = next((p[1] for p in (md or []) if isinstance(p, tuple)), b"")
                if not raw:
                    continue
                msg = email.message_from_bytes(raw)
                info = extract(msg, any_sender=u in text_uids)
                if info:
                    info["id"] = (msg.get("Message-ID") or f"{addr}-{u}").strip()
                    info["received"] = _received(msg).isoformat(timespec="minutes")
                    info["account"] = addr
                known[u] = info or None
            with _seen_lock:
                _SEEN[addr] = {"validity": validity, "items": {u: known[u] for u in uids if u in known}}
            return [dict(known[u]) for u in uids if known.get(u)]
        except Exception:
            return _cached(addr)   # one slow or broken inbox must not stop codes from the others, or hide its known codes
        finally:
            try:
                M.logout()
            except Exception:
                pass

    from concurrent.futures import ThreadPoolExecutor
    found = []
    with ThreadPoolExecutor(max_workers=6) as ex:   # all inboxes at once; map keeps .env order for de-duplication
        for got in ex.map(one, important.imap_accounts()):
            found += got
    uniq = {}
    for f in found:  # same email via two inboxes (forwarding) -> once
        uniq.setdefault(f["id"], f)
    return sorted(uniq.values(), key=lambda x: x["received"], reverse=True)


def _load_state():
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except Exception:
        return None


def post_discord(webhook, c):
    when = f" · {c['window']}" if c.get("window") else ""
    fields = [{"name": "Code", "value": f"**`{c['code']}`**", "inline": True},
              {"name": "Carrier", "value": c["carrier"], "inline": True}]
    if c.get("window"):
        fields.append({"name": "Delivery", "value": c["window"], "inline": True})
    for k, label in (("item", "Item"), ("order", "Order"), ("parcel", "Parcel"), ("town", "Deliver to"), ("to", "Sent to")):
        if c.get(k):
            fields.append({"name": label, "value": str(c[k])[:200], "inline": k in ("order", "town", "parcel")})
    who = {"Prep": f"🏭 **PREP ({PREP_TOWN})**", "Me": f"🏠 **YOU ({HOME_TOWN})**"}.get(c.get("dest"), "❓ **Check address**")
    colour = {"Prep": 0xFFC857, "Me": 0x4FF0B4}.get(c.get("dest"), 0x8B7BFF)
    tip = "paste this code into your prep ticket" if c.get("dest") == "Prep" else "for your own delivery"
    warn = "⚠️ **CHECK THIS EMAIL**: I couldn't read the code for sure · " if c.get("uncertain") else ""
    payload = {
        "content": f"{warn}{who} · 📦 {c['carrier']} delivery code: **{c['code']}**{when}",
        "embeds": [{"title": c["subject"][:250], "color": colour, "fields": fields,
                    "footer": {"text": f"Command Centre · {tip}"}}],
        "allowed_mentions": {"parse": []},
    }
    req = urllib.request.Request(webhook, data=json.dumps(payload).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "User-Agent": "CommandCentre/1.0"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.status in (200, 204)


def merge_same_code(codes):
    """Amazon gives every parcel in one delivery the same code: show and post each code once, listing all its items."""
    groups = {}
    for c in codes:   # codes arrive newest first, so the first one seen becomes the card
        k = (c["carrier"], c["code"], c.get("dest"))
        g = groups.get(k)
        if not g:
            groups[k] = dict(c, id=f"code:{c['carrier']}:{c['code']}:{c.get('dest')}", members=[c["id"]],
                             items=[c["item"]] if c.get("item") else [], orders=[c["order"]] if c.get("order") else [])
            continue
        g["members"].append(c["id"])
        if c.get("item") and c["item"] not in g["items"]:
            g["items"].append(c["item"])
        if c.get("order") and c["order"] not in g["orders"]:
            g["orders"].append(c["order"])
        g["window"] = g.get("window") or c.get("window")
    out = []
    for g in groups.values():
        n = len(g["items"]) or len(g["members"])
        g["parcels"] = n
        g["item"] = " · ".join(g["items"][:4]) + (f" · +{len(g['items']) - 4} more" if len(g["items"]) > 4 else "") if g["items"] else g.get("item")
        g["order"] = ", ".join(g["orders"][:4]) + (f" +{len(g['orders']) - 4}" if len(g["orders"]) > 4 else "") if g["orders"] else g.get("order")
        if n > 1:
            g["subject"] = f"{n} parcels, one code · {g['subject']}"[:160]
        out.append(g)
    return sorted(out, key=lambda x: x["received"], reverse=True)


def build():
    if not important.imap_accounts():
        return {"configured": False}
    codes = merge_same_code(scan())
    state = _load_state()
    webhook = load_env().get("OTP_WEBHOOK_URL", "")
    webhook = webhook if webhook.startswith("https://discord.com/api/webhooks/") else ""
    errors, posted_now = [], []
    if state is None:
        # first run: remember what's already there, don't spam old codes
        state = {"posted": [c["id"] for c in codes]}
    elif webhook:
        for c in reversed(codes):
            if c["id"] not in state["posted"] and any(m in state["posted"] for m in c.get("members", [])):
                state["posted"].append(c["id"])   # one of its parcels was already posted before merging existed
                continue
            if c["id"] not in state["posted"]:
                try:
                    if post_discord(webhook, c):
                        state["posted"].append(c["id"])
                        posted_now.append(c["code"])
                except Exception as e:
                    errors.append(f"Discord post failed: {e}")
    state["posted"] = state["posted"][-300:]
    STATE.write_text(json.dumps(state, indent=1), encoding="utf-8")
    today = uk_now().date().isoformat()
    for c in codes:
        c["today"] = c["received"][:10] == today
        c["posted"] = c["id"] in state["posted"]
    return {"configured": True, "updated": uk_now().strftime("%H:%M"), "webhook": bool(webhook), "errors": errors,
            "postedNow": posted_now, "codes": codes[:20]}


if __name__ == "__main__":
    d = build()
    print({k: v for k, v in d.items() if k != "codes"})
    for c in d.get("codes", []):
        masked = c["code"][:1] + "•" * (len(c["code"]) - 1)
        print(c["received"], c["carrier"], masked, "|", c.get("window"), "|", (c.get("item") or "")[:40], "|", c.get("order"), "|", c.get("town"), "|", c.get("to"))
