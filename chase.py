"""Chase a supplier from a Purchases card (user, 18 Oct 2026).

Chase on a card -> draft(): an email written for that card's problem, addressed to the shop's real support address
(Reply-To / From of the order's own emails, a support address the VAT chaser found, never a no-reply), from the inbox
the order was placed on and threaded under the shop's latest email. The user reads / edits it and presses Send ->
send(): sends it, appends "Chased <shop> <date>" to the card's note and logs it in chase_log.json.
watch() (server, every 30 min) notes the shop's first reply; the card then says "Replied", and with no reply after
3 working days it offers "Chase again". Important.py shows the shop's reply as "Reply to your chase".
Amazon orders can't be emailed: draft() returns the order's help link and the wording to paste instead.
"""
import email
import email.utils
import imaplib
import json
import re
import smtplib
import ssl
import time
from datetime import date, datetime, timedelta, timezone
from email.message import EmailMessage
from pathlib import Path

from spapi import load_env

ROOT = Path(__file__).parent
LOG = ROOT / "chase_log.json"
MAIL_CACHE = ROOT / "purchases_mail_cache.json"
VAT_STATE = ROOT / "vat_invoices_state.json"
NOREPLY = re.compile(r"no[-._]?reply|donotreply|do-not-reply|mailer-daemon|bounce|notifications?@|automated|confirmation@|"
                     r"orders?@|dispatch@|despatch@|shipping@|marketing|newsletter|info@e\.|@(e|em|email|mail|mailer|news|send)\.", re.I)
SUPPORT = re.compile(r"support|service|help|care|customer|enquir|hello|contact|sales|orders?", re.I)
OWNER_NAME = load_env().get("OWNER_NAME", "Your Name")
SIGN = "Kind Regards,\n" + OWNER_NAME
SLD = {"co.uk", "org.uk", "ltd.uk", "plc.uk", "me.uk", "com.au"}


def _domain(addr):
    d = (addr or "").split("@")[-1].lower().strip(">. ")
    parts = d.split(".")
    return ".".join(parts[-3:]) if len(parts) >= 3 and ".".join(parts[-2:]) in SLD else ".".join(parts[-2:])


