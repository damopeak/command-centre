"""CRM reply watcher: posts to Discord #crm whenever someone on the Wholesale CRM emails you, in ANY of your inboxes.

Why it exists: A supplier replied to the business inbox on 24 Sep 2026 and nothing surfaced it for six weeks, because the
hourly CRM email sync (Wholesale\\FBA\\crm_sync) only reads trade@.

Mailboxes are read-only: opened read-only with BODY.PEEK (nothing gets marked read) and it never sends email.
Replies and direct emails also go into the Contact Log through the sync's sheet web app (which moves the stage too)
unless the hourly sync will log them itself. Mailings and notices alert but are never logged, so they can't move a stage.
Your own mail to a supplier never alerts. It goes in the Contact Log as sent mail, from Gmail All Mail and every other inbox's sent folders.
Runs as its own process from watchdog.py SERVICES, so the dashboard needs no restart. Checks every 3 minutes.

  python crm_watch.py --service     the loop the watchdog runs
  python crm_watch.py --once        one pass now (the first ever pass only records existing mail)
  python crm_watch.py --check 30    what the last 30 days would have posted (posts nothing, saves nothing)
  python crm_watch.py --test supplier@example.com "New message from Example Supplier"   re-post one real email, state untouched
  python crm_watch.py --status      where it has got to

.env: CRM_WEBHOOK_URL=https://discord.com/api/webhooks/...   (never printed or logged)
Web app address + secret: read from the sync's config.ini, never copied here, printed or logged.
Files: crm_watch_state.json, crm_watch_suppliers.json (last good sheet read), crm_watch.log
"""
import configparser
import csv
import email
import email.utils
import hashlib
import imaplib
import io
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import important
from spapi import load_env, uk_offset

ROOT = Path(__file__).parent
STATE = ROOT / "crm_watch_state.json"
BOOK_FILE = ROOT / "crm_watch_suppliers.json"
LOG = ROOT / "crm_watch.log"
LOCK = ROOT / "crm_watch.lock"

SHEET_ID = load_env().get("CRM_SHEET_ID", "")
TRACKER_GID = load_env().get("CRM_TRACKER_GID", "0")     # the "Wholesaler Tracker" tab
SHEET_CSV = f"https://docs.google.com/spreadsheets/d/{SHEET_ID}/export?format=csv&gid={TRACKER_GID}"
CRM_CHANNEL_ID = load_env().get("CRM_CHANNEL_ID", "")

INTERVAL = 180            # seconds between checks
SEED_DAYS = 90            # first run remembers the Message-IDs of CRM mail this far back
RENUMBERED_DAYS = 3       # a mailbox renumbered its UIDs (UIDVALIDITY changed): look this far back, Message-IDs stop repeats
BODY_BYTES = 200_000      # enough for the text of an email without downloading a stock-list attachment
WARN_AFTER = 6 * 3600     # an inbox or the sheet failing this long gets one warning in #crm
SEEN_KEEP = 5000

SYNC_CONFIG = Path(load_env().get("CRM_SYNC_CONFIG", "crm_sync/config.ini"))
SYNCED_INBOX = load_env().get("CRM_SYNCED_INBOX", "")      # the hourly sync already logs this inbox's INBOX
LOG_KINDS = ("reply", "email")            # mailings and notices would wrongly move a supplier to "Replied"
# crm_webapp.gs IGNORE_DOMAINS: the sheet script can't match a row by these domains
SCRIPT_IGNORES = {"gmail.com", "googlemail.com", "outlook.com", "hotmail.com", "yahoo.com", "icloud.com", "live.com", "aol.com"}

# Your own domains: mail FROM them is never an alert, mail TO them counts as addressed to you (e.g. sales@ your domain)
OWN_DOMAINS = {d.strip().lower() for d in load_env().get("OWN_DOMAINS", "example.com").split(",") if d.strip()}

# Match these on the full address only, never the domain (some suppliers write from a Gmail address)
FREE_MAIL = {
    "gmail.com", "googlemail.com", "outlook.com", "hotmail.com", "hotmail.co.uk", "live.com", "live.co.uk", "msn.com",
    "yahoo.com", "yahoo.co.uk", "ymail.com", "rocketmail.com", "icloud.com", "me.com", "mac.com", "aol.com", "aol.co.uk",
    "proton.me", "protonmail.com", "pm.me", "gmx.com", "gmx.co.uk", "gmx.de", "gmx.net", "web.de", "mail.com", "email.com",
    "zoho.com", "zohomail.eu", "yandex.com", "yandex.ru", "qq.com", "163.com", "126.com", "btinternet.com", "btopenworld.com",
    "sky.com", "virginmedia.com", "ntlworld.com", "blueyonder.co.uk", "talktalk.net", "tiscali.co.uk", "plus.net", "orange.fr",
    "wanadoo.fr", "free.fr", "laposte.net", "libero.it", "t-online.de", "freenet.de", "wp.pl", "o2.pl", "interia.pl", "onet.pl",
    "outlook.de", "outlook.fr", "outlook.es", "outlook.it", "hotmail.de", "hotmail.fr", "hotmail.es", "hotmail.it", "yahoo.de",
    "yahoo.fr", "yahoo.es", "yahoo.it",
}
# A website column can hold a profile page (Xplore Brands is linkedin.com/company/...): never treat these as the supplier's domain
PLATFORMS = {
    "linkedin.com", "facebook.com", "instagram.com", "twitter.com", "x.com", "tiktok.com", "youtube.com", "google.com", "google.co.uk",
    "amazon.co.uk", "amazon.com", "amazon.de", "amazon.fr", "amazon.it", "amazon.es", "ebay.co.uk", "ebay.com", "ebay.de", "etsy.com",
    "shopify.com", "myshopify.com", "wixsite.com", "wix.com", "squarespace.com", "wordpress.com", "alibaba.com", "faire.com",
    "ankorstore.com", "companieshouse.gov.uk", "gov.uk", "whatsapp.com", "wa.me", "bit.ly",
}
# Shops you also buy from or that wrote to you about something else (Buy It Direct's careers team): only the trade contact's own address counts
SHOPS = {"allbeauty.com", "cfw.co.uk", "buyitdirect.co.uk", "perfumesclub.com"}
WEB_PREFIX = re.compile(r"^(www\d?|shop|store|b2b|trade|portal|app|m)\.", re.I)
ADDRESS = re.compile(r"[\w.+'-]+@[\w-]+(?:\.[\w-]+)+")

BOUNCE_LOCAL = re.compile(r"^(mailer[-_.]?daemon|mail[-_.]?daemon|postmaster|bounces?)([+-].*)?$", re.I)
BOUNCE_SUBJECT = re.compile(r"undeliver|delivery status notification|delivery (has )?failed|mail delivery (failed|subsystem)|"
                            r"returned mail|failure notice|message not delivered|could not be delivered|unzustellbar|non remis", re.I)
