"""Important emails: read-only IMAP scan of Gmail inboxes, scored by rules, for the Important tab.

.env (one line per account; app password from myaccount.google.com/apppasswords):
    GMAIL_1=you@example.com|abcd efgh ijkl mnop
The mailbox is opened READ-ONLY and bodies are fetched with BODY.PEEK, so nothing is marked as read.
Test:  python important.py
"""
import email
import email.header
import email.utils
import imaplib
import json
from pathlib import Path
import threading
import re
from datetime import datetime, timedelta, timezone
from html import unescape
from urllib.parse import quote

from spapi import load_env, uk_now, uk_offset

DAYS = 5
# Every email in the window is scored now (21 Oct 2026, user: "nothing can be missed"). The old cap of the newest 250 per
# inbox skipped 324 of the main inbox's 574 emails and 120 of the second inbox's 370. New emails are scored newest first, at most
# NEW_PER_REFRESH per inbox per refresh so Gmail doesn't throttle the first catch-up; the rest follow on the next refreshes.
NEW_PER_REFRESH = 200

# category, priority (1 = high), reason, pattern on subject + start of body
RULES = [
    ("Job", 1, "Interview / assessment invite", r"\binterview|assessment cent(re|er)|online assessment|video assessment|hirevue|screening call|invitation to (an )?(interview|assessment)|complete your (assessment|test)|next stage|shortlisted|(numerical|verbal|logical|inductive|deductive|abstract|situational|psychometric|aptitude|cognitive|reasoning|online|ability|personality|game-?based) (reasoning )?(tests?|assessments?|exercises?)|access your assessment|candidate account details|assessment (link|invitation|login)|test partnership|testpartnership|\bshl\b|cappfinity|arctic shores|\bsova\b|criteria corp|talent ?q|kenexa|cut-e|pymetrics|hackerrank|codility|amberjack|launchpad|video interview|one-way interview|assessment centre"),
    ("Job", 1, "Job offer", r"job offer|offer of employment|offer letter|conditional offer|pleased to offer you (the|a|this) (position|role|job|place)|we('d| would) like to offer you (the|a) (position|role|job)"),
    ("Job", 2, "Application update", r"your application|application (status|update)|unfortunately|not (been )?successful|regret to inform|thank you for applying"),
    ("Money", 1, "Payment problem", r"arrears|behind (with|on) (your )?(monthly )?payments|late payment fee|payment (is )?due today|payment (has |was )?(failed|declined|unsuccessful)|payment failed again|failed (payment|direct debit)|(could ?n.?t|could not|unable to) (take|collect|process) (your )?payment|card (was )?declined|transactions? (may be|will be|were) declined|approaching your (card|credit) limit|over your (credit )?limit|overdue|final (notice|reminder)|unpaid|missed payment|insufficient funds"),
    ("Money", 1, "HMRC / tax", r"\bhmrc\b|self assessment|tax return|\bvat\b (return|payment)|companies house|corporation tax"),
    ("Business", 2, "Trade account", r"trade account|(credit|wholesale|business|trade) account (application|has been approved|approved|opened|is (now )?(open|active|ready))|account application (approved|received|update)"),
    ("Business", 1, "Amazon account alert", r"account health|policy (warning|violation)|listing (removed|deactivated|suppressed)|deactivat|suspend|seller performance|restricted|intellectual property|counterfeit|authenticity"),
    ("Business", 1, "Amazon case / reimbursement", r"\[case \d+\]|case (id|number)?:? ?\d{8,}|your case|gating|application to sell|ungat|seller central|reimbursement|fba (shipment|inventory)|removal order|amazon (payments|disbursement)|settlement"),
    ("Security", 1, "Security alert", r"security alert|new sign-?in|sign-?in attempt|suspicious|password (changed|reset)|unusual activity|verify (it'?s|your) (you|identity)|2-step|two-factor"),
    ("Life", 1, "Missed delivery / collection", r"(collection|delivery) (attempt )?(was |has been )?(unsuccessful|failed|missed)|(unsuccessful|failed|missed) (collection|delivery)|collection attempt|we (tried|attempted) to (deliver|collect)|sorry we missed you|rearrange (your )?(delivery|collection)|re-?book (a |the |your )?(collection|delivery)|returned to sender"),
    ("Life", 2, "Appointment / booking", r"appointment|booking (confirmed|confirmation|reference)|reservation|your booking|tickets?\b.*(confirmed|order)|check-?in|e-?ticket|gp surgery|dentist|hospital|nhs"),
]
JOB_ALERT_SENDERS = re.compile(r"totaljobs|brightnetwork|linkedin|indeed|reed\.co|glassdoor|gradcracker|prospects|milkround|targetjobs|cv-library|jobsite|monster|ziprecruiter|adzuna|otta|welcometothejungle", re.I)
PROMO = re.compile(r"\d+\s?% off|£\s?\d+ off|half[- ]price|free (month|trial|delivery)|\btrial\b|final (call|chance|clearance)|clearance|almost gone|going, going|it[’']?s .{0,40} time!|last chance|\bsale\b|\bdeals?\b|discount|voucher|promo|members week|ends? tonight|don'?t miss|exclusive|save (up to|£)|get up to|cashback|payday offer|webinar|upcoming event|join us|register (now|today)|build (your )?skills|insight (day|event)|open (day|evening)|we['’]?re hiring|survey|your view", re.I)
SKIP = re.compile(r"verification code|one[- ]time (pass)?code|\botp\b|passcode|safekey|your code is|sign in to your google account|order (is )?confirm|thanks for your order|thank you for your order|^ordered:|bestellt|willkommen|welcome to|job alert", re.I)
PERSONAL_DOMAINS = re.compile(r"@(gmail|googlemail|outlook|hotmail|live|icloud|me|yahoo|aol|proton(mail)?)\.", re.I)
NOISE = re.compile(
    # replies to the VAT invoice chaser are handled by vat_invoices.py; ticket / chat auto-acknowledgements are never actionable
    r"vat invoice request|ticket (received|created|#)|support ticket|replied to your chat|we (have )?received your (enquiry|email|message|request)|"
    r"auto-?reply|automatic reply|out of (the )?office|"
    r"deliveroo|uber ?eats|just ?eat|ubereats|dominos|domino's|papa john|kfc|mcdonald|nando|wagamama|too good to go|\bbolt\b|uber trip|your (uber|ride|trip)|"
    r"in the kitchen|order (is )?(on its way|being prepared|ready for collection|has been picked up)|rider|"
    r"how did we do|tell us how we did|rate your|how was your|leave a review|review your (order|purchase|stay)|your (opinion|feedback)|feedback (request|survey)|survey|"
    r"newsletter|what's new|new features?|product update|biggest .{0,30} update|it's here|introducing|webinar|community|digest|weekly (summary|roundup|update)|"
    r"secure link|sign-?in link|magic link|finish signing in|updating our .{0,40}(polic|terms)|(policy|terms|privacy) update|clearscore|credit limit is due to change|"
    r"refund|quickbooks team|sourcing tool|restriction tracker|ticketmaster|skiddle|eventbrite|nextdoor|neighbou?rhood|"
    r"e-?receipt|your receipt|receipt for|thanks for (shopping|your purchase)|order (has been )?(dispatched|shipped|delivered)|has been delivered|out for delivery|arriving (today|tomorrow)",
    re.I)
