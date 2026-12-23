"""Source2Store (prep centre) portal reader: every parcel that isn't Complete, read only.

The portal (portal.source2store.co.uk) is a Next.js app with no JSON API: the table loads in the browser, so this opens
the saved Playwright profile (s2s_profile/, logged in once by the user via connect-source2store.bat; never type their
password) and reads the rendered table page by page:
  /parcels?page=N&status=In+Transit | Needs+Attention | In+Warehouse | Prepping      (25 rows a page)
Each row: product title, ASIN, SKU (usually ASIN-cost-dd/mm/yy-qty, so cost x qty = value at cost), quantity,
status ("Needs Attention 5/6 RECEIVED"), notes and the date added.
Run: python source2store.py --login   |   python source2store.py   (one read, prints a summary)
"""
import json
import math
import re
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).parent
PROFILE_DIR = str(ROOT / "s2s_profile")
BASE = "https://portal.source2store.co.uk"
LAST = ROOT / "s2s_last.json"
STATUSES = ["Needs Attention", "In Warehouse", "Prepping", "In Transit"]
PAGE_SIZE = 25

READ_JS = r"""() => {
  const head = [...document.querySelectorAll('*')].find(e => /^PARCELS \(\d+\)$/.test((e.innerText || '').trim()));
  const total = head ? parseInt(head.innerText.match(/\d+/)[0]) : null;
  const empty = /No parcels found/i.test(document.body.innerText);
  const rows = [...document.querySelectorAll('tbody tr')]
    .map(tr => [...tr.querySelectorAll('td')].map(td => td.innerText.replace(/\s+/g, ' ').trim()))
    .filter(r => r.length > 5 && r[1]);
  return {total, empty, rows, url: location.pathname};
}"""


class NeedsLogin(Exception):
    pass


class _ProfileLock:
    """One user of the s2s browser profile at a time, across threads and processes."""
    def __init__(self):
        self._t = threading.Lock()
        self._f = None

    def __enter__(self):
        import msvcrt
        self._t.acquire()
        self._f = open(ROOT / "s2s_profile.lock", "a+")
        deadline = time.time() + 300
        while True:
            try:
                self._f.seek(0)
                msvcrt.locking(self._f.fileno(), msvcrt.LK_NBLCK, 1)
                return self
            except OSError:
                if time.time() > deadline:
                    self._f.close()
                    self._t.release()
                    raise RuntimeError("Source2Store profile busy (another process is using it)")
                time.sleep(1)

    def __exit__(self, *exc):
        import msvcrt
        try:
            self._f.seek(0)
            msvcrt.locking(self._f.fileno(), msvcrt.LK_UNLCK, 1)
        finally:
            self._f.close()
            self._t.release()


_lock = _ProfileLock()


def _ctx(pw, headless):
    return pw.chromium.launch_persistent_context(user_data_dir=PROFILE_DIR, headless=headless,
                                                 viewport={"width": 1500, "height": 950})


def _on_parcels(page):
    return "/parcels" in page.url and "login" not in page.url.lower()


def login():
    with _lock, sync_playwright() as pw:
        ctx = _ctx(pw, headless=False)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(f"{BASE}/parcels")
        print("Log in to Source2Store in the window that opened. It closes by itself once your parcels show.")
        for _ in range(600):   # up to 10 minutes
            page.wait_for_timeout(1000)
            try:
                if not _on_parcels(page):
                    continue
                r = page.evaluate(READ_JS)
                if r["total"] is not None:
                    print(f"Logged in: {r['total']} parcels. Session saved.")
                    page.wait_for_timeout(1500)
                    break
            except Exception:
                pass
        ctx.close()


def _read(page, status, p):
    page.goto(f"{BASE}/parcels?page={p}&status={status.replace(' ', '+')}", wait_until="domcontentloaded")
    for _ in range(40):   # the table renders client-side after the shell
        page.wait_for_timeout(500)
        if not _on_parcels(page):
            raise NeedsLogin()
        r = page.evaluate(READ_JS)
        if r["total"] is not None and (r["rows"] or r["empty"] or r["total"] == 0):
            return r
    raise RuntimeError(f"Source2Store page did not load ({status} page {p})")


def parse_row(status, r):
    cell = r[1]
    m = re.match(r"^(.*?)\s+(B0[A-Z0-9]{8}|[A-Z0-9]{10})\s+•\s+(\S+)", cell)
    title, asin, sku = (m.group(1), m.group(2), m.group(3)) if m else (cell, "", "")
    q = re.match(r"\d+", r[2] or "")
    qty = int(q.group()) if q else 0
    rec = re.search(r"(\d+)\s*/\s*(\d+)\s*RECEIVED", r[3] or "", re.I)
    cost = re.search(r"(?:^|[-_])(\d+\.\d{2})(?:[-_]|$)", sku)
    cost = float(cost.group(1)) if cost else None
    added = None
    try:
        added = datetime.strptime(re.sub(r",.*$", "", (r[5] or "").replace(" via invenno", "")).strip(), "%d %b %Y").date().isoformat()
    except Exception:
        pass
    received = int(rec.group(1)) if rec else None
    missing = (qty - received) if received is not None else qty
    return {"status": status, "title": title.strip(), "asin": asin, "sku": sku, "qty": qty, "received": received,
            "cost": cost, "value": round(cost * missing, 2) if cost else None, "notes": (r[4] or "")[:200],
            "added": added, "viaInvenno": "invenno" in (r[5] or "").lower()}


def fetch():
    """All open parcels (every status except Complete). Raises NeedsLogin when the saved session has expired."""
    parcels, counts = [], {}
    with _lock, sync_playwright() as pw:
        ctx = _ctx(pw, headless=True)
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            for status in STATUSES:
                first = _read(page, status, 1)
                counts[status] = first["total"] or 0
                pages = max(1, math.ceil((first["total"] or 0) / PAGE_SIZE))
                rows = first["rows"]
                for p in range(2, pages + 1):
                    rows += _read(page, status, p)["rows"]
                parcels += [parse_row(status, r) for r in rows]
        finally:
            ctx.close()
    out = {"updated": datetime.now().isoformat(timespec="minutes"), "counts": counts, "parcels": parcels}
    LAST.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def last():
    try:
        return json.loads(LAST.read_text(encoding="utf-8"))
    except Exception:
        return None


if __name__ == "__main__":
    if "--login" in sys.argv:
        login()
    else:
        try:
            d = fetch()
            print(d["updated"], d["counts"], len(d["parcels"]), "parcels read")
        except NeedsLogin:
            print("Not logged in: run connect-source2store.bat")