AUTO_SUBJECT = re.compile(r"^\s*(automatic reply|auto[- ]?reply|auto[- ]?response|automated response|auto:|out of (the )?office|ooo\b|"
                          r"automatische antwort|abwesenheit|r[ée]ponse automatique|absence du bureau|respuesta autom[áa]tica|"
                          r"fuera de la oficina|risposta automatica|fuori sede|automatyczna odpowied[źz]|automatisch antwoord|afwezig)", re.I)
RE_SUBJECT = re.compile(r"^\s*(re|aw|sv|antw|odp|res|rv|r)\s*(\[\d+\])?\s*:", re.I)
NOREPLY = re.compile(r"^(no[-_.]?reply|do[-_.]?not[-_.]?reply|notifications?)\b", re.I)
ORDER_NOTICE = re.compile(r"confirmation of (your )?.{0,30}order|order (confirmation|dispatch|despatch|received|complete|shipped)|\border\s+#?[\w-]+\s+has been|"
                          r"your .{0,30}order .{0,30}(invoice|received|complete|shipped|dispatched|despatched)|\binvoice\b|\bcredit note\b|\bdelivery note\b", re.I)
UNSUBSCRIBE = re.compile(r"unsubscribe|opt[- ]out|abmelden|d[ée]sinscri|darse de baja|disiscri", re.I)
SKIP_FOLDER = re.compile(r"(^|[/.])(drafts?|deleted messages|deleted items|trash|bin|notes|outbox|templates)$", re.I)
LIST_LINE = re.compile(r'^\((.*?)\)\s+("[^"]*"|NIL)\s+(.*)$')

HEADER_FIELDS = ("FROM TO CC BCC SUBJECT DATE MESSAGE-ID IN-REPLY-TO REFERENCES CONTENT-TYPE AUTO-SUBMITTED PRECEDENCE "
                 "LIST-UNSUBSCRIBE LIST-ID X-CAMPAIGN X-AUTOREPLY X-AUTORESPOND")

# Mailings from these don't alert (the user's choice, 4 Nov 2026: PSM Vision + Pricecheck were 102 of 128 mailings in 30 days). Their real replies still do.
QUIET_MAILINGS = {"PSM Vision", "Pricecheck Brand Partners"}

KINDS = {
    "reply": ("💬", "replied", 0x4FF0B4),
    "email": ("✉️", "emailed you", 0x8B7BFF),
    "marketing": ("📣", "sent a mailing (not a personal reply)", 0x6B7280),
    "automated": ("🤖", "sent an automated order or account notice", 0x6B7280),
    "stocklist": ("📎", "sent a stock list (sent to many people, not a reply)", 0xF59E0B),
    "website": ("🌐", "sent a website enquiry", 0x38BDF8),
    "bounce": ("⚠️", "didn't get your email: it bounced", 0xF87171),
}

# Added 5 Nov 2026 (the user chose both): trade-enquiry forms on gagoods.co.uk and bounces of your mail to a CRM supplier.
# Neither comes from a supplier's own address, so neither was caught before. Cold pitches from companies not on the CRM still don't post.
FORM_SENDER = re.compile(r"^formresponses@([\w-]+\.)*netlify\.(com|app)$", re.I)
FORM_FIELDS = ("Your Name", "Name", "Company Name", "Company", "Email Address", "Email", "Phone Number", "Phone", "Enquiry Type", "Message")
FORM_SPLIT = re.compile(r"\b(" + "|".join(re.escape(f) for f in FORM_FIELDS) + r"):\s*")
DSN_RECIPIENT = re.compile(r"(?im)^Final-Recipient:\s*[^;\n]*;\s*<?([^\s<>]+@[^\s<>]+?)>?\s*$")
DSN_ACTION = re.compile(r"(?im)^Action:\s*(\S+)")
DSN_DIAG = re.compile(r"(?im)^Diagnostic-Code:\s*[^;\n]*;\s*(.+(?:\n[ \t]+.+)*)")
BOUNCE_WHY = [
    (re.compile(r"5\.1\.[0-3]|does ?n[o']t exist|no such user|user unknown|unknown user|not found|invalid recipient|address rejected: undeliverable", re.I),
     "the address doesn't exist"),
    (re.compile(r"5\.2\.2|mailbox (is )?full|over quota|quota exceeded", re.I), "their mailbox is full"),
    (re.compile(r"5\.4\.1|5\.7\.\d|access denied|relay|blocked|spam|policy|rejected", re.I), "their server refused it"),
    (re.compile(r"5\.4\.[0-9]|host not found|domain not found|no mx|dns", re.I), "their domain isn't receiving email"),
]


def log(msg):
    try:
        if LOG.exists() and LOG.stat().st_size > 1_000_000:
            LOG.replace(LOG.with_suffix(".old.log"))
        with LOG.open("a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}\n")
    except OSError:
        pass


def _webhook():
    url = load_env().get("CRM_WEBHOOK_URL", "").strip()
    return url if url.startswith("https://discord.com/api/webhooks/") else ""


def _log_target():
    cfg = configparser.ConfigParser(interpolation=None)
    cfg.read(SYNC_CONFIG, encoding="utf-8")
    return cfg["sheet"]["webapp_url"].strip(), cfg["sheet"]["secret"].strip()


def _safe(e):
    """An error for the log, with the webhook address plus the web app's address + secret taken out if they ever appear."""
    text = str(e)[:300]
    url = _webhook()
    if url:
        text = text.replace(url, "<webhook>")
    try:
        for private in _log_target():
            if private:
                text = text.replace(private, "<hidden>")
    except Exception:
        pass
    return text


# ------------------------------------------------------------------ the sheet --
def _generic(domain):
    """Free-mail or a platform, including their subdomains (uk.linkedin.com)."""
    parts = domain.split(".")
    return any(".".join(parts[i:]) in (FREE_MAIL | PLATFORMS | SHOPS) for i in range(len(parts) - 1))


def _website_domains(text):
    out = []
    for token in re.split(r"[\s,;]+", text or ""):
        host = re.sub(r"^https?://", "", token.strip().lower()).split("/")[0].split("?")[0]
        host = WEB_PREFIX.sub("", host)
        if "." in host and "@" not in host:
            out.append(host)
    return out


def _is_own(addr, own):
    addr = addr.lower()
    local, _, domain = addr.partition("@")
    if domain in OWN_DOMAINS:
        return True
    local = local.split("+")[0]
    if domain in ("gmail.com", "googlemail.com"):
        return local.replace(".", "") in {o.split("@")[0].replace(".", "") for o in own if o.endswith(("@gmail.com", "@googlemail.com"))}
    return f"{local}@{domain}" in own


def own_addresses():
    return {a.lower() for a, _, _ in important.imap_accounts()}