# deliveries that need a code from you are always High (user, 14 Oct 2026), in every language
OTP_NEEDED = re.compile(
    r"one-?time (password|passcode|code) is required|otp (is )?required|delivery code (is )?required|"
    r"einmal-?passwort|einmal-?kennwort|mot de passe (à|a) usage unique|code (à|a) usage unique|"
    r"password monouso|codice (otp|monouso)|contrase(ñ|n)a de un solo uso|c(ó|o)digo de un solo uso", re.I)
NOREPLY = re.compile(r"no-?reply|donotreply|do-not-reply|notifications?@|alerts?@|news(letter)?@|marketing|mailer|info@|hello@|team@", re.I)

MONTHS = "jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec"
DATE_RE = re.compile(
    rf"(?:(?:mon|tue|wed|thu|fri|sat|sun)[a-z]*,?\s+)?(\d{{1,2}})(?:st|nd|rd|th)?\s+({MONTHS})[a-z]*\.?(?:,?\s+(20\d\d))?"
    rf"|({MONTHS})[a-z]*\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?(?:,?\s+(20\d\d))?"
    r"|\b(\d{1,2})/(\d{1,2})/(20\d\d)\b", re.I)
TIME_RE = re.compile(r"\b(\d{1,2})(?::|\.)(\d{2})\s*(am|pm)?\b|\b(\d{1,2})\s*(am|pm)\b", re.I)
MONTH_NUM = {m: i + 1 for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}
# Where the quoted earlier message starts in a reply. The calendar button only looks above it: the Currys refund reply
# (20 Oct 2026) offered "Add to calendar · 18 Oct 14:26", which was just the "Sent:" time of the user's own quoted chase.
QUOTED_RE = re.compile(r"(?i:-{3,}\s*original message\s*-{3,})|\bOn\s(?:(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)[a-z]*,?\s|\d{1,2}[\s/]|[A-Z][a-z]{2,8}\s\d).{0,160}?\bwrote:|\bFrom:\s*\S.{0,150}?\bSent:\s")


def _fresh(body, subject):
    """The new part of a reply (forwards keep everything: their date is in the forwarded part)."""
    if re.match(r"\s*(fw|fwd)\s*:", subject, re.I):
        return body
    m = QUOTED_RE.search(body)
    return body[:m.start()] if m else body


def accounts():
    env = load_env()
    out = []
    for k in sorted(env):
        if k.startswith("GMAIL_") and "|" in env[k]:
            addr, pw = env[k].split("|", 1)
            pw = pw.replace(" ", "").strip()
            if "@" in addr and pw and "paste" not in pw:
                out.append((addr.strip(), pw))
    return out