def load():
    try:
        return json.loads(LOG.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save(log):
    LOG.write_text(json.dumps(log, indent=1, ensure_ascii=False), encoding="utf-8")


def _accounts():
    import important
    return {a.lower(): (a, pw, host) for a, pw, host in important.imap_accounts()}


def _order_mails(card):
    """The order's own emails we already read (Message-ID -> parsed event): which inbox, which shop, threading."""
    try:
        cache = json.loads(MAIL_CACHE.read_text(encoding="utf-8"))
    except Exception:
        return []
    order = (card.get("order") or "").strip()
    if not order:
        return []
    return sorted(((mid, v) for mid, v in cache.items() if (v.get("order") or "") == order), key=lambda x: x[1].get("at") or "")


def _headers(acc, mids):
    """From / Reply-To of the order's emails, read straight from the inbox (read only)."""
    addr, pw, host = acc
    out = []
    M = imaplib.IMAP4_SSL(host, 993, timeout=40)
    try:
        M.login(addr, pw)
        M.select('"[Gmail]/All Mail"' if "gmail" in host else "INBOX", readonly=True)
        for mid in mids[-6:]:
            typ, d = M.uid("search", None, f'(HEADER Message-ID "{mid.strip("<>")}")')
            uids = (d[0] or b"").split() if d else []
            if not uids:
                continue
            typ, md = M.uid("fetch", uids[-1], "(BODY.PEEK[HEADER.FIELDS (FROM REPLY-TO SUBJECT MESSAGE-ID)])")
            h = email.message_from_bytes(md[0][1])
            out.append({"mid": mid, "from": email.utils.parseaddr(h.get("From") or "")[1].lower(),
                        "replyTo": email.utils.parseaddr(h.get("Reply-To") or "")[1].lower(), "subject": h.get("Subject") or ""})
    finally:
        try:
            M.logout()
        except Exception:
            pass
    return out


def _contact(card, heads):
    """Best support address: a Reply-To / From on the shop's own emails that isn't a no-reply, preferring support-type
    names, then a contact the VAT chaser already found for this order."""
    cands = []
    for h in heads:
        for a in (h["replyTo"], h["from"]):
            if a and "@" in a and not NOREPLY.search(a) and a not in cands:
                cands.append(a)
    try:
        for o in (json.loads(VAT_STATE.read_text(encoding="utf-8")).get("orders") or {}).values():
            if o.get("order") == card.get("order") and o.get("contact") and o["contact"] not in cands and not NOREPLY.search(o["contact"]):
                cands.append(o["contact"])
    except Exception:
        pass
    cands.sort(key=lambda a: (not SUPPORT.search(a.split("@")[0]), len(a)))
    return cands[0] if cands else ""


def _nice(d):
    try:
        x = datetime.fromisoformat((d or "")[:10])
        return f"{x.day} {x.strftime('%B')}"
    except Exception:
        return d or ""


def _short(title, n=70):
    t = re.sub(r"\s+", " ", title or "").strip()
    return t if len(t) <= n else t[:n].rsplit(" ", 1)[0]


def _situation(card):
    """Which shop problem the chase is about, from the card's flags (first match wins). (None, "") when the flags are
    for prep or Invenno, not the shop ("Delivered 6 Oct but not booked in: ask prep", "close the parcel")."""
    texts = [p["text"] for p in card.get("problems") or []] + [p["text"] for p in card.get("doneProblems") or []]
    for t in texts:
        if re.search(r"cancelled but charged|no refund", t, re.I):
            return "refund", t
        if re.search(r"\d+ missing", t, re.I):
            return "short", t
        if re.search(r"delayed", t, re.I):
            return "delayed", t
        if re.search(r"shipped .*check tracking|not delivered after", t, re.I) and (card.get("events") or {}).get("shipped"):
            return "transit", t
        if re.search(r"no dispatch|not delivered after|: chase ", t, re.I):
            return "status", t
    return None, ""


def chaseable(card):
    """Show the Chase button: a shop problem on a card from a real shop (not an Invenno-only purchase)."""
    return bool(_situation(card)[0]) and (card.get("source") or "Invenno") != "Invenno"


def _compose(card, kind, followup=None):
    ev = card.get("events") or {}
    order, qty, title = card.get("order") or "", card.get("qty") or 1, _short(card.get("title"))
    what = f"{qty} x {title}"
    placed = _nice(card.get("orderedAt"))
    trk = ", ".join((card.get("tracking") or [])[:2])
    if kind == "refund":
        amt = (card.get("payment") or {}).get("amount") or card.get("total")
        topic, ask = "refund", (f"Order {order} ({what}) was cancelled on {_nice(ev.get('cancelled'))} but the payment"
                                f"{f' of £{amt:,.2f}' if isinstance(amt, (int, float)) else ''} hasn't been refunded yet. "
                                "Please could you refund it to the original payment card rather than as account credit?")
    elif kind == "short":
        rec = (card.get("portal") or {}).get("received") or (card.get("inv") or {}).get("received") or 0
        topic, ask = "missing items", (f"Order {order} was for {what} but only {rec} arrived at our warehouse. Could you look into "
                                       f"the missing {max(qty - rec, 1)}{f' (tracking {trk})' if trk else ''} and either send them or refund them?")
    elif kind == "delayed":
        topic, ask = "delivery update", (f"I placed order {order} ({what}) on {placed} and was told there was a delay. Is there an update "
                                         "or a new dispatch date? If it can't be fulfilled please cancel it and refund the original payment card.")
    elif kind == "transit":
        topic, ask = "not arrived", (f"Order {order} ({what}) was dispatched on {_nice(ev.get('shipped'))}{f' (tracking {trk})' if trk else ''} "
                                     "but it still hasn't arrived. Could you check with the courier and let me know where it is?")
    else:
        topic, ask = "dispatch update", (f"I placed order {order} ({what}) on {placed} but haven't had a dispatch confirmation yet. "
                                         "Could you let me know the status of the order and when it will be dispatched?")
    shop = card.get("source") or "there"
    if followup:
        subject = followup["subject"] if followup["subject"].lower().startswith("re:") else "Re: " + followup["subject"]
        body = f"Hi {shop} team,\n\nJust following up on my email from {_nice(followup['at'])} about order {order}. {ask}\n\n{SIGN}"
    else:
        subject = f"Order {order}: {topic}"
        body = f"Hi {shop} team,\n\n{ask}\n\n{SIGN}"
    return subject, body


def draft(card, followup=False):
    """What the preview shows: {to, from, fromOptions, subject, body, kind, threadId, note} or {amazon: {...}}."""
    source = card.get("source") or ""
    kind, why = _situation(card)
    kind = kind or "status"
    if source.startswith("Amazon"):
        subject, body = _compose(card, kind)
        text = body.split("\n\n", 1)[1].rsplit("\n\n", 1)[0]
        return {"amazon": {"link": card.get("link") or "https://www.amazon.co.uk/gp/css/order-history", "text": text,
                           "seller": None if source.startswith("Amazon") else source}, "kind": kind, "why": why}
    accs = _accounts()
    mails = _order_mails(card)
    placed_on = next((v["account"] for _, v in mails if v.get("kind") == "ordered" and v.get("account")), None) \
        or (mails[-1][1].get("account") if mails else None)
    sender = (placed_on or "").lower() if (placed_on or "").lower() in accs else "business@example.com"
    heads = []
    if placed_on and placed_on.lower() in accs:
        try:
            heads = _headers(accs[placed_on.lower()], [m for m, _ in mails])
        except Exception:
            heads = []
    to = _contact(card, heads)
    prev = (load().get(card["id"]) or [])
    last = prev[-1] if prev else None
    subject, body = _compose(card, kind, followup=last if (followup and last) else None)
    shop_mid = heads[-1]["mid"] if heads else (mails[-1][0] if mails else None)
    note = ("" if to else f"I couldn't find a support address in {card.get('source')}'s emails: type it in. ") + \
           ("" if placed_on else "No order email in your inboxes, so it'll come from the business inbox. ")
    return {"to": to, "from": sender, "fromOptions": sorted(accs), "subject": subject, "body": body, "kind": kind, "why": why,
            "threadId": (last or {}).get("msgid") if followup and last else shop_mid, "note": note.strip()}


def _smtp_send(acc, msg):
    addr, pw, host = acc
    if "gmail" in host:
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, context=ssl.create_default_context(), timeout=60) as s:
            s.login(addr, pw)
            s.send_message(msg)
    elif "privateemail" in host:
        with smtplib.SMTP_SSL("mail.privateemail.com", 465, context=ssl.create_default_context(), timeout=60) as s:
            s.login(addr, pw)
            s.send_message(msg)
        M = imaplib.IMAP4_SSL(host, 993, timeout=40)   # PrivateEmail doesn't keep SMTP sends: copy it to Sent like webmail
        try:
            M.login(addr, pw)
            M.append('"Sent"', r"(\Seen)", imaplib.Time2Internaldate(time.time()), msg.as_bytes())
        finally:
            M.logout()
    else:   # iCloud
        with smtplib.SMTP("smtp.mail.me.com", 587, timeout=60) as s:
            s.starttls(context=ssl.create_default_context())
            s.login(addr, pw)
            s.send_message(msg)


