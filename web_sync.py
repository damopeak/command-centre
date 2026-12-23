"""Command Centre web copy (built 26 Oct 2026; user: "have everything in one", like the phone order tracker).

The Netlify site (Documents\\command-centre-web, CC_WEB_URL in .env) shows the same dashboard pages from snapshots this
script pushes, so it opens on any phone or laptop even with the PC off. Two jobs, one long-running process:

1. Push (every 20 minutes): reads the local server (http://127.0.0.1:8765/api/...), cleans each answer and sends the
   ones that changed to POST /api/pc/push. Money (incl. Cash position /api/cash and Money at stake /api/stake, 30 Oct
   2026), the ISA, the inbox / Important tab, delivery codes and email bodies
   never leave the PC: those endpoints are not read at all while scrub() drops email bodies, card payments and the
   cash-flow estimate from the rest (order numbers, items, prices and statuses only).
2. Queue (every minute, every 10 seconds for 5 minutes after a web button press): POST /api/pc/poll is the PC's
   heartbeat and hands over the jobs queued by the site's buttons. Only the whitelisted calls below run, against the
   local server; the result (plus a fresh snapshot) goes back through POST /api/pc/result.

.env: CC_WEB_URL (https://your-site.netlify.app), CC_WEB_PUSH_TOKEN (matches the site's CC_PUSH_TOKEN).
Runs from the Task Scheduler task "Command Centre Web Sync" (at logon + every 5 minutes; a lock file keeps one copy).
Log: web_sync.log.   Test:  python web_sync.py once   (one push, then exit)
"""
import gzip
import hashlib
import json
import msvcrt
import re
import subprocess
import sys
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path

from spapi import load_env

ROOT = Path(__file__).parent
LOCAL = "http://127.0.0.1:8765"
STATE = ROOT / "web_sync_state.json"
LOG = ROOT / "web_sync.log"
LOCK = ROOT / "web_sync.lock"
VERSION = "1"
PUSH_EVERY = 20 * 60
FULL_EVERY = 6 * 3600          # resend every snapshot now and then, even unchanged
POLL_EVERY, POLL_FAST = 60, 10
BATCH_BYTES = 2_500_000        # raw JSON per push request (gzipped well under Netlify's 6 MB limit)

# ---------- What may run from the web (the site's queue function checks the same list) ----------
POSTS = [
    r"/api/purchases/chase/(draft|send)",
    r"/api/purchases/(done|note)",
    r"/api/claims/(action|removal|chat|chat/clear|file)",
    r"/api/claims/costs/(confirm|unconfirm|saved|read|update)",
    r"/api/vat-invoices/approve",
    r"/api/taxcodes/fix",
    r"/api/leads/status",
    r"/api/monitors/start\?id=[a-z0-9_-]{1,20}",
]
GETS = [
    r"/api/fba/range\?from=\d{4}-\d\d-\d\d&to=\d{4}-\d\d-\d\d",
    r"/api/claims/evidence\?key=[^&]{1,300}",
    r"/api/claims/chat\?key=[^&]{1,300}",
]
# Claude runs (the CLI must be signed in) and which snapshots each action changes
CLAUDE = r"/api/claims/(chat|file|costs/update|costs/read)$"
AFFECTS = [
    (r"/api/purchases/", ["purchases", "purchases_older"]),
    (r"/api/claims/", ["claims", "claims_chats"]),
    (r"/api/amzops/", ["amzops"]),
    (r"/api/vat-invoices/", ["vat"]),
    (r"/api/taxcodes/", ["taxcodes"]),
    (r"/api/(leads|monitors)/", ["monitors"]),
]
# Refresh buttons: local endpoint to poke, the /api/health "checked" key that moves when it's done, seconds to wait
REFRESH = {
    "fba": ("/api/fba?refresh=1", "fba", 120, ["fba", "fbarange"]),
    "amz": ("/api/amz?refresh=1", "amz", 90, ["amz"]),
    "amzops": ("/api/amzops?refresh=1", "amzops", 600, ["amzops"]),
    "monitors": ("/api/monitors?refresh=1", "monitors", 60, ["monitors"]),
    "calendar": ("/api/calendar?refresh=1", "calendar", 60, ["calendar"]),
    "jobs": ("/api/jobs?refresh=1", "jobs", 60, ["jobs"]),
    "reclaim": ("/api/reclaim?refresh=1", "reclaim", 300, ["reclaim"]),
    "claims": ("/api/claims?refresh=1", "claims", 900, ["claims", "claims_chats"]),
    "purchases": ("/api/purchases?refresh=1", "purchases", 600, ["purchases", "purchases_older", "tracker"]),
    "prep": ("/api/purchases?prep=1", None, 150, ["purchases"]),
    "vat": ("/api/vat-invoices?refresh=1", None, 240, ["vat"]),
    "all": (None, None, 0, None),
}