def imap_accounts():
    """All read-only mail logins as (address, app password, IMAP host): GMAIL_n, ICLOUD_n
    plus IMAP_n=address|host|password for any other provider (e.g. trade@example.com on mail.privateemail.com)."""
    env = load_env()
    out = [(a, p, "imap.gmail.com") for a, p in accounts()]
    for k in sorted(env):
        if k.startswith("ICLOUD_") and "|" in env[k]:
            addr, pw = env[k].split("|", 1)
            pw = pw.strip()
            if "@" in addr and pw and "paste" not in pw:
                out.append((addr.strip(), pw, "imap.mail.me.com"))
    for k in sorted(env):
        if k.startswith("IMAP_") and env[k].count("|") >= 2:
            addr, host, pw = env[k].split("|", 2)
            pw = pw.strip()
            if "@" in addr and host.strip() and pw and "paste" not in pw:
                out.append((addr.strip(), pw, host.strip()))
    return out


def _dec(v):
    if not v:
        return ""
    parts = []
    for text, enc in email.header.decode_header(v):
        parts.append(text.decode(enc or "utf-8", "ignore") if isinstance(text, bytes) else text)
    return " ".join("".join(parts).split())


def _body_text(msg, limit=1500):
    plain, html = None, None
    for part in msg.walk():
        ct = part.get_content_type()
        if part.get_content_maintype() == "multipart" or part.get("Content-Disposition", "").startswith("attachment"):
            continue
        try:
            payload = part.get_payload(decode=True)
            if payload is None:
                continue
            text = payload.decode(part.get_content_charset() or "utf-8", "ignore")
        except Exception:
            continue
        if ct == "text/plain" and plain is None:
            plain = text
        elif ct == "text/html" and html is None:
            html = re.sub(r"<(style|script)[^>]*>.*?</\1>", " ", text, flags=re.S | re.I)
            html = unescape(re.sub(r"<[^>]+>", " ", html))
    if plain and re.match(r"\s*(<!doctype|<html|<head|<body|<div|<table)", plain, re.I):   # HTML sent as "plain text" (e.g. Icon Offices)
        plain = unescape(re.sub(r"<[^>]+>", " ", re.sub(r"<(style|script)[^>]*>.*?</\1>", " ", plain, flags=re.S | re.I)))
    text = unescape(plain or html or "")  # plain parts can still carry entities like &#39;
    return " ".join(text.split())[:limit]


def _find_date(text, received):
    """First future-ish date (+ time) mentioned, for the Add-to-calendar button."""
    m = DATE_RE.search(text)
    if not m:
        return None
    try:
        if m.group(1):
            day, mon, year = int(m.group(1)), MONTH_NUM[m.group(2).lower()[:3]], m.group(3)
        elif m.group(4):
            day, mon, year = int(m.group(5)), MONTH_NUM[m.group(4).lower()[:3]], m.group(6)
        else:
            day, mon, year = int(m.group(7)), int(m.group(8)), m.group(9)
        had_year = bool(year)
        d = datetime(int(year) if year else received.year, mon, day)
        if not had_year and d.date() < received.date() - timedelta(days=1):
            d = d.replace(year=d.year + 1)  # "5 Jan" in a December email means next year
    except (ValueError, KeyError):
        return None
    if d.date() < received.date() - timedelta(days=1) or d.date() > received.date() + timedelta(days=200):
        return None
    tail = text[m.end():m.end() + 60]
    t = TIME_RE.search(tail) or TIME_RE.search(text[max(0, m.start() - 40):m.start()])
    if t:
        h = int(t.group(1) or t.group(4))
        mins = int(t.group(2) or 0)
        ap = (t.group(3) or t.group(5) or "").lower()
        if ap == "pm" and h < 12:
            h += 12
        if ap == "am" and h == 12:
            h = 0
        if 0 <= h < 24:
            return d.replace(hour=h, minute=mins), True
    return d, False


def _gcal_link(title, when, timed, details):
    if timed:
        start = when
        end = when + timedelta(hours=1)
        # Google wants UTC "Z" times; convert from UK local
        off = uk_offset(start.replace(tzinfo=timezone.utc))
        fmt = lambda x: (x - off).strftime("%Y%m%dT%H%M%SZ")
        dates = f"{fmt(start)}/{fmt(end)}"
    else:
        dates = f"{when.strftime('%Y%m%d')}/{(when + timedelta(days=1)).strftime('%Y%m%d')}"
    return ("https://calendar.google.com/calendar/render?action=TEMPLATE"
            f"&text={quote(title[:120])}&dates={dates}&details={quote(details[:600])}")


REJECTION = re.compile(
    r"unfortunately|regret to (inform|let you know)|not (been )?successful|unsuccessful|not (be )?(progressing|moving forward|taking your application)|"
    r"decided not to (progress|proceed|move)|won['’]?t be (progressing|moving|taking)|will not be (progressing|moving|taking)|"
    r"other candidates|more closely match|not able to offer you|no longer (being )?considered|position has (now )?been filled|"
    r"role has been (cancelled|filled|withdrawn)|we (have|ve) decided to|wish you (every|all the) (success|best) in your (job )?search|felt humbled", re.I)


JOB_CONTEXT = re.compile(r"\bapplication|\bapplied|\bapplying|candidate|\brole\b|position|vacanc|recruit|graduate|internship|talent acquisition|hiring|interview|assessment|programme", re.I)