def build_book(rows, own):
    """Who counts as being on the CRM. Columns are found by their header name so moving one doesn't break this."""
    book = {"addresses": {}, "domains": {}, "notes": {}, "unmatchable": [], "suppliers": 0, "emailDomains": set()}
    for r in rows:
        name = (r.get("Wholesaler") or "").strip()
        if not name:
            continue
        book["suppliers"] += 1
        info = {"name": name, "stage": (r.get("Pipeline Stage") or "").strip(), "logFrom": ""}
        found = False
        cell = [a.lower() for a in ADDRESS.findall(r.get("Email") or "")]
        if len(cell) == 1 and cell[0].split("@")[1] not in SCRIPT_IGNORES:
            info["logFrom"] = cell[0]       # the address the sheet script knows this row by
            book["emailDomains"].add(cell[0].split("@")[1])
        for col in ("Email", "Contact Name", "Account Rep"):
            for addr in ADDRESS.findall(r.get(col) or ""):
                addr = addr.lower()
                if not _is_own(addr, own):
                    book["addresses"].setdefault(addr, info)
                    found = True
        domains = [a.split("@")[1].lower() for a in ADDRESS.findall(r.get("Email") or "")] + _website_domains(r.get("Website"))
        for d in domains:
            if not _generic(d) and d not in OWN_DOMAINS:
                book["domains"].setdefault(d, info)
                found = True
        for addr in ADDRESS.findall(r.get("Notes") or ""):
            addr = addr.lower()
            if not _is_own(addr, own):      # a supplier's notes can mention your own address, which must never count as theirs
                book["notes"].setdefault(addr, info)
                found = True
        if not found:
            book["unmatchable"].append(name)
    return book