def send(card, to, sender, subject, body, thread_id=None):
    """Send what the user approved in the preview, then log it and note it on the card."""
    to = (to or "").strip()
    if not re.match(r"^[^@\s,;]+@[^@\s,;]+\.[A-Za-z]{2,}$", to):
        raise ValueError("Enter one email address to send to")
    accs = _accounts()
    acc = accs.get((sender or "").lower())
    if not acc:
        raise ValueError(f"{sender} isn't a connected inbox")
    msg = EmailMessage()
    msg["From"] = email.utils.formataddr((OWNER_NAME, acc[0]))
    msg["To"] = to
    msg["Subject"] = subject.strip()[:200]
    msg["Date"] = email.utils.formatdate(localtime=True)
    msg["Message-ID"] = email.utils.make_msgid(domain=acc[0].split("@")[-1])
    if thread_id:
        msg["In-Reply-To"] = thread_id
        msg["References"] = thread_id
    msg.set_content(body.strip() + "\n")
    _smtp_send(acc, msg)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    log = load()
    log.setdefault(card["id"], []).append({"at": now, "to": to, "from": acc[0], "subject": msg["Subject"], "msgid": msg["Message-ID"],
                                           "domain": _domain(to), "order": card.get("order"), "shop": card.get("source")})
    _save(log)
    import purchases
    old = (card.get("userNote") or "").strip()
    line = f"Chased {card.get('source')} {date.today().day} {date.today().strftime('%b')} ({to})"
    saved = purchases.set_note(card["id"], (old + "\n" if old else "") + line)
    card["userNote"], card["userNoteAt"] = saved["text"], saved["at"]
    apply([card], log)
    return msg["Message-ID"]


def _workdays_since(iso):
    try:
        d = datetime.fromisoformat(iso.replace("Z", "+00:00")).date()
    except Exception:
        return 0
    n, day = 0, d
    while day < date.today():
        day += timedelta(days=1)
        if day.weekday() < 5:
            n += 1
    return n