def score(subject, body, sender, headers, labels, business=False):
    """business=True for a public business inbox (trade@example.com): cold supplier pitches there aren't personal mail."""
    if OTP_NEEDED.search(subject):
        return (1, "Life", "Delivery code needed")
    if SKIP.search(subject):  # one-time codes, order confirmations, welcome mails, job alerts
        return None
    if NOISE.search(f"{subject} {sender}") and not re.search(r"(delivery|collection) (attempt )?(was |has been )?(unsuccessful|failed|missed)|sorry we missed you|payment (failed|declined)|declined|overdue|arrears", subject, re.I):
        return None
    head = f"{subject} {body[:1500]}"
    # Google's notices about changes the user made themselves (app passwords, 2-Step on, copies to the recovery address)
    if re.search(r"google", sender, re.I) and re.search(
            r"app password (was )?created|2-step verification (is )?(turned on|enabled)|is now protected with 2-step|"
            r"recovery (email|phone)[^.]{0,40}(changed|added|updated)", head, re.I) \
            and not re.search(r"suspicious|blocked|critical|someone (else )?(has|knows)|unusual|new sign-?in", head, re.I):
        return None
    # "You allowed <app> access to some of your Google Account data": the user granting their own scripts/apps (e.g. the
    # sheet script's Calendar permission). Google always adds a scary "someone else may be trying..." line, so ignore it.
    if re.search(r"google", sender, re.I) and re.search(r"you (allowed|gave|granted) .{1,80}? access to (some of )?your google account", head, re.I) \
            and not re.search(r"suspicious|blocked|critical|new sign-?in", head, re.I):
        return None
    # sourcing-tool reports (Sourcing tool "you can now sell N additional brands" / Restriction Tracker): not Amazon itself
    if re.search(r"sourcing tool", sender, re.I) or re.search(r"restriction tracker|can now sell \d+ (additional|new) brands|currently ungated", head, re.I):
        return None
    # copies sent to a recovery address: every account is connected now, so the original alert already shows
    if re.search(r"google", sender, re.I) and re.search(r"this is a copy of a security alert sent to", head, re.I):
        return None
    # routine "new sign-in on Windows/Mac... if this was you, you don't need to do anything": low, not High
    if re.search(r"google", sender, re.I) and re.search(r"new sign-?in", head, re.I) \
            and re.search(r"if this was you,? you don.?t need to do anything", head, re.I) \
            and not re.search(r"suspicious|blocked|critical|someone (else )?(has|knows)|unusual", head, re.I):
        return (3, "Security", "New sign-in notice (if it was you, nothing to do)")
    if JOB_CONTEXT.search(head) and REJECTION.search(head):  # job rejections only (not e.g. "collection unsuccessful")
        return None
    bulk = bool(headers.get("List-Unsubscribe")) or (headers.get("Precedence", "").lower() in ("bulk", "list"))
    # newsletters only count when the subject itself says it; personal mail can match the opening lines too
    text = subject.lower() if bulk else f"{subject} {body[:600]}".lower()
    hits = []
    for cat, prio, reason, pat in RULES:
        if re.search(pat, text, re.I):
            hits.append((prio, cat, reason))
    # Amazon labels only for emails from Amazon. A shop's support/refund email is still important, just not Amazon
    # (user, 16 Oct 2026, about an ALO Yoga support request: "it is important, it's just not Amazon")
    if not re.search(r"amazon", sender, re.I):
        hits = [(2, "Life", "Shop support / refund") if h[2].startswith("Amazon") else h for h in hits]
    job_alert = bool(JOB_ALERT_SENDERS.search(sender))
    gmail_important = "\\Important" in labels
    is_reply = bool(re.match(r"\s*(re|fwd?|aw|wg)\s*:", subject, re.I))
    person = not bulk and not NOREPLY.search(sender) and (bool(PERSONAL_DOMAINS.search(sender)) or is_reply)
    if business:   # only real replies to something you sent (spammers fake "Re:" without the reply headers)
        person = not bulk and is_reply and bool(headers.get("In-Reply-To") or headers.get("References"))
    promo = bool(PROMO.search(subject))

    if job_alert:  # job boards (alerts, community posts) are never personal invites
        return None
    if re.search(r"thank(s| you) for (completing|submitting|applying|your (application|interest))|(received|got) your application|application (received|confirmation)|we have received", subject, re.I)             and not re.search(r"unfortunately|regret|not (been )?successful|next step|invit|complete", subject, re.I):
        hits = [(3, "Job", "Application received")]  # acknowledgements: low priority
    if promo:  # marketing wording: only security alerts and real payment problems survive
        hits = [h for h in hits if h[1] == "Security" or h[2] == "Payment problem"]
    hits = [h for h in hits if h[2] != "Bills & invoices" or re.search(r"invoice|bill|statement|direct debit|payment (due|reminder|received|confirmation)", subject, re.I)]
    if not hits and person and not promo:
        hits = [(2, "People", "Personal email from a real person")]
    if not hits:
        return None
    hits.sort()
    prio, cat, reason = hits[0]
    return prio, cat, reason


def gmail_link(addr, thread_id, msg_id):
    """Gmail's own deep-link format (the /u/<email>/ path form 404s)."""
    base = f"https://mail.google.com/mail/?authuser={addr}"
    if thread_id and msg_id:
        return f"{base}#all/thread-f:{thread_id}|msg-f:{msg_id}"
    return f"{base}#inbox"