_net = threading.Lock()      # pushes that touch the site's snapshot list go one at a time
_claude = threading.Lock()   # one Claude run at a time (claims_ai has its own lock too)
_state_lock = threading.Lock()


def log(msg):
    try:
        if LOG.exists() and LOG.stat().st_size > 1_000_000:
            LOG.write_text(LOG.read_text(encoding="utf-8")[-200_000:], encoding="utf-8")
        with LOG.open("a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}\n")
    except Exception:
        pass


def _load_state():
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except Exception:
        return {"hashes": {}, "fullAt": 0}


def _save_state(st):
    STATE.write_text(json.dumps(st, indent=1), encoding="utf-8")


# ---------- Local server ----------
def local(path, timeout=180):
    with urllib.request.urlopen(LOCAL + path, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def local_post(path, body, timeout=300):
    req = urllib.request.Request(LOCAL + path, data=json.dumps(body or {}).encode(), method="POST",
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


# ---------- Cleaning: what must never leave the PC ----------
EMAIL_TEXT = {"snippet", "body", "html", "preview", "bodyText", "bodyHtml", "raw", "plain", "quoted"}
MONEY = {"payment", "payments", "refund", "refunds", "cashflow"}   # card payments / refunds matched from the bank exports


def scrub(o):
    """Drops email bodies and bank / card payment details at any depth."""
    if isinstance(o, dict):
        return {k: scrub(v) for k, v in o.items() if k not in EMAIL_TEXT and k not in MONEY}
    if isinstance(o, list):
        return [scrub(v) for v in o]
    return o


def _ranges():
    """The date-picker presets (same maths as presetRange() in app.js) plus last week for the Monday recap."""
    t = date.today()
    first = t.replace(day=1)
    last_month_end = first - timedelta(days=1)
    mon = t - timedelta(days=t.weekday() + 7)
    pairs = [(t, t), (t - timedelta(1), t - timedelta(1)), (t - timedelta(6), t), (t - timedelta(29), t), (first, t),
             (last_month_end.replace(day=1), last_month_end), (t - timedelta(89), t), (t.replace(month=1, day=1), t),
             (t - timedelta(364), t), (mon, mon + timedelta(6))]
    out = {}
    for a, b in pairs:
        try:
            r = local(f"/api/fba/range?from={a}&to={b}", timeout=120)
            if r.get("current"):
                out[f"{a}|{b}"] = r
        except Exception as e:
            log(f"Range {a}..{b} failed: {e}")
    return out


def _claims_chats():
    keys = ["_general"] + [c["key"] for c in local("/api/claims").get("claims") or [] if c.get("chatCount")]
    out = {}
    for k in keys:
        try:
            h = local("/api/claims/chat?key=" + urllib.parse.quote(k))
            if h.get("messages"):
                out[k] = {"messages": h["messages"], "live": None}
        except Exception as e:
            log(f"Chat {k} failed: {e}")
    return out


def _tracker():
    return json.loads((ROOT / "tracker_last.json").read_text(encoding="utf-8"))


SOURCES = {
    "health": lambda: local("/api/health"),
    "fba": lambda: local("/api/fba"),
    "fbarange": _ranges,
    "amz": lambda: local("/api/amz"),
    "amzops": lambda: local("/api/amzops"),
    "monitors": lambda: local("/api/monitors"),
    "calendar": lambda: local("/api/calendar"),
    "jobs": lambda: local("/api/jobs"),
    "reclaim": lambda: local("/api/reclaim"),
    "claims": lambda: local("/api/claims"),
    "claims_chats": _claims_chats,
    "purchases": lambda: local("/api/purchases"),
    "purchases_older": lambda: local("/api/purchases/older"),
    "vat": lambda: local("/api/vat-invoices"),
    "taxcodes": lambda: local("/api/taxcodes"),
    "tracker": _tracker,
}


def build(keys=None):
    out = {}
    for k in keys or SOURCES:
        try:
            out[k] = scrub(SOURCES[k]())
        except Exception as e:
            log(f"Snapshot {k} failed: {e}")
    return out


# ---------- Site calls ----------
def _cfg():
    import os
    env = {**load_env(), **{k: v for k, v in os.environ.items() if k.startswith("CC_WEB_")}}   # environment wins (local tests)
    return env.get("CC_WEB_URL", "").rstrip("/"), env.get("CC_WEB_PUSH_TOKEN", "")


def site(path, body, timeout=60):
    url, token = _cfg()
    if not url or not token:
        raise RuntimeError("CC_WEB_URL / CC_WEB_PUSH_TOKEN missing from .env")
    data = gzip.compress(json.dumps(body, ensure_ascii=False).encode("utf-8"))
    req = urllib.request.Request(url + path, data=data, method="POST", headers={
        "Content-Type": "application/octet-stream", "x-body-gzip": "1", "x-push-token": token, "User-Agent": "command-centre-web-sync"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def send_snaps(snaps, force=False):
    """Sends the snapshots that changed since the last push (all of them when force). Returns the keys sent."""
    texts = {k: json.dumps(v, ensure_ascii=False, separators=(",", ":")) for k, v in snaps.items()}
    with _state_lock:
        st = _load_state()
    todo = {k: t for k, t in texts.items() if force or st["hashes"].get(k) != hashlib.sha1(t.encode()).hexdigest()}
    sent, batch, size = [], {}, 0
    with _net:
        for k, t in sorted(todo.items(), key=lambda kv: len(kv[1])):
            if batch and size + len(t) > BATCH_BYTES:
                site("/api/pc/push", {"snaps": batch}, timeout=120)
                sent += list(batch)
                batch, size = {}, 0
            batch[k], size = t, size + len(t)
        if batch:
            site("/api/pc/push", {"snaps": batch}, timeout=120)
            sent += list(batch)
    with _state_lock:
        st = _load_state()
        for k in sent:
            st["hashes"][k] = hashlib.sha1(todo[k].encode()).hexdigest()
        _save_state(st)
    return sent


def push(keys=None, force=False):
    t0 = time.time()
    snaps = build(keys)
    if not snaps:
        return []
    sent = send_snaps(snaps, force)
    kb = sum(len(json.dumps(snaps[k], ensure_ascii=False)) for k in sent) // 1024
    log(f"Pushed {len(sent)}/{len(snaps)} snapshots ({kb} KB raw) in {time.time() - t0:.0f}s: {', '.join(sent) or 'none changed'}")
    return sent


# ---------- Claude CLI sign-in ----------
_claude_ok = {"at": 0, "ok": None}


def claude_signed_in():
    if time.time() - _claude_ok["at"] < 300 and _claude_ok["ok"] is not None:
        return _claude_ok["ok"]
    ok = False
    try:
        import os
        import shutil
        exe = Path(os.environ.get("APPDATA", "")) / "npm" / "node_modules" / "@anthropic-ai" / "claude-code" / "bin" / "claude.exe"
        exe = str(exe) if exe.exists() else (shutil.which("claude.exe") or shutil.which("claude") or "claude")
        out = subprocess.run([exe, "auth", "status"], capture_output=True, text=True, timeout=60,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        ok = bool(json.loads(out.stdout or "{}").get("loggedIn"))
    except Exception as e:
        log(f"Claude sign-in check failed: {e}")
    _claude_ok.update(at=time.time(), ok=ok)
    return ok


# ---------- Jobs ----------
def _allowed(kind, path):
    if kind == "post":
        return any(re.fullmatch(p, path) for p in POSTS)
    if kind == "get":
        return any(re.fullmatch(p, path) for p in GETS)
    return kind == "refresh" and path in REFRESH


def _affected(path):
    keys = []
    for pat, ks in AFFECTS:
        if re.match(pat, path):
            keys += [k for k in ks if k not in keys]
    return keys


def _report(job, status, result=None, error=None, note=None, snaps=None):
    body = {"id": job["id"], "status": status, "result": result, "error": error, "note": note}
    if snaps:
        texts = {k: json.dumps(v, ensure_ascii=False, separators=(",", ":")) for k, v in snaps.items()}
        body["snaps"] = texts
        with _net:
            site("/api/pc/result", body, timeout=120)
        with _state_lock:
            st = _load_state()
            for k, t in texts.items():
                st["hashes"][k] = hashlib.sha1(t.encode()).hexdigest()
            _save_state(st)
    else:
        site("/api/pc/result", body)


def _refresh(key):
    path, stamp, wait, keys = REFRESH[key]
    if key == "all":
        return {"ok": True, "pushed": push(force=True)}, None
    before = (local("/api/health").get("checked") or {}).get(stamp) if stamp else None
    old = json.dumps(build([keys[0]]).get(keys[0]), sort_keys=True) if not stamp else None
    local(path, timeout=120)
    t0, changed = time.time(), False
    while time.time() - t0 < wait:
        time.sleep(5)
        try:
            if stamp:
                changed = (local("/api/health").get("checked") or {}).get(stamp) != before
            else:
                changed = json.dumps(build([keys[0]]).get(keys[0]), sort_keys=True) != old
        except Exception:
            changed = False
        if changed:
            break
    return {"ok": True, "changed": changed, "waited": round(time.time() - t0)}, build(keys)


def _wait_claude(key, job):
    """claims_ai runs in the background: wait for the answer, then hand back the whole conversation."""
    t0 = time.time()
    while time.time() - t0 < 25 * 60:
        time.sleep(4)
        h = local("/api/claims/chat?key=" + urllib.parse.quote(key))
        if not h.get("live"):
            return h
        if int(time.time() - t0) % 20 < 4:   # a progress line for the jobs panel
            steps = (h["live"].get("steps") or [])[-1:] or ["Claude is working"]
            try:
                _report(job, "running", note=str(steps[0])[:200])
            except Exception:
                pass
    raise TimeoutError("Claude took longer than 25 minutes")


def run_job(job):
    kind, path, body = job.get("kind"), str(job.get("path") or ""), job.get("body") or {}
    log(f"Job {job['id']} {kind} {path}")
    try:
        if not _allowed(kind, path):
            raise PermissionError("not on the PC's whitelist")
        if kind == "refresh":
            res, snaps = _refresh(path)
            return _report(job, "done", result=res, snaps=snaps)
        if kind == "get":
            return _report(job, "done", result=scrub(local(path, timeout=120)))
        # post
        if re.search(CLAUDE, path.split("?")[0]):
            if not claude_signed_in():
                return _report(job, "failed", error="The Claude CLI on the PC is signed out, so Claude can't run this. "
                                                   "On the PC open a terminal, run: claude auth login, then try again.")
            with _claude:
                res = local_post(path, body)
                if res.get("ok") is False:
                    return _report(job, "failed", result=res, error=res.get("error") or "Claude couldn't start")
                if path.startswith("/api/claims/chat") or path.startswith("/api/claims/file"):
                    res = scrub(_wait_claude(str(body.get("key", "")), job))
                    res["ok"] = True
        elif path == "/api/purchases/chase/draft":
            res = local_post(path, body)   # the user's own outgoing email, shown for approval: keep its text
        else:
            res = scrub(local_post(path, body))
        status = "failed" if isinstance(res, dict) and res.get("ok") is False else "done"
        err = (res.get("error") if isinstance(res, dict) else None) if status == "failed" else None
        _report(job, status, result=res, error=err, snaps=build(_affected(path)))
    except Exception as e:
        log(f"Job {job['id']} failed:\n" + traceback.format_exc())
        msg = "The Command Centre on the PC isn't answering (is server.py running?)" if isinstance(e, urllib.error.URLError) else str(e)
        try:
            _report(job, "failed", error=msg[:500])
        except Exception:
            log("Couldn't report the failure:\n" + traceback.format_exc())


# ---------- Loops ----------
def push_loop():
    while True:
        try:
            with _state_lock:
                st = _load_state()
            force = time.time() - st.get("fullAt", 0) > FULL_EVERY
            push(force=force)
            if force:
                with _state_lock:
                    st = _load_state()
                    st["fullAt"] = time.time()
                    _save_state(st)
        except Exception:
            log("Push failed:\n" + traceback.format_exc())
        time.sleep(PUSH_EVERY)


_marks_seen = {}


def push_lead_moves():
    """The restock watcher moves out-of-stock leads back into Profit leads on its own (15 Nov 2026). Once the PC has
    rebuilt the leads after leads_status.json changed, push that snapshot, so the web list shows them at the top within
    a minute or two instead of at the next 20-minute push."""
    try:
        m = (ROOT / "leads_status.json").stat().st_mtime
    except OSError:
        return
    if "mtime" not in _marks_seen:
        _marks_seen["mtime"] = m
        return
    if m <= _marks_seen["mtime"]:
        return
    checked = (local("/api/health", timeout=10).get("checked") or {}).get("monitors") or ""
    if checked and datetime.fromisoformat(checked).timestamp() >= m:
        _marks_seen["mtime"] = m
        push(["monitors"])


def poll_loop():
    fast_until = 0
    workers = []
    while True:
        try:
            try:
                server_ok = local("/api/health", timeout=10).get("status") == "ok"
            except Exception:
                server_ok = False
            workers = [w for w in workers if w.is_alive()]
            r = site("/api/pc/poll", {"pc": {"version": VERSION, "server": server_ok, "claude": _claude_ok["ok"],
                                             "busy": len(workers), "host": "desktop-91np1im"}}, timeout=30)
            for job in r.get("jobs") or []:
                w = threading.Thread(target=run_job, args=(job,), daemon=True)
                w.start()
                workers.append(w)
            if r.get("fast") or r.get("jobs"):
                fast_until = time.time() + 5 * 60
        except Exception as e:
            log(f"Poll failed: {e}")
        try:
            push_lead_moves()
        except Exception as e:
            log(f"Lead moves push failed: {e}")
        time.sleep(POLL_FAST if time.time() < fast_until else POLL_EVERY)


def main():
    lock = open(LOCK, "a+")
    try:
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        return   # already running
    log(f"Web sync started (v{VERSION})")
    threading.Thread(target=claude_signed_in, daemon=True).start()
    threading.Thread(target=push_loop, daemon=True).start()
    poll_loop()


if __name__ == "__main__":
    if sys.argv[1:2] == ["once"]:
        print(push(force="force" in sys.argv))
    else:
        main()