def apply(cards, log=None):
    """c["chase"] on every chased card: last chase, how many, reply, and whether it's time to chase again."""
    log = load() if log is None else log
    by_order = {}   # a chase is about the order, so every card of that order shows it
    for rows in log.values():
        for r in rows:
            if r.get("order"):
                by_order.setdefault(str(r["order"]), []).append(r)
    for rows in by_order.values():
        rows.sort(key=lambda r: r["at"])
    for c in cards:
        c["chaseable"] = chaseable(c)
        rows = log.get(c["id"]) or by_order.get(str(c.get("order") or ""))
        if not rows:
            c.pop("chase", None)
            continue
        last = rows[-1]
        replied = next((r.get("replyAt") for r in reversed(rows) if r.get("replyAt")), None)
        c["chase"] = {"at": last["at"], "to": last["to"], "shop": last.get("shop"), "count": len(rows), "replyAt": replied,
                      "replySubject": next((r.get("replySubject") for r in reversed(rows) if r.get("replyAt")), None),
                      "again": not replied and _workdays_since(last["at"]) >= 3}


def _answers(r, sender, subject, refs, bulk):
    """Is this email the shop answering chase r (not their newsletter or another order's confirmation)?
    In our thread, or about this order, or from a support-type address without a newsletter header."""
    if r.get("msgid") and r["msgid"].strip("<>") in (refs or ""):
        return True
    if bulk or NOREPLY.search(sender or ""):
        return False
    order = str(r.get("order") or "")
    return bool(order and order in (subject or "")) or bool(re.search(r"support|service|help|care|customer|enquir", (sender or "").split("@")[0], re.I))


def is_reply(sender_addr, received, subject="", refs="", bulk=False):
    """True when this email is a shop answering one of our open chases (received is UK local time, naive)."""
    dom = _domain(sender_addr)
    for rows in load().values():
        for r in rows:
            if r.get("domain") != dom:
                continue
            if r.get("replyAt"):
                # the reply already noted (or a later one in that thread) stays a chase reply when the Important tab
                # re-reads it; without this it vanished from Important once the chase was marked answered (20 Oct 2026)
                if subject and subject == r.get("replySubject"):
                    return True
                continue
            try:
                chased = datetime.fromisoformat(r["at"].replace("Z", "+00:00")).replace(tzinfo=None)
            except Exception:
                continue
            if received >= chased - timedelta(hours=1) and _answers(r, sender_addr, subject, refs, bulk):
                return True
    return False


def watch():
    """Note the first reply to each open chase (read only IMAP search in the inbox it went from)."""
    log, accs, changed = load(), _accounts(), False
    for rows in log.values():
        for r in rows:
            if r.get("replyAt") or not r.get("domain"):
                continue
            acc = accs.get((r.get("from") or "").lower())
            if not acc:
                continue
            addr, pw, host = acc
            try:
                since = datetime.fromisoformat(r["at"].replace("Z", "+00:00"))
                M = imaplib.IMAP4_SSL(host, 993, timeout=40)
                M.login(addr, pw)
                M.select('"[Gmail]/All Mail"' if "gmail" in host else "INBOX", readonly=True)
                typ, d = M.uid("search", None, f'(SINCE "{since.strftime("%d-%b-%Y")}" FROM "{r["domain"]}")')
                import important
                for u in (d[0] or b"").split():
                    typ, md = M.uid("fetch", u, "(BODY.PEEK[HEADER.FIELDS (DATE SUBJECT FROM IN-REPLY-TO REFERENCES LIST-UNSUBSCRIBE PRECEDENCE)])")
                    h = email.message_from_bytes(md[0][1])
                    when = email.utils.parsedate_to_datetime(h.get("Date"))
                    if when.tzinfo is None:
                        when = when.replace(tzinfo=timezone.utc)
                    sender = email.utils.parseaddr(important._dec(h.get("From")))[1].lower()
                    bulk = bool(h.get("List-Unsubscribe")) or (h.get("Precedence") or "").lower() in ("bulk", "list")
                    refs = f"{h.get('In-Reply-To') or ''} {h.get('References') or ''}"
                    if when > since and _answers(r, sender, important._dec(h.get("Subject")), refs, bulk):
                        r["replyAt"] = when.astimezone(timezone.utc).isoformat(timespec="seconds")
                        import important
                        r["replySubject"] = (important._dec(h.get("Subject")) or "")[:140]
                        changed = True
                        break
                M.logout()
            except Exception:
                continue
    if changed:
        _save(log)
    return changed