def read_sheet():
    req = urllib.request.Request(SHEET_CSV, headers={"User-Agent": "CommandCentre/1.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        raw = r.read().decode("utf-8-sig", "replace")
    rows = list(csv.DictReader(io.StringIO(raw)))
    if not rows or not all(k in rows[0] for k in ("Wholesaler", "Email", "Website", "Pipeline Stage")):
        raise ValueError("the sheet didn't come back as the tracker (link access off or headers renamed)")
    return rows


def load_book(own):
    """Fresh from the sheet every pass. If that fails use the last good read, so an outage doesn't stop alerts."""
    try:
        rows = read_sheet()
        tmp = BOOK_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, BOOK_FILE)
        return build_book(rows, own), None
    except Exception as e:
        err = f"Sheet read failed: {_safe(e)}"
        try:
            return build_book(json.loads(BOOK_FILE.read_text(encoding="utf-8")), own), err
        except Exception:
            return None, err


def match(sender, book):
    """Exact address first, then the domain or a subdomain of it, then an address only mentioned in Notes."""
    sender = sender.lower()
    hit = book["addresses"].get(sender)
    if hit:
        return hit
    parts = sender.split("@")[-1].split(".")
    for i in range(len(parts) - 1):
        hit = book["domains"].get(".".join(parts[i:]))
        if hit:
            return hit
    return book["notes"].get(sender)


# ------------------------------------------------------------------ one email --
def _h(msg, name):
    return str(msg.get(name) or "")


def _recipients(msg):
    fields = [str(v) for v in (msg.get_all("To", []) + msg.get_all("Cc", []))]
    return [a.lower() for _, a in email.utils.getaddresses(fields) if "@" in a]


def skip_reason(msg, sender):
    """Bounces and auto-replies aren't anyone talking to you."""
    subject = important._dec(_h(msg, "Subject"))
    if BOUNCE_LOCAL.match(sender.split("@")[0]) or "multipart/report" in _h(msg, "Content-Type").lower() or BOUNCE_SUBJECT.search(subject):
        return "bounce"
    if _h(msg, "Auto-Submitted").strip().lower().startswith("auto-replied") or _h(msg, "Precedence").strip().lower() == "auto_reply" \
            or msg.get("X-Autoreply") or msg.get("X-Autorespond") or AUTO_SUBJECT.search(subject):
        return "auto-reply"
    return None


def classify(msg, sender, own, body=""):
    """reply, email, marketing or automated. All four still alert: this only sets the label."""
    subject = important._dec(_h(msg, "Subject"))
    recips = _recipients(msg)
    addressed = any(_is_own(a, own) for a in recips)
    sender_domain = sender.split("@")[-1]
    # one supplier's stock lists are To: their sales rep and another's promos have an empty To: you were BCC'd on a send to many
    bcc_like = not addressed and all(a.split("@")[-1] == sender_domain for a in recips)
    if bcc_like:
        return "marketing"
    thread = bool(msg.get("In-Reply-To") or msg.get("References"))
    bulk = bool(msg.get("List-Unsubscribe") or msg.get("List-Id") or msg.get("X-Campaign")) \
        or _h(msg, "Precedence").strip().lower() in ("bulk", "list", "junk")
    if (thread or RE_SUBJECT.match(subject)) and not bulk:
        return "reply"
    if bulk:
        return "marketing"
    if NOREPLY.match(sender.split("@")[0]) or _h(msg, "Auto-Submitted").strip().lower().startswith("auto-generated") or ORDER_NOTICE.search(subject):
        return "automated"
    if UNSUBSCRIBE.search(body):
        return "marketing"
    return "email"


def _mid(msg):
    mid = _h(msg, "Message-ID").strip()
    if mid:
        return mid
    raw = "|".join((_h(msg, "From"), _h(msg, "Date"), _h(msg, "Subject")))
    return "nomid-" + hashlib.sha1(raw.encode("utf-8", "ignore")).hexdigest()[:16]


def _when(msg):
    try:
        d = email.utils.parsedate_to_datetime(_h(msg, "Date")).astimezone(timezone.utc)
        return d, (d + uk_offset(d)).strftime("%a %d %b %Y %H:%M")
    except Exception:
        return datetime.now(timezone.utc), ""


def make_alert(headers, full, sender, supplier, inbox, folder, own):
    subject = important._dec(_h(headers, "Subject")) or "(no subject)"
    body = important._body_text(full, 6000) if full is not None else ""
    fresh = " ".join(important._fresh(body, subject).split())
    name = important._dec(email.utils.parseaddr(_h(headers, "From"))[0])
    at, when = _when(headers)
    where = inbox + (" (in Spam)" if re.search(r"spam|junk", folder, re.I) else "")
    return {"mid": _mid(headers), "supplier": supplier["name"], "stage": supplier["stage"] or "(blank)",
            "kind": classify(headers, sender, own, body), "fromName": name, "from": sender, "inboxes": [where],
            "subject": subject, "snippet": (fresh or body)[:350], "text": (fresh or body)[:4000], "logFrom": supplier.get("logFrom", ""),
            "at": at.isoformat(), "when": when}


LIST_FILE = re.compile(r"\.(xlsx|xlsm|xls|csv|ods|pdf)$", re.I)
# A price sheet = a spreadsheet, or a PDF whose name or subject says price/stock/offer/list. Forms, invoices, quotes, T&Cs,
# brochures and bank details never count (checked 8 Nov 2026 on all 327 trade@ attachments from CRM suppliers).
NOT_PRICES = re.compile(r"applica|\bforms?\b|credit|account|invoice|^inv[-_ ]|quot(e|ation)|terms|conditions|t ?& ?c|brochure|welcome|"
                        r"\bbank|registration|customer details|statement|remittance|pro ?-?forma|delivery note|photos?|packing|certificate", re.I)
PRICE_WORDS = re.compile(r"price|pricing|stock|offer|\blists?\b|catalog|tarif|preis|cennik|deals?\b|clearance|\blines\b", re.I)
SHEET_FILE = re.compile(r"\.(xlsx|xlsm|xls|csv|ods)$", re.I)
SHEET_LINK = re.compile(r"https?://docs\.google\.com/spreadsheets/d/[\w-]+", re.I)


def price_files(files, subject=""):
    """The price or stock lists among an email's attachments."""
    out = []
    for f in files:
        if NOT_PRICES.search(f):
            continue
        if SHEET_FILE.search(f) or (f.lower().endswith(".pdf") and (PRICE_WORDS.search(f) or PRICE_WORDS.search(subject))):
            out.append(f)
    return out


def price_sheets(M, uid, full, subject):
    """Attached price lists plus a Google Sheets link in the text (some suppliers share a live sheet instead)."""
    found = price_files(list_files(M, uid, full), subject)
    if not found and full is not None and SHEET_LINK.search(important._body_text(full, 60000)):
        found = ["Google Sheet link in the email"]
    return found


def list_files(M, uid, full):
    """Spreadsheets and PDFs attached to an email (the user's choice, 5 Nov 2026: a mailing carrying a stock list stands out).
    BODYSTRUCTURE names every part even when the attachment sits past the 200 KB body read."""
    names = []
    try:
        typ, md = M.uid("fetch", str(uid), "(BODYSTRUCTURE)")
        chunks = []
        for p in md or []:
            if isinstance(p, tuple):
                chunks += [x for x in p if isinstance(x, bytes)]
            elif isinstance(p, bytes):
                chunks.append(p)
        names += re.findall(r'"(?:file)?name\*?" "([^"]+)"', b" ".join(chunks).decode("utf-8", "ignore"), re.I)
    except Exception:
        pass
    if full is not None:
        names += [p.get_filename() or "" for p in full.walk()]
    out = []
    for n in names:
        if "''" in n:       # RFC 2231: utf-8''Stock%20List.xlsx
            n = urllib.parse.unquote(n.split("''", 1)[1])
        n = important._dec(n).strip()
        if n and LIST_FILE.search(n) and n not in out:
            out.append(n)
    return out[:6]


def is_form(msg, sender, inbox):
    """A trade-enquiry form submitted on gagoods.co.uk (Netlify emails it to trade@)."""
    subject = important._dec(_h(msg, "Subject")).lower()
    return bool(FORM_SENDER.match(sender)) and subject.startswith("form submission") \
        and (inbox == SYNCED_INBOX or "trade-enquiries" in subject)


def parse_form(text):
    """Netlify lists the fields as "Label: value". Message is last, so it keeps everything after its label."""
    parts = FORM_SPLIT.split(text)
    out = {}
    for i in range(1, len(parts) - 1, 2):
        out.setdefault(parts[i], parts[i + 1].strip())
    pick = lambda *names: next((out[n] for n in names if out.get(n)), "")
    return {"name": pick("Your Name", "Name"), "company": pick("Company Name", "Company"), "email": pick("Email Address", "Email"),
            "phone": pick("Phone Number", "Phone"), "type": pick("Enquiry Type"), "message": pick("Message") or (text if not out else "")}


def make_form_alert(headers, full, inbox, folder, book):
    f = parse_form(important._body_text(full, 6000) if full is not None else "")
    addr = (ADDRESS.findall(f["email"]) or [""])[0].lower()
    sup = match(addr, book) if addr else None
    at, when = _when(headers)
    who = f["company"] or f["name"] or addr or "someone"
    return {"mid": _mid(headers), "kind": "website", "supplier": who, "stage": f"{sup['name']}: {sup['stage'] or '(blank)'}" if sup else "Not on the CRM",
            "fromName": f["name"], "from": addr or "(no email given)", "phone": f["phone"], "type": f["type"],
            "inboxes": [inbox + (" (in Spam)" if re.search(r"spam|junk", folder, re.I) else "")],
            "subject": f"Website enquiry: {who}"[:250], "snippet": f["message"][:1000], "text": f["message"][:4000], "logFrom": "",
            "at": at.isoformat(), "when": when}


def bounce_details(full):
    """([(failed address, short reason, server's words)], subject of your email that bounced). Only permanent failures: a "delayed" notice may still arrive."""
    failed, subject, own_from = [], "", ""
    if full is None:
        return failed, subject
    for part in full.walk():
        ct = part.get_content_type()
        if ct == "message/delivery-status":
            raw = part.as_string()
            for block in re.split(r"\n\s*\n", raw):
                m = DSN_RECIPIENT.search(block)
                if not m:
                    continue
                act = DSN_ACTION.search(block)
                if act and act.group(1).lower() != "failed":
                    continue
                diag = DSN_DIAG.search(block)
                words = " ".join(diag.group(1).split()) if diag else ""
                failed.append([m.group(1).lower(), words])
        elif ct in ("message/rfc822", "text/rfc822-headers") and not subject:
            try:
                inner = part.get_payload(0) if ct == "message/rfc822" else \
                    email.message_from_bytes(part.get_payload(decode=True) or part.get_payload().encode("utf-8", "ignore"))
                subject = important._dec(_h(inner, "Subject"))
            except Exception:
                pass
    out = []
    for addr, words in failed:
        why = next((label for pat, label in BOUNCE_WHY if pat.search(words)), "it couldn't be delivered")
        out.append((addr, why, words[:300]))
    return out, subject


def make_bounce_alerts(headers, full, inbox, folder, book, own):
    """One alert per CRM supplier your email didn't reach. Bounces of mail to anyone else (shops, VAT requests) stay silent."""
    failed, subject = bounce_details(full)
    at, when = _when(headers)
    alerts, done = [], set()
    for addr, why, words in failed:
        if _is_own(addr, own):
            continue
        sup = match(addr, book)
        if not sup or sup["name"] in done:
            continue
        done.add(sup["name"])
        alerts.append({"mid": f"{_mid(headers)}|bounce|{sup['name']}", "kind": "bounce", "supplier": sup["name"], "stage": sup["stage"] or "(blank)",
                       "fromName": "", "from": addr, "why": why, "words": words, "inboxes": [inbox], "logFrom": sup.get("logFrom", ""),
                       "subject": subject or "(subject not in the bounce)", "snippet": "", "text": "", "at": at.isoformat(), "when": when})
    return alerts


# ------------------------------------------------------------------ Discord --
def post_alert(webhook, a, footer_extra=""):
    if a["kind"] == "website":
        return _post_form(webhook, a, footer_extra)
    if a["kind"] == "bounce":
        return _post_bounce(webhook, a, footer_extra)
    emoji, verb, colour = KINDS[a["kind"]]
    who = f"{a['fromName']} <{a['from']}>" if a.get("fromName") else a["from"]
    embed = {"title": a["subject"][:250], "color": colour,
             "fields": [{"name": "From", "value": who[:1000], "inline": False},
                        {"name": "Inbox", "value": " + ".join(a["inboxes"])[:1000], "inline": True},
                        {"name": "Pipeline Stage", "value": a["stage"][:1000], "inline": True}],
             "footer": {"text": " · ".join(x for x in (a.get("when"), "Wholesale CRM", footer_extra) if x)[:2000]}}
    if a.get("files"):
        embed["fields"].append({"name": "Attached", "value": "\n".join(a["files"])[:1000], "inline": False})
    if a.get("snippet"):
        embed["description"] = a["snippet"]
    return _send(webhook, {"content": f"{emoji} **{a['supplier']}** {verb}"[:1900], "embeds": [embed], "allowed_mentions": {"parse": []}})


def _post_form(webhook, a, footer_extra=""):
    emoji, verb, colour = KINDS["website"]
    fields = [{"name": "From", "value": (f"{a['fromName']} <{a['from']}>" if a.get("fromName") else a["from"])[:1000], "inline": False}]
    if a.get("phone"):
        fields.append({"name": "Phone", "value": a["phone"][:200], "inline": True})
    if a.get("type"):
        fields.append({"name": "Enquiry type", "value": a["type"][:200], "inline": True})
    fields.append({"name": "On the CRM", "value": a["stage"][:1000], "inline": True})
    embed = {"title": a["subject"], "color": colour, "fields": fields,
             "footer": {"text": " · ".join(x for x in (a.get("when"), "gagoods.co.uk trade-enquiry form", footer_extra) if x)[:2000]}}
    if a.get("snippet"):
        embed["description"] = a["snippet"]
    return _send(webhook, {"content": f"{emoji} **{a['supplier']}** {verb}"[:1900], "embeds": [embed], "allowed_mentions": {"parse": []}})


def _post_bounce(webhook, a, footer_extra=""):
    emoji, verb, colour = KINDS["bounce"]
    embed = {"title": a["subject"][:250], "color": colour,
             "description": f"Your email to **{a['from']}** didn't arrive: {a['why']}.",
             "fields": [{"name": "Sent from", "value": " + ".join(a["inboxes"])[:1000], "inline": True},
                        {"name": "Pipeline Stage", "value": (a["stage"] or "(blank)")[:1000], "inline": True}],
             "footer": {"text": " · ".join(x for x in (a.get("when"), "Wholesale CRM", footer_extra) if x)[:2000]}}
    if a.get("words"):
        embed["fields"].append({"name": "Their server said", "value": a["words"][:1000], "inline": False})
    return _send(webhook, {"content": f"{emoji} **{a['supplier']}** {verb}"[:1900], "embeds": [embed], "allowed_mentions": {"parse": []}})


def _send(webhook, payload):
    """wait=true makes Discord answer with the created message, so a post can be proved without reading the channel."""
    req = urllib.request.Request(webhook + "?wait=true", data=json.dumps(payload).encode("utf-8"), method="POST",
                                 headers={"Content-Type": "application/json", "User-Agent": "CommandCentre/1.0"})
    with urllib.request.urlopen(req, timeout=20) as r:
        reply = json.loads(r.read().decode("utf-8"))
    if str(reply.get("channel_id")) != CRM_CHANNEL_ID:
        raise RuntimeError("webhook posted to a channel other than #crm")
    return reply.get("id")


# ------------------------------------------------------------------ Contact Log --
def goes_to_log(a, book):
    """Replies and direct emails only. A trade@ copy is left to the hourly sync when the sheet script can match its sender."""
    if a["kind"] == "bounce":       # the hourly sync can't match a bounce, so the watcher always logs it
        return True
    if a["kind"] not in LOG_KINDS:
        return False
    return not (SYNCED_INBOX in a["inboxes"] and a["from"].split("@")[-1] in book["emailDomains"])


def log_entry(a):
    """One line for crm_webapp.gs. Its "supplier" field names the row outright. A script deployed before 4 Nov 2026 ignores that
    field and matches "from" by domain, so "from" is the row's own address while the real sender stays in fromName.
    "to" stays empty because the script reads a supplier address in "to" as your own outbound mail.
    A bounce goes as Outbound: the script writes "[auto] Sent: ..." and an outbound line can never mark anyone Replied.
    Like your email itself it moves only a blank or Not contacted row to Contacted - awaiting reply."""
    if a["kind"] == "bounce":
        return {"direction": "Outbound", "from": a["inboxes"][0], "fromName": a["inboxes"][0], "to": a["logFrom"] or a["from"],
                "subject": f"{a['subject']} ⚠️ BOUNCED: didn't reach {a['from']} ({a['why']})", "date": a["at"], "body": "", "supplier": a["supplier"]}
    return {"direction": "Inbound", "from": a["logFrom"] or a["from"], "fromName": a.get("fromName") or a["from"], "to": "",
            "subject": f"{a['subject']} (in {' + '.join(a['inboxes'])})", "date": a["at"], "body": a.get("text", ""), "supplier": a["supplier"]}


def sent_entries(msg, sender, inbox, book, own):
    """Your own mail to CRM suppliers, one line per supplier. A trade@ copy is left to the hourly sync when the sheet script can match it."""
    fields = [str(v) for k in ("To", "Cc", "Bcc") for v in msg.get_all(k, [])]
    entries = {}
    subject = important._dec(_h(msg, "Subject")) or "(no subject)"
    for _, a in email.utils.getaddresses(fields):
        a = a.lower()
        if "@" not in a or _is_own(a, own):
            continue
        sup = match(a, book)
        if not sup or sup["name"] in entries:
            continue
        if inbox == SYNCED_INBOX and a.split("@")[-1] in book["emailDomains"]:
            continue
        entries[sup["name"]] = {"direction": "Outbound", "from": sender, "fromName": sender, "to": sup.get("logFrom") or a,
                                "subject": f"{subject} (from {inbox})", "date": _when(msg)[0].isoformat(), "body": "", "supplier": sup["name"]}
    return list(entries.values())


def send_to_log(entry):
    url, secret = _log_target()
    body = json.dumps({"secret": secret, "messages": [entry] if entry else []}).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json", "User-Agent": "CommandCentre/1.0"})
    with urllib.request.urlopen(req, timeout=120) as r:
        reply = json.loads(r.read().decode("utf-8"))
    if not reply.get("ok"):
        raise RuntimeError(reply.get("error") or "the sheet script refused it")
    return reply


def flush_log(st, webhook):
    """One at a time, so a failure can only ever repeat that one line. Returns an error if the web app couldn't be reached."""
    while st["logQueue"]:
        entry = st["logQueue"][0]
        try:
            reply = send_to_log(entry)
        except Exception as e:
            log(f"Contact Log write failed for {entry['supplier']}: {_safe(e)}")
            return _safe(e)
        st["logQueue"].pop(0)
        if reply.get("logged"):
            log(f"Contact Log: added {entry['supplier']} ({reply.get('stageChanges', 0)} stage change)")
        else:
            log(f"Contact Log: the sheet script couldn't match {entry['supplier']}")
            try:
                _send(webhook, {"content": f"⚠️ {entry['supplier']}'s email couldn't go in the Contact Log because the sheet script can't match that row. Add it by hand: {entry['subject'][:200]}",
                                "allowed_mentions": {"parse": []}})
            except Exception as e:
                log(f"Unmatched note failed: {_safe(e)}")
        save_state(st)
    return None


def flush_prices(st):
    """Sends queued price sheets to crm_webapp.gs, which writes "Yes, dd/mm/yyyy: files (inbox)" in the supplier's
    "Price List?" cell unless a newer one is already there. A script without this part answers without a "priceLists" count,
    so the queue is kept until the new version is deployed."""
    if not st["priceQueue"]:
        return None
    batch = st["priceQueue"][:50]
    url, secret = _log_target()
    body = json.dumps({"secret": secret, "messages": [], "priceLists": batch}).encode("utf-8")
    try:
        req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json", "User-Agent": "CommandCentre/1.0"})
        with urllib.request.urlopen(req, timeout=120) as r:
            reply = json.loads(r.read().decode("utf-8"))
        if not reply.get("ok"):
            raise RuntimeError(reply.get("error") or "the sheet script refused it")
        if "priceLists" not in reply:
            raise RuntimeError("the deployed sheet script doesn't fill the Price List? column yet")
    except Exception as e:
        log(f"Price List? update failed: {_safe(e)}")
        return _safe(e)
    del st["priceQueue"][:len(batch)]
    log(f"Price List?: {reply['priceLists']} of {len(batch)} updated ({', '.join(sorted({b['supplier'] for b in batch}))})")
    save_state(st)
    return None


# ------------------------------------------------------------------ IMAP --
def _ids(data):
    return [int(u) for u in (data[0] or b"").split()] if data and data[0] else []   # iCloud answers [None] when nothing matches


def _folders(M, host):
    """Gmail: All Mail + Spam (All Mail holds every label and your sent mail). Others: every folder bar drafts and deleted mail."""
    typ, data = M.list()
    found = []
    for line in data or []:
        if not isinstance(line, bytes):
            continue
        m = LIST_LINE.match(line.decode("utf-8", "ignore"))
        if not m or "\\noselect" in m.group(1).lower():
            continue
        found.append((m.group(1).lower(), m.group(3).strip().strip('"')))
    if host == "imap.gmail.com":
        keep = [n for f, n in found if "\\all" in f or "\\junk" in f]
    else:
        keep = [n for f, n in found if not SKIP_FOLDER.search(n) and not any(x in f for x in ("\\drafts", "\\trash"))]
    return keep or ["INBOX"]


def _fetch_headers(M, uids):
    """{uid: header bytes}. Most servers put UID before the literal but some put it after, so look in both places."""
    out = {}
    for i in range(0, len(uids), 200):
        chunk = ",".join(str(u) for u in uids[i:i + 200])
        typ, md = M.uid("fetch", chunk, f"(UID BODY.PEEK[HEADER.FIELDS ({HEADER_FIELDS})])")
        md = md or []
        for n, part in enumerate(md):
            if not isinstance(part, tuple):
                continue
            m = re.search(rb"UID (\d+)", part[0])
            if not m and n + 1 < len(md) and isinstance(md[n + 1], bytes):
                m = re.search(rb"UID (\d+)", md[n + 1])
            if m:
                out[int(m.group(1))] = part[1]
    return out


def _fetch_body(M, uid):
    typ, md = M.uid("fetch", str(uid), f"(BODY.PEEK[]<0.{BODY_BYTES}>)")
    raw = next((p[1] for p in (md or []) if isinstance(p, tuple)), b"")
    return email.message_from_bytes(raw) if raw else None


def _read_messages(M, addr, folder, uids, book, own, seen, seeding):
    """Returns (alerts, Message-IDs to remember, skipped, your sent mail). Only CRM senders get their body read."""
    alerts, remember, skipped, sent = [], [], [], []
    headers = _fetch_headers(M, uids)
    if uids and not headers:      # never move past mail that couldn't be read: the error stops this folder's position advancing
        raise RuntimeError(f"{folder}: the server returned no headers for {len(uids)} email(s)")
    for uid in sorted(headers):
        msg = email.message_from_bytes(headers[uid])
        sender = email.utils.parseaddr(_h(msg, "From"))[1].lower()
        if "@" not in sender:
            continue
        if _is_own(sender, own):
            mid = _mid(msg)
            if mid not in seen:
                entries = sent_entries(msg, sender, addr, book, own)
                if entries and seeding:
                    remember.append(mid)
                elif entries:
                    sent.append((mid, entries))
            continue
        form = is_form(msg, sender, addr)
        if not seeding and (form or skip_reason(msg, sender) == "bounce") and _mid(msg) not in seen:
            full = _fetch_body(M, uid)
            extra = [make_form_alert(msg, full, addr, folder, book)] if form else make_bounce_alerts(msg, full, addr, folder, book, own)
            for a in extra:
                a["uids"] = [[f"{addr}|{folder}", uid]]
                alerts.append(a)
            if extra:
                continue
            # a bounce of mail to someone not on the CRM: carry on as before (a supplier's own postmaster is still a skipped bounce)
        supplier = match(sender, book)
        if not supplier:
            continue
        mid = _mid(msg)
        if mid in seen:
            continue
        if seeding:
            remember.append(mid)
            continue
        why = skip_reason(msg, sender)
        if why:
            remember.append(mid)
            skipped.append({"supplier": supplier["name"], "why": why, "subject": important._dec(_h(msg, "Subject"))[:80], "inbox": addr})
            continue
        full = _fetch_body(M, uid)
        alert = make_alert(msg, full, sender, supplier, addr, folder, own)
        files = price_sheets(M, uid, full, alert["subject"])
        if files:       # the user's "Price List?" column (8 Nov 2026), filled even when the mailing is muted in Discord
            alert["files"] = files
            alert["price"] = {"supplier": supplier["name"], "date": alert["at"], "files": files, "inbox": addr.split("@")[0] + "@"}
            if alert["kind"] == "marketing":
                alert["kind"] = "stocklist"
        if alert["kind"] in ("marketing", "stocklist") and supplier["name"] in QUIET_MAILINGS:
            remember.append(mid)
            skipped.append({"supplier": supplier["name"], "why": "muted mailing", "subject": alert["subject"][:80], "inbox": addr,
                            "price": alert.get("price")})
            continue
        alert["uids"] = [[f"{addr}|{folder}", uid]]
        alerts.append(alert)
    return alerts, remember, skipped, sent


def scan_account(acc, st, book, own):
    """One inbox. Returns its alerts plus the new position in each folder, which only gets saved once alerts are posted."""
    addr, pw, host = acc
    res = {"addr": addr, "alerts": [], "remember": [], "skipped": [], "sent": [], "folders": {}, "seeded": 0, "error": None}
    M = None
    try:
        M = imaplib.IMAP4_SSL(host, 993, timeout=60)
        M.login(addr, pw)
        for folder in _folders(M, host):
            key = f"{addr}|{folder}"
            typ, _ = M.select(f'"{folder}"', readonly=True)
            if typ != "OK":
                continue
            validity = str((M.response("UIDVALIDITY")[1] or [b""])[0])
            uidnext = (M.response("UIDNEXT")[1] or [None])[0]
            known = st["folders"].get(key)
            seeding = known is None
            if seeding:
                since = (datetime.now() - timedelta(days=SEED_DAYS)).strftime("%d-%b-%Y")
                uids = _ids(M.uid("search", None, f'(SINCE "{since}")')[1])
                res["seeded"] += 1
            elif known["validity"] != validity:
                since = (datetime.now() - timedelta(days=RENUMBERED_DAYS)).strftime("%d-%b-%Y")
                uids = _ids(M.uid("search", None, f'(SINCE "{since}")')[1])
            else:
                uids = [u for u in _ids(M.uid("search", None, f"UID {known['hwm'] + 1}:*")[1]) if u > known["hwm"]]   # n:* always returns the newest
            if seeding or known["validity"] != validity:
                if not uidnext:     # Gmail, iCloud and PrivateEmail all give it. SEARCH ALL can't stand in: it overflows imaplib's 1 MB limit on All Mail
                    raise RuntimeError(f"{folder}: the server gave no UIDNEXT")
                top = int(uidnext) - 1
            else:
                top = max(uids + [known["hwm"]])
            if uids:
                alerts, remember, skipped, sent = _read_messages(M, addr, folder, uids, book, own, set(st["seen"]), seeding)
                res["sent"] += sent
                res["alerts"] += alerts
                res["remember"] += remember
                res["skipped"] += skipped
            res["folders"][key] = {"validity": validity, "hwm": top}
    except Exception as e:
        res["error"] = _safe(e)
    finally:
        try:
            if M is not None:
                M.logout()
        except Exception:
            pass
    return res


# ------------------------------------------------------------------ one pass --
def new_state():
    return {"folders": {}, "seen": [], "skipped": [], "failing": {}, "warned": {}, "logQueue": [], "priceQueue": []}


def load_state():
    try:
        st = json.loads(STATE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return new_state()
    for k, v in new_state().items():
        st.setdefault(k, v)
    return st


def save_state(st):
    st["seen"] = st["seen"][-SEEN_KEEP:]
    st["skipped"] = st["skipped"][-100:]
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, indent=1, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, STATE)


LOG_KEY = "the Contact Log"
PRICE_KEY = "the Price List? column"


def _health(st, webhook, problems):
    """A silent failure is how a supplier's reply got missed: anything failing for 6 hours gets one warning in #crm, then one all-clear."""
    now = time.time()
    for key in list(st["failing"]):
        if key not in problems:
            del st["failing"][key]
            if st["warned"].pop(key, None) and webhook:
                try:
                    text = "✅ CRM watcher can update the Price List? column again." if key == PRICE_KEY else \
                        "✅ CRM watcher can reach the Contact Log again. Queued lines have been added." if key == LOG_KEY \
                        else f"✅ CRM watcher can read {key} again. Anything that arrived meanwhile has been checked."
                    _send(webhook, {"content": text, "allowed_mentions": {"parse": []}})
                except Exception as e:
                    log(f"All-clear post failed: {_safe(e)}")
    for key, why in problems.items():
        first = st["failing"].setdefault(key, now)
        if now - first > WARN_AFTER and key not in st["warned"] and webhook:
            try:
                text = "⚠️ CRM watcher hasn't been able to fill the Price List? column for over 6 hours. Alerts still post and the updates are queued." if key == PRICE_KEY else \
                    "⚠️ CRM watcher hasn't been able to write to the Contact Log for over 6 hours. Alerts still post and the lines are queued." if key == LOG_KEY \
                    else f"⚠️ CRM watcher hasn't been able to read {key} for over 6 hours, so replies there won't alert until it's fixed."
                _send(webhook, {"content": f"{text}\n{why[:300]}", "allowed_mentions": {"parse": []}})
                st["warned"][key] = now
            except Exception as e:
                log(f"Warning post failed: {_safe(e)}")


def run_pass(st, webhook, post=post_alert, pause=1.5):
    """Check every inbox once. A folder's position only moves past an email once that email has been posted."""
    own = own_addresses()
    book, sheet_err = load_book(own)
    problems = {}
    if sheet_err:
        log(sheet_err)
        problems["the Wholesale CRM sheet"] = sheet_err
    if book is None:
        _health(st, webhook, problems)
        save_state(st)
        return {"posted": 0, "errors": [sheet_err]}
    accounts = important.imap_accounts()
    with ThreadPoolExecutor(max_workers=max(1, len(accounts))) as ex:
        results = list(ex.map(lambda a: scan_account(a, st, book, own), accounts))

    seen = set(st["seen"])
    merged, order = {}, []
    errors, seeded = [], 0
    for res in results:
        seeded += res["seeded"]
        if res["error"]:
            problems[res["addr"]] = res["error"]
            errors.append(f"{res['addr']}: {res['error']}")
        for mid in res["remember"]:
            if mid not in seen:
                seen.add(mid)
                st["seen"].append(mid)
        for mid, entries in res["sent"]:      # never Discord, only the Contact Log
            if mid not in seen:
                seen.add(mid)
                st["seen"].append(mid)
                st["logQueue"] += entries
        for sk in res["skipped"]:
            if sk.get("price"):
                st["priceQueue"].append(sk["price"])
            st["skipped"].append(dict({k: v for k, v in sk.items() if k != "price"}, at=time.strftime("%Y-%m-%dT%H:%M")))
            log(f"Skipped {sk['why']} from {sk['supplier']} in {sk['inbox']}")
        for a in res["alerts"]:      # the same email in two inboxes is one alert naming both
            have = merged.get(a["mid"])
            if have:
                have["inboxes"] += [i for i in a["inboxes"] if i not in have["inboxes"]]
                have["uids"] += a["uids"]
            else:
                merged[a["mid"]] = a
                order.append(a)

    posted, held = 0, {}
    for a in sorted(order, key=lambda x: x["at"]):
        if a["mid"] in seen:
            continue
        try:
            if not webhook:
                raise RuntimeError("CRM_WEBHOOK_URL missing from .env")
            msg_id = post(webhook, a)
            seen.add(a["mid"])
            st["seen"].append(a["mid"])
            posted += 1
            log(f"Posted {a['kind']} from {a['supplier']} ({a['from']}) in {' + '.join(a['inboxes'])} (Discord message {msg_id})")
            if goes_to_log(a, book):
                st["logQueue"].append(log_entry(a))
            if a.get("price"):
                st["priceQueue"].append(a["price"])
            save_state(st)     # straight away, so a crash can't post it twice
            if pause:
                time.sleep(pause)
        except Exception as e:
            errors.append(f"Discord post failed: {_safe(e)}")
            log(f"Post failed for {a['supplier']}: {_safe(e)}")
            problems["the #crm webhook"] = _safe(e)
            for key, uid in a["uids"]:
                held[key] = min(held.get(key, uid), uid)

    for res in results:
        for key, pos in res["folders"].items():
            if key in held:
                pos["hwm"] = min(pos["hwm"], held[key] - 1)   # retried next pass; anything after it is stopped by the Message-ID check
            st["folders"][key] = pos
    log_err = flush_log(st, webhook)
    if log_err:
        problems[LOG_KEY] = log_err
        errors.append(f"Contact Log: {log_err}")
    price_err = flush_prices(st)
    if price_err:
        problems[PRICE_KEY] = price_err
        errors.append(f"Price List?: {price_err}")
    _health(st, webhook, problems)
    st["lastRun"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    st["suppliers"] = book["suppliers"]
    st["unmatchable"] = book["unmatchable"]
    if seeded and "seeded" not in st:
        st["seeded"] = st["lastRun"]
    save_state(st)
    if seeded:
        log(f"Recorded {seeded} new folder(s) without alerting ({len(st['seen'])} CRM emails remembered)")
    return {"posted": posted, "seededFolders": seeded, "errors": errors, "suppliers": book["suppliers"], "unmatchable": book["unmatchable"]}


# ------------------------------------------------------------------ commands --
def _single_instance():
    """Holds a lock for the life of the process, so two passes can never post the same email."""
    import msvcrt
    f = open(LOCK, "a+")
    try:
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        return f
    except OSError:
        f.close()
        return None


def service():
    lock = _single_instance()
    if not lock:
        log("Another crm_watch is already running, leaving it to that one")
        return
    log("CRM watcher started")
    while True:
        try:
            r = run_pass(load_state(), _webhook())
            if r.get("errors"):
                log("Errors: " + "; ".join(r["errors"]))
        except Exception as e:
            log(f"Pass failed: {_safe(e)!r}")
        time.sleep(INTERVAL)


def once():
    lock = _single_instance()
    if not lock:
        print("The service is running: it holds the lock, so stop it first or use --status")
        return
    print(json.dumps(run_pass(load_state(), _webhook()), indent=1, ensure_ascii=False))


def check(days):
    """Dry run over real mail: which emails would alert and with what label. Posts nothing, saves nothing."""
    own = own_addresses()
    book, err = load_book(own)
    if book is None:
        print(err)
        return
    print(f"{book['suppliers']} suppliers, {len(book['domains'])} domains, {len(book['addresses']) + len(book['notes'])} addresses. Can't be matched: {book['unmatchable']}")
    since = (datetime.now() - timedelta(days=days)).strftime("%d-%b-%Y")

    def one(acc):
        addr, pw, host = acc
        lines = []
        M = None
        try:
            M = imaplib.IMAP4_SSL(host, 993, timeout=60)
            M.login(addr, pw)
            folders = _folders(M, host)
            lines.append(("0", f"{addr}: {folders}"))
            for folder in folders:
                if M.select(f'"{folder}"', readonly=True)[0] != "OK":
                    lines.append(("0", f"  can't open {folder}"))
                    continue
                uids = _ids(M.uid("search", None, f'(SINCE "{since}")')[1])
                if uids:
                    alerts, _, skipped, sent = _read_messages(M, addr, folder, uids, book, own, set(), False)
                    for _mid_, entries in sent:
                        for e in entries:
                            lines.append((e["date"], f"{e['date'][:16]} SENT      {e['supplier']} | {e['subject'][:80]}"))
                    for a in alerts:
                        lines.append((a["at"], f"{a['at'][:16]} {a['kind']:9} {a['supplier']} | {a['from']} | {a['inboxes'][0]} | {a['subject'][:60]} | {a['snippet'][:70]}"
                                      + (f" | PRICE LIST {a['price']['files']}" if a.get("price") else "")))
                    for s in skipped:
                        lines.append(("1", f"  SKIP {s['why']} {s['supplier']} | {s['subject']}" + (f" | PRICE LIST {s['price']['files']}" if s.get("price") else "")))
        except Exception as e:
            lines.append(("0", f"{addr} ERROR {_safe(e)}"))
        finally:
            try:
                if M is not None:
                    M.logout()
            except Exception:
                pass
        return lines

    with ThreadPoolExecutor(max_workers=7) as ex:
        results = list(ex.map(one, important.imap_accounts()))
    for lines in results:
        for _, line in sorted(lines, key=lambda x: x[0]):
            print(line)


def test(sender, words):
    """Find one real email and run it through the same matcher and alert as the live path. The state file isn't touched."""
    own = own_addresses()
    book, err = load_book(own)
    if book is None:
        print(err)
        return
    for addr, pw, host in important.imap_accounts():
        M = imaplib.IMAP4_SSL(host, 993, timeout=60)
        try:
            M.login(addr, pw)
            for folder in _folders(M, host):
                if M.select(f'"{folder}"', readonly=True)[0] != "OK":
                    continue
                if host == "imap.gmail.com":
                    M.literal = f'from:{sender} subject:"{words}"'.encode("utf-8")
                    data = M.uid("search", "CHARSET", "UTF-8", "X-GM-RAW")[1]
                else:
                    data = M.uid("search", None, f'(FROM "{sender}" SUBJECT "{words}")')[1]
                uids = _ids(data)
                if not uids:
                    continue
                headers = email.message_from_bytes(_fetch_headers(M, uids[-1:])[uids[-1]])
                found = email.utils.parseaddr(_h(headers, "From"))[1].lower()
                supplier = match(found, book)
                print(f"Found in {addr} / {folder}: {found} | {important._dec(_h(headers, 'Subject'))}")
                print("Own address?", _is_own(found, own), "| Supplier:", supplier, "| Skip reason:", skip_reason(headers, found))
                if not supplier:
                    print("Not on the CRM, so nothing posted")
                    return
                a = make_alert(headers, _fetch_body(M, uids[-1]), found, supplier, addr, folder, own)
                print("Label:", a["kind"], "| Stage:", a["stage"], "| When:", a["when"])
                print("Snippet:", a["snippet"])
                message_id = post_alert(_webhook(), a, "TEST: an older email re-posted to prove the watcher works")
                print(f"Posted to #crm (channel checked). Discord message id {message_id}")
                return
        finally:
            try:
                M.logout()
            except Exception:
                pass
    print("No matching email found")


def status():
    st = load_state()
    print(json.dumps({"lastRun": st.get("lastRun"), "seeded": st.get("seeded"), "suppliers": st.get("suppliers"), "unmatchable": st.get("unmatchable"),
                      "foldersTracked": len(st["folders"]), "crmEmailsRemembered": len(st["seen"]), "waitingForContactLog": len(st["logQueue"]),
                      "failing": st["failing"], "recentSkips": st["skipped"][-5:]},
                     indent=1, ensure_ascii=False))


if __name__ == "__main__":
    if sys.stdout is not None and hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    args = sys.argv[1:]
    if "--service" in args:
        service()
    elif "--once" in args:
        once()
    elif "--check" in args:
        check(int(args[args.index("--check") + 1]))
    elif "--test" in args:
        i = args.index("--test")
        test(args[i + 1], args[i + 2])
    elif "--status" in args:
        status()
    else:
        print(__doc__)