def mail_url(addr, gm, thread_id=None, msg_id=None):
    if gm:
        return gmail_link(addr, thread_id, msg_id)
    return "https://www.icloud.com/mail/" if re.search(r"@(icloud|me|mac)\.com$", addr, re.I) else "https://privateemail.com/"


SEEN_FILE = Path(__file__).parent / "important_seen.json"
_seen_lock = threading.Lock()


def _load_seen():
    try:
        return json.loads(SEEN_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


_SEEN = _load_seen()


def _received(msg):
    """The Date header as UK local time (naive)."""
    try:
        received = email.utils.parsedate_to_datetime(msg.get("Date"))
        received = received.astimezone(timezone.utc)
        return (received + uk_offset(received)).replace(tzinfo=None)
    except Exception:
        return datetime.now()


def _process(addr, uid, meta, raw, gm, fallback=None):
    """Score one email; returns the item dict or None (not important). fallback = (priority, category, reason) to use
    when no rule matches (an email the user pins themselves)."""
    msg = email.message_from_bytes(raw)
    subject = _dec(msg.get("Subject")) or "(no subject)"
    sender_name, sender_addr = email.utils.parseaddr(_dec(msg.get("From")))
    received = _received(msg)
    labels = re.search(rb"X-GM-LABELS \((.*?)\)", meta)
    labels = labels.group(1).decode("utf-8", "ignore") if labels else ""
    gmid = re.search(rb"X-GM-MSGID (\d+)", meta)
    gthr = re.search(rb"X-GM-THRID (\d+)", meta)
    body = _body_text(msg)
    s = None
    try:   # a shop answering a chase sent from the Purchases page (user, 18 Oct 2026): always High
        import chase
        if chase.is_reply(sender_addr, received, subject, f"{msg.get('In-Reply-To') or ''} {msg.get('References') or ''}",
                          bulk=bool(msg.get("List-Unsubscribe")) or (msg.get("Precedence") or "").lower() in ("bulk", "list")):
            s = (1, "Business", "Reply to your chase")
    except Exception:
        pass
    s = s or score(subject, body, f"{sender_name} {sender_addr}", msg, labels,
                   business=not re.search(r"@(gmail|googlemail|icloud|me|mac)\.com$", addr, re.I)) or fallback
    if not s:
        return None
    prio, cat, reason = s
    item = {
        "id": gmid.group(1).decode() if gmid else f"{addr}-{uid}",
        "account": addr, "from": sender_name or sender_addr, "fromAddr": sender_addr,
        "msgid": (msg.get("Message-ID") or "").strip(),
        "to": email.utils.parseaddr(_dec(msg.get("X-Forwarded-For") or msg.get("Delivered-To") or msg.get("To")))[1],
        "subject": subject[:200], "snippet": body[:260], "received": received.isoformat(timespec="minutes"),
        "unread": True, "priority": prio, "category": cat, "reason": reason,
        "url": mail_url(addr, gm, gthr.group(1).decode() if gthr else None, gmid.group(1).decode() if gmid else None),
    }
    found = _find_date(f"{subject} {_fresh(body, subject)[:1200]}", received) if cat in ("Job", "Life", "Money", "Business", "People") else None
    if found:
        when, timed = found
        item["eventDate"] = when.isoformat(timespec="minutes")
        item["eventTimed"] = timed
        item["calendarUrl"] = _gcal_link(subject, when, timed, f"From {sender_name or sender_addr}: {item['url']}")
    return item


def scan(addr, pw, host="imap.gmail.com"):
    """Only downloads emails it hasn't scored before (remembered by IMAP UID), so a 10-minute refresh costs a few KB
    instead of ~10 MB per inbox. Gmail throttles accounts that download too much over IMAP in a day."""
    since = (datetime.now() - timedelta(days=DAYS)).strftime("%d-%b-%Y")
    gm = "gmail" in host
    M = imaplib.IMAP4_SSL(host, 993, timeout=30)
    try:
        M.login(addr, pw)
        M.select("INBOX", readonly=True)
        validity = str((M.response("UIDVALIDITY")[1] or [b""])[0])
        typ, data = M.uid("search", None, f'(SINCE "{since}")')
        uids = [u.decode() for u in ((data[0] or b"").split() if data and data[0] else [])]
        with _seen_lock:
            cache = _SEEN.get(addr) or {}
            if cache.get("validity") != validity:
                cache = {"validity": validity, "items": {}}
            known = dict(cache["items"])
        for u in list(reversed([u for u in uids if u not in known]))[:NEW_PER_REFRESH]:
            typ, msg_data = M.uid("fetch", u, "(X-GM-MSGID X-GM-THRID X-GM-LABELS BODY.PEEK[]<0.40000>)" if gm else "(BODY.PEEK[]<0.40000>)")
            meta = b" ".join(p[0] if isinstance(p, tuple) else p for p in (msg_data or []) if p)
            raw = next((p[1] for p in (msg_data or []) if isinstance(p, tuple)), b"")
            if raw:
                known[u] = _process(addr, u, meta, raw, gm)
        # read/unread changes on every refresh, so fetch only the (tiny) flags for the important ones
        flagged = [u for u in uids if known.get(u)]
        unread = {}
        if flagged:
            typ, fl = M.uid("fetch", ",".join(flagged), "(FLAGS)")
            for part in fl or []:
                line = part[0] if isinstance(part, tuple) else part
                m = re.search(rb"UID (\d+)", line or b"")
                if m:
                    unread[m.group(1).decode()] = b"\\Seen" not in line
        with _seen_lock:
            _SEEN[addr] = {"validity": validity, "items": {u: known[u] for u in uids if u in known}}
        out = []
        for u in reversed(uids):
            it = known.get(u)
            if it:
                out.append(dict(it, unread=unread.get(u, it.get("unread", True))))
        return out
    finally:
        try:
            M.logout()
        except Exception:
            pass


def save_seen():
    with _seen_lock:
        try:
            SEEN_FILE.write_text(json.dumps(_SEEN, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass


# ---------- Pins (user, 25 Oct 2026: "add a way to pin older emails to the Important tab") ----------
# A pin is the user's own override: it stays at the top whatever its age, the rules, the NOISE post-filter or Done say.
# Each pin is a snapshot of the item, so it shows without re-reading the mailbox.
PINNED_FILE = Path(__file__).parent / "important_pinned.json"
PIN_FIELDS = ("id", "account", "from", "fromAddr", "msgid", "to", "subject", "snippet", "received", "unread", "priority",
              "category", "reason", "url", "eventDate", "eventTimed", "calendarUrl", "groupKey", "count")
SEARCH_PER_INBOX = 12   # newest matches per inbox for "Pin an older email"
_pin_lock = threading.Lock()


def load_pins():
    try:
        return json.loads(PINNED_FILE.read_text(encoding="utf-8")).get("items", {})
    except Exception:
        return {}


def pin_key(x):
    return f"{x['account'].lower()}|{x.get('msgid') or x['id']}"


def pin(item, **override):
    """Pin an item (one already on the tab, or one read by pin_message). override: priority / category / reason."""
    x = {k: item[k] for k in PIN_FIELDS if k in item}
    x.update({k: v for k, v in override.items() if v is not None})
    if x.get("eventDate") and x["eventDate"] < datetime.now().isoformat():   # an old email's date is no use as an event
        for k in ("eventDate", "eventTimed", "calendarUrl"):
            x.pop(k, None)
    x["pinnedAt"] = datetime.now().isoformat(timespec="minutes")
    key = pin_key(x)
    with _pin_lock:
        pins = load_pins()
        pins[key] = x
        PINNED_FILE.write_text(json.dumps({"items": pins}, indent=1, ensure_ascii=False), encoding="utf-8")
    return key


def unpin(key):
    with _pin_lock:
        pins = load_pins()
        gone = pins.pop(key, None)
        PINNED_FILE.write_text(json.dumps({"items": pins}, indent=1, ensure_ascii=False), encoding="utf-8")
    return gone is not None


def _folder(host):
    return '"[Gmail]/All Mail"' if "gmail" in host else "INBOX"


def _fetch_parts(data):
    """[(head, literal)] from a FETCH reply; some servers (iCloud) put the UID after the literal."""
    out = []
    for p in data or []:
        if isinstance(p, tuple):
            out.append([p[0], p[1]])
        elif out and isinstance(p, bytes):
            out[-1][0] += p
    return out


def search(q):
    """Read-only search of every inbox for "Pin an older email": each word must be in the sender or the subject.
    Gmail searches All Mail, other providers INBOX. Newest first, at most SEARCH_PER_INBOX per inbox."""
    words = re.sub(r'[^\x20-\x7e]|["\\(){}]', " ", q).split()[:6]
    if not words:
        return {"results": [], "errors": [], "matches": 0}
    pins = load_pins().values()
    pinned = {v for p in pins for v in (p.get("msgid"), p.get("id")) if v}
    accs = imap_accounts()

    def one(a):
        addr, pw, host = a
        gm = "gmail" in host
        M = None
        try:
            M = imaplib.IMAP4_SSL(host, 993, timeout=30)
            M.login(addr, pw)
            M.select(_folder(host), readonly=True)
            if gm:   # Gmail's own search: {a b} means a OR b
                typ, data = M.uid("search", None, "X-GM-RAW", '"' + " ".join(f"{{from:{w} subject:{w}}}" for w in words) + '"')
            else:
                typ, data = M.uid("search", None, *[f'(OR FROM "{w}" SUBJECT "{w}")' for w in words])
            uids = sorted((u.decode() for u in ((data[0] or b"").split() if data and data[0] else [])), key=int)
            out = []
            if uids:
                hdrs = "BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE MESSAGE-ID)]"
                typ, fl = M.uid("fetch", ",".join(uids[-SEARCH_PER_INBOX:]), f"(X-GM-MSGID X-GM-THRID {hdrs})" if gm else f"({hdrs})")
                for head, raw in _fetch_parts(fl):
                    uid = re.search(rb"UID (\d+)", head)
                    if not uid:
                        continue
                    uid = uid.group(1).decode()
                    msg = email.message_from_bytes(raw)
                    name, sender = email.utils.parseaddr(_dec(msg.get("From")))
                    gmid = re.search(rb"X-GM-MSGID (\d+)", head)
                    gthr = re.search(rb"X-GM-THRID (\d+)", head)
                    msgid = (msg.get("Message-ID") or "").strip()
                    rid = gmid.group(1).decode() if gmid else f"{addr}-{uid}"
                    out.append({"account": addr, "uid": uid, "id": rid, "msgid": msgid, "from": name or sender, "fromAddr": sender,
                                "subject": (_dec(msg.get("Subject")) or "(no subject)")[:200],
                                "received": _received(msg).isoformat(timespec="minutes"),
                                "url": mail_url(addr, gm, gthr.group(1).decode() if gthr else None, gmid.group(1).decode() if gmid else None),
                                "pinned": msgid in pinned or rid in pinned})
            return out, len(uids), None
        except Exception as e:
            return [], 0, f"{addr}: {e}"
        finally:
            try:
                M and M.logout()
            except Exception:
                pass
    from concurrent.futures import ThreadPoolExecutor
    ex = ThreadPoolExecutor(max_workers=len(accs) or 1)
    futs = [ex.submit(one, a) for a in accs]
    results, errors, matches = [], [], 0
    for a, f in zip(accs, futs):
        try:
            got, n, err = f.result(timeout=45)
        except Exception:
            got, n, err = [], 0, f"{a[0]}: slow to respond, try again"
        results += got
        matches += n
        if err:
            errors.append(err)
    ex.shutdown(wait=False, cancel_futures=True)
    results.sort(key=lambda x: x["received"], reverse=True)
    return {"results": results, "errors": errors, "matches": matches, "perInbox": SEARCH_PER_INBOX}


def pin_message(account, uid, msgid="", **override):
    """Read one email from a search result (read-only, BODY.PEEK) and pin it. The rules still pick its priority
    unless override says otherwise; an email no rule matches is Medium "Pinned by you"."""
    acc = next((a for a in imap_accounts() if a[0].lower() == account.lower()), None)
    if not acc:
        raise ValueError(f"{account} isn't one of your inboxes")
    addr, pw, host = acc
    gm = "gmail" in host
    M = imaplib.IMAP4_SSL(host, 993, timeout=30)
    try:
        M.login(addr, pw)
        M.select(_folder(host), readonly=True)
        typ, data = M.uid("fetch", str(int(uid)), "(FLAGS X-GM-MSGID X-GM-THRID X-GM-LABELS BODY.PEEK[]<0.40000>)" if gm else "(FLAGS BODY.PEEK[]<0.40000>)")
    finally:
        try:
            M.logout()
        except Exception:
            pass
    parts = _fetch_parts(data)
    if not parts:
        raise ValueError("email not found (it may have been moved or deleted)")
    meta, raw = parts[0]
    item = _process(addr, str(uid), meta, raw, gm, fallback=(2, "Other", "Pinned by you"))
    if msgid and item["msgid"] != msgid:
        raise ValueError("that inbox has changed since the search, search again")
    item["unread"] = b"\\Seen" not in meta
    return pin(item, **override)


def with_pins(data):
    """Copy of the Important payload with every pinned email at the top (pinned: true). Pins never drop out for age,
    rules or Done. The same email from the scan is replaced by its pin, which takes the scan's read state and ×count."""
    if not data.get("configured"):
        return data
    pins = load_pins()
    keys = {}   # Message-ID / id -> pin key (any inbox: a copy in a second inbox is the same email)
    for k, p in pins.items():
        for v in (p.get("msgid"), p.get("id")):
            if v:
                keys[v] = k
    since = (datetime.now() - timedelta(days=DAYS)).isoformat()
    live, rest = {}, []
    for x in data.get("items") or []:
        k = keys.get(x.get("msgid")) or keys.get(x.get("id"))
        if k:
            live.setdefault(k, x)
        elif x.get("pinned"):   # unpinned since: back to a normal row if the scan lists it, otherwise gone
            if x.get("listed") and x.get("received", "") >= since:
                rest.append({a: b for a, b in x.items() if a not in ("pinned", "pinKey", "pinnedAt", "listed")})
        else:
            rest.append(x)
    pinned = []
    for k, p in pins.items():
        x = dict(p, pinned=True, pinKey=k)
        if k in live:
            l = live[k]
            x.update(unread=l.get("unread", x.get("unread")), count=l.get("count", 1), listed=bool(l.get("listed") or not l.get("pinned")))
        pinned.append(x)
    pinned.sort(key=lambda x: x.get("received", ""), reverse=True)
    pinned.sort(key=lambda x: x.get("priority", 2))
    items = pinned + rest
    return dict(data, items=items, pinned=len(pinned), counts={pr: sum(1 for x in items if x["priority"] == pr) for pr in (1, 2, 3)},
                unreadHigh=sum(1 for x in items if x["priority"] == 1 and x.get("unread")))


def build():
    skip = {a.strip().lower() for a in load_env().get("IMPORTANT_SKIP", "").split(",") if a.strip()}
    accs = [a for a in imap_accounts() if a[0].lower() not in skip]   # e.g. a spam-heavy inbox: codes/orders/deadlines only
    if not accs:
        return {"configured": False}
    items, errors = [], []
    from concurrent.futures import ThreadPoolExecutor

    def one(a):
        addr, pw, host = a
        try:
            return scan(addr, pw, host), None
        except imaplib.IMAP4.error as e:
            return [], f"{addr}: {'Gmail' if 'gmail' in host else 'iCloud' if 'me.com' in host else host} refused the login — check the app password ({e})"
        except Exception as e:
            return [], f"{addr}: {e}"
    ex = ThreadPoolExecutor(max_workers=6)
    futs = [ex.submit(one, a) for a in accs]
    for a, f in zip(accs, futs):   # .env order, so the original inbox still wins de-duplication
        try:
            got, err = f.result(timeout=90)
        except Exception:
            # slow/throttled inbox (Gmail limits heavy IMAP use): keep its last known emails, don't block the others
            with _seen_lock:
                got = [dict(it) for it in (_SEEN.get(a[0]) or {}).get("items", {}).values() if it]
            err = f"{a[0]}: slow to respond (Gmail may be limiting it), showing its last known emails"
        if err and not got:   # a timeout or dropped connection: keep showing this inbox's known emails
            with _seen_lock:
                got = [dict(it) for it in (_SEEN.get(a[0]) or {}).get("items", {}).values() if it]
            if got and "last known" not in err:
                err += " (showing its last known emails)"
        items += got
        if err:
            errors.append(err)
    ex.shutdown(wait=False, cancel_futures=True)
    job_test = next(r[3] for r in RULES if r[2] == "Interview / assessment invite")
    own = {a[0].lower() for a in imap_accounts()}   # notes you send yourself between your own inboxes
    kept = []
    for x in items:
        if (x.get("fromAddr") or "").lower() in own:
            continue
        if (x.get("reason") or "").startswith("Amazon") and not re.search(r"amazon", f"{x.get('from', '')} {x.get('fromAddr', '')}", re.I):
            x = dict(x, priority=2, category="Life", reason="Shop support / refund")   # cached before the Amazon-sender rule (e.g. ALO Yoga)
            kept.append(x)
            continue
        if "amazon" in (x.get("fromAddr") or "").lower() and re.search(r"case|gating|brand approval|application to sell", x.get("subject", ""), re.I):
            x = dict(x, category="Business", reason="Amazon case / reimbursement")
        if x.get("reason") in ("Amazon / reimbursement", "Amazon case / reimbursement"):   # all Amazon cases are High
            x = dict(x, priority=1, reason="Amazon case / reimbursement")
        if OTP_NEEDED.search(x.get("subject", "")):
            kept.append(dict(x, priority=1, category="Life", reason="Delivery code needed"))
            continue
        if x.get("reason") in ("Gmail marked it important", "Delivery", "Bills & invoices"):
            continue
        if NOISE.search(f"{x.get('subject', '')} {x.get('from', '')} {x.get('fromAddr', '')}") and x.get("priority") != 1:
            continue
        if x.get("reason") == "Bills & invoices" and not re.search(r"invoice|bill|statement|direct debit|payment (due|reminder|received|confirmation)", x.get("subject", ""), re.I):
            continue
        if x.get("category") == "Job" and x.get("priority") != 1 and re.search(job_test, f"{x.get('subject', '')} {x.get('snippet', '')}", re.I):
            x = dict(x, priority=1, reason="Interview / assessment invite")
        kept.append(x)
    items = kept
    # spam waves: one display name ("UEFA Champions League") sent from many throwaway personal addresses
    addrs_by_name = {}
    for x in items:
        if PERSONAL_DOMAINS.search(x["fromAddr"]):
            addrs_by_name.setdefault(x["from"].strip().lower(), set()).add(x["fromAddr"].lower())
    spam_names = {n for n, a in addrs_by_name.items() if len(a) >= 3}
    items = [x for x in items if not (PERSONAL_DOMAINS.search(x["fromAddr"]) and x["from"].strip().lower() in spam_names)]
    uniq, seen_ids = [], set()
    for x in items:  # accounts are scanned in .env order, so the original inbox wins over the forwarded copy
        if x["msgid"] and x["msgid"] in seen_ids:
            continue
        seen_ids.add(x["msgid"])
        uniq.append(x)
    items = uniq
    save_seen()
    items.sort(key=lambda x: x["received"], reverse=True)   # newest first...
    grouped, seen = [], {}
    for x in items:  # same sender + subject (e.g. 5x "Payment declined") -> one row with a count
        k = (x["fromAddr"].lower(), re.sub(r"\W+", " ", x["subject"].lower()).strip())
        if k in seen:
            seen[k]["count"] = seen[k].get("count", 1) + 1
            seen[k]["unread"] = seen[k]["unread"] or x["unread"]
            continue
        seen[k] = x
        x["groupKey"] = "|".join(k)
        grouped.append(x)
    items = grouped
    items.sort(key=lambda x: x["priority"])                 # ...within each priority (stable sort)
    counts = {p: sum(1 for x in items if x["priority"] == p) for p in (1, 2, 3)}
    return with_pins({"configured": True, "updated": uk_now().strftime("%H:%M"), "errors": errors, "accounts": [a for a, _, _ in accs],
                      "days": DAYS, "counts": counts, "unreadHigh": sum(1 for x in items if x["priority"] == 1 and x["unread"]), "items": items})


if __name__ == "__main__":
    d = build()
    print(json.dumps({k: v for k, v in d.items() if k != "items"}, indent=1))
    for x in d.get("items", [])[:25]:
        print(x["priority"], x["category"], "|", x["reason"], "|", x["from"][:25], "|", x["subject"][:60], "|", x.get("eventDate", ""))
