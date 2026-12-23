"""Email evidence for prep problems: search every connected inbox for an order number (or product words) and sort what
comes back into cancelled / delayed / dispatched / delivered / refunded / ordered. Read only (BODY.PEEK).

Gmail inboxes use X-GM-RAW over All Mail (one cheap server-side search); other providers use IMAP TEXT search on INBOX.
Used by prep.py (Prep page) and by hand: python prep_emails.py 2509927 "Yealink W76P".
"""
import email
import email.utils
import imaplib
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import important

KINDS = [  # first match wins, so the most decisive wording comes first
    # "Payment declined: update your information" mentions cancelling but is only the user swapping cards (ignored)
    ("payment", r"payment (method )?(was |has been )?(declined|failed)|update your (payment|information)"),
    ("delayed", r"^(despatch|dispatch) issue"),
    ("cancelled", r"cancel+ed|cancel+ation|order (has been )?void|we('ve| have) cancel+ed|unable to fulfil|could not be fulfilled"),
    ("refunded", r"refund(ed)? (issued|processed|has been)|we('ve| have) refunded|your refund"),
    ("ordered", r"^ordered:|order (confirm|received|placed)|thank(s| you) for your order|we('ve| have) received your order"),
    ("delivered", r"^delivered:|has been delivered|was delivered|left (it|your parcel) (at|with|in)|signed for"),
    ("delayed", r"delay(ed)?|back.?order|out of stock|running late|taking longer|revised delivery|new delivery date|sorry.{0,40}(late|delay)|on hold"),
    ("dispatched", r"^(shipped|dispatched):|dispatched|shipped|on (its|it's) way|out for delivery|despatched|has left (our|the) warehouse"),
]
# the body only counts as cancelled when it says the order or an item was: an Amazon promo email's "autorenews (unless
# cancelled)" marked a delivered Lenovo order as cancelled (1 Nov 2026), and shops print "cancellation policy" on receipts
BODY_CANCELLED = (r"\b(orders?|items?|item\(s\)|products?|purchase)\b[^.!?]{0,60}\b(been|was|were|is|are|as)\s+cancel+ed"
                  r"|cancel+ed\s+(your\s+|the\s+|this\s+)?(order|item|product|purchase)"
                  r"|we('ve| have) cancel+ed|cancel+ation\s+(of|for)\s+(your\s+|the\s+|this\s+)?order|order\s+cancel+ation"
                  r"|order (has been )?void|unable to fulfil|could not be fulfilled")
# the email body only decides when the subject says nothing; order confirmations talk about future delivery, so
# body matches never count as "delivered"
BODY_KINDS = [("cancelled", BODY_CANCELLED) if k[0] == "cancelled" else k for k in KINDS if k[0] != "delivered"]
KIND_RX = [(k, re.compile(rx, re.I)) for k, rx in KINDS]
BODY_RX = [(k, re.compile(rx, re.I)) for k, rx in BODY_KINDS]
IF_CLAUSE = re.compile(r"\b(if|when|once|unless|until|should)\b[^.!?]{0,60}", re.I)   # "if your order is cancelled..." hasn't happened


def classify(subject, body=""):
    for k, rx in KIND_RX:
        if rx.search(subject.strip()):
            return k
    body = IF_CLAUSE.sub(" ", body)
    for k, rx in BODY_RX:
        if rx.search(body):
            return k
    return "other"


def _search_one(acc, terms, since_days):
    addr, pw, host = acc
    gm = "gmail" in host
    out = {t: [] for t in terms}
    M = imaplib.IMAP4_SSL(host, 993, timeout=40)
    try:
        M.login(addr, pw)
        M.select('"[Gmail]/All Mail"' if gm else "INBOX", readonly=True)
        since = (datetime.now() - timedelta(days=since_days)).strftime("%d-%b-%Y")
        for t in terms:
            q = t.replace('"', "")
            if gm:
                typ, data = M.uid("search", None, "X-GM-RAW", f'"\\"{q}\\" newer_than:{since_days}d"')
            else:
                typ, data = M.uid("search", None, f'(SINCE "{since}" TEXT "{q}")')
            uids = ((data[0] or b"").split() if data else [])[-15:]
            for u in uids:
                typ, md = M.uid("fetch", u, "(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE)] BODY.PEEK[TEXT]<0.6000>)")
                head = text = b""
                for p in (md or []):   # each part says which section it is; providers return them in any order
                    if isinstance(p, tuple):
                        if b"HEADER" in p[0].upper():
                            head = p[1]
                        elif b"TEXT" in p[0].upper():
                            text = p[1]
                if not head:
                    continue
                h = email.message_from_bytes(head)
                body = text.decode("utf-8", "ignore")
                body = re.sub(r"<[^>]+>", " ", re.sub(r"=\r?\n", "", body))
                subject = important._dec(h.get("Subject")) or ""
                try:
                    when = email.utils.parsedate_to_datetime(h.get("Date")).strftime("%Y-%m-%d %H:%M")
                except Exception:
                    when = ""
                name, faddr = email.utils.parseaddr(important._dec(h.get("From")))
                if not subject and not when:
                    continue
                out[t].append({"account": addr, "date": when, "from": name or faddr, "subject": subject[:140],
                               "kind": classify(subject, body[:3000])})
    finally:
        try:
            M.logout()
        except Exception:
            pass
    return out


def search(terms, since_days=120):
    """{term: [emails newest first]} across every connected inbox; duplicates (forwarded copies) collapse."""
    terms = [t for t in dict.fromkeys(terms) if t and len(t) >= 4]
    found = {t: [] for t in terms}
    errors = []

    def one(acc):
        try:
            return _search_one(acc, terms, since_days), None
        except Exception as e:
            return {}, f"{acc[0]}: {str(e)[:120]}"

    with ThreadPoolExecutor(max_workers=4) as ex:
        for got, err in ex.map(one, important.imap_accounts()):
            if err:
                errors.append(err)
            for t, rows in got.items():
                found[t] += rows
    for t in found:
        seen, uniq = set(), []
        for r in sorted(found[t], key=lambda r: r["date"], reverse=True):
            k = (r["subject"].lower(), r["date"][:13])
            if k not in seen:
                seen.add(k)
                uniq.append(r)
        found[t] = uniq
    return found, errors


RANK = ["cancelled", "refunded", "delivered", "delayed", "dispatched", "ordered", "other"]


def verdict(rows):
    """One status for an order from its emails: cancelled/refunded beat everything, then delivered, delayed, dispatched."""
    kinds = {r["kind"] for r in rows}
    for k in RANK:
        if k in kinds:
            return k
    return "no emails"


if __name__ == "__main__":
    res, errs = search(sys.argv[1:])
    for t, rows in res.items():
        print(f"== {t}: {verdict(rows)} ({len(rows)} emails)")
        for r in rows[:6]:
            print(f"   {r['date']} [{r['kind']}] {r['from'][:24]} | {r['subject'][:90]}")
    if errs:
        print("errors:", errs)
